"""One customer chat as its customer may see it. The random token in the link is the only key.

We store a digest of the token, so nobody who reads our database can open a chat. The person
with the link is the customer, so they see their own messages and our offers in full. They
never see ids of the case or tenant, internal states, or a message that was not delivered.
"""

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from sqlalchemy import Row, func, select, update
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from app.agent.buttons import BUTTONS
from app.agent.demo_limits import no_messages_left
from app.agent.policy import action_of
from app.agent.records import payload_of, proven_writes, read_message
from app.agent.situation import read_situation
from app.agent.states import State
from app.agent.steps import PendingOffer
from app.agent.wording import DONE, safe_brand
from app.clock import Clock
from app.console.proof import Choice, Proof, Subject, choice_of, read_proofs
from app.console.quick_replies import PRESSABLE, QuickReply, quick_replies
from app.console.scope import Scope
from app.core.rules import Slot
from app.core.tenants import Source
from app.crypto import Keyring, SessionKeys
from app.db.engine import short_transaction
from app.db.models import Conversation, Message, Proposal, Shipment, Tenant, TurnUsage
from app.language.texts import say_button, say_date, say_more, say_slot
from app.language.types import Language
from app.safety.suppression import is_suppressed

Sender = Literal["customer", "assistant", "person"]
Status = Literal["open", "confirming", "done", "ended", "opted_out"]

_SENDERS: dict[str, Sender] = {"customer": "customer", "operator": "person"}
_STATUS: dict[State, Status] = {
    State.WRITING: "confirming",
    State.RESOLVED: "done",
    State.CLOSED: "ended",
    State.OPTED_OUT: "opted_out",
}
_TOLD_BY = {template: action for action, template in DONE.items()}
_NAME_OF_LABEL = {BUTTONS[name].label: name for name in PRESSABLE}


class ChatExpired(Exception):
    """The demo behind this link is over."""


class RecipientChanged(Exception):
    """No new link before a person has checked who the recipient is."""


@dataclass(frozen=True, slots=True)
class CustomerChat:
    """What a valid link opens."""

    id: UUID
    source: str
    language: Language
    opted_out: bool


@dataclass(frozen=True, slots=True)
class SeenMessage:
    seq: int
    sender: Sender
    text: str = field(repr=False)
    at: datetime
    client_id: str | None
    proven: Choice | None  # only on the message that tells a verified result
    shown: list[str]  # the exact day and time in it, as they stand there


@dataclass(frozen=True, slots=True)
class OpenOffer:
    """The offer that waits for a yes, and where the customer reads it."""

    id: UUID
    value: Choice
    seq: int
    shown: list[str]  # the exact day and time as they stand in that message


@dataclass(frozen=True, slots=True)
class ChatView:
    brand: str
    language: Language
    messages: list[SeenMessage]
    last_seq: int
    status: Status
    answered_by: Literal["assistant", "person"]
    handed_over: bool  # a person has to answer next, whether or not somebody does already
    offer: OpenOffer | None
    proof: Proof
    quick_replies: list[QuickReply]
    more_label: str


class CustomerChats:
    def __init__(
        self, engine: AsyncEngine, keyring: Keyring, clock: Clock, keys: SessionKeys
    ) -> None:
        self._engine = engine
        # Several reads make one page, so they must all see the same moment. No locks, because
        # an open page asks often and must not slow down the chat itself.
        self._snapshot = engine.execution_options(isolation_level="REPEATABLE READ")
        self._keyring = keyring
        self._clock = clock
        self._keys = keys

    async def new_link(self, scope: Scope, conversation_id: UUID) -> str | None:
        """A new token, or None when this is no chat of the visitor's own demo.

        There is one digest per chat, so the link before it stops working in the same moment.
        The version of the chat stays, because a link changes nothing for a running answer.
        Raises RecipientChanged.
        """
        token = self._keys.new_token()
        async with short_transaction(self._engine) as connection:
            changed = await connection.scalar(
                update(Conversation)
                .where(
                    *_own_demo(scope, conversation_id), Conversation.recipient_changed_at.is_(None)
                )
                .values(chat_token_hash=self._keys.chat_digest(token))
                .returning(Conversation.id)
            )
        if changed is not None:
            return token
        if await self.is_own_demo(scope, conversation_id):
            raise RecipientChanged
        return None

    async def is_own_demo(self, scope: Scope, conversation_id: UUID) -> bool:
        async with short_transaction(self._engine) as connection:
            found = await connection.scalar(
                select(Conversation.id).where(*_own_demo(scope, conversation_id))
            )
        return found is not None

    async def find(self, token: str) -> CustomerChat | None:
        """None for an unknown or replaced token. Raises ChatExpired."""
        async with short_transaction(self._engine) as connection:
            row = (
                await connection.execute(
                    select(
                        Conversation.id,
                        Conversation.source,
                        Conversation.language,
                        Conversation.state,
                        Tenant.expires_at,
                    )
                    .join(Tenant, Tenant.id == Conversation.tenant_id)
                    .where(Conversation.chat_token_hash == self._keys.chat_digest(token))
                )
            ).one_or_none()
        if row is None:
            return None
        if row.expires_at is not None and row.expires_at <= self._clock.now():
            raise ChatExpired
        language = Language(row.language or Language.ENGLISH)
        return CustomerChat(row.id, row.source, language, row.state == State.OPTED_OUT)

    async def is_full(self, conversation_id: UUID) -> bool:
        """A demo stores only so many messages, so that nobody can fill up our database."""
        async with short_transaction(self._engine) as connection:
            tenant_id = await connection.scalar(
                select(Conversation.tenant_id).where(Conversation.id == conversation_id)
            )
            return tenant_id is not None and await no_messages_left(connection, tenant_id)

    async def seq_of(self, conversation_id: UUID, client_id: str) -> int | None:
        async with short_transaction(self._engine) as connection:
            return await connection.scalar(
                select(Message.seq).where(
                    Message.conversation_id == conversation_id,
                    Message.client_event_id == client_id,
                )
            )

    async def view(self, conversation_id: UUID, *, after: int = 0) -> ChatView:
        """The chat now, with the messages that came after number `after`."""
        async with short_transaction(self._snapshot) as connection:
            chat = (
                await connection.execute(
                    select(Conversation).where(Conversation.id == conversation_id)
                )
            ).one()
            shipment = (
                await connection.execute(select(Shipment).where(Shipment.id == chat.shipment_id))
            ).one()
            mode = await connection.scalar(select(Tenant.mode).where(Tenant.id == chat.tenant_id))
            proven = await proven_writes(connection, chat.case_id)
            situation = await read_situation(connection, self._keyring, shipment, chat, proven)
            tapped = await _tapped_turns(connection, chat.id)
            language = Language(chat.language or Language.ENGLISH)

            def words(message: Row[Any]) -> str:
                return self._text(message, language, tapped)

            messages = await self._messages(connection, chat, after, words, language, proven)
            waiting = situation.offer
            offer = None
            if waiting is not None and waiting.agreed_turn is None:
                offer = await _open_offer(connection, waiting, situation.language)
            subject = Subject(chat.case_id, chat.shipment_id, chat.id)
            proofs = await read_proofs(connection, self._keyring, [subject], words=words)
            last_seq, result_waits = await _progress(connection, chat.id)
            silent = await is_suppressed(connection, shipment)
        automatic = chat.owner == "AI" and mode != "paused"
        # A STOP on another parcel of the same customer ends this chat too.
        status = "opted_out" if silent else _STATUS.get(situation.state, "open")
        if result_waits and status != "opted_out":
            status = "confirming"  # "done" comes together with the message that says what is done
        return ChatView(
            brand=safe_brand(situation.brand),
            language=situation.language,
            messages=messages,
            last_seq=last_seq,
            status=status,
            answered_by="assistant" if automatic else "person",
            handed_over=situation.state is State.NEEDS_HUMAN,
            offer=None if silent else offer,
            proof=proofs[chat.case_id],
            quick_replies=[]
            if silent
            else quick_replies(situation, automatic=automatic, now=self._clock.now()),
            more_label=say_more(situation.language),
        )

    async def _messages(
        self,
        connection: AsyncConnection,
        chat: Row[Any],
        after: int,
        words: Callable[[Row[Any]], str],
        language: Language,
        proven: list[Row[Any]],
    ) -> list[SeenMessage]:
        rows = await connection.execute(
            select(Message)
            .where(
                Message.conversation_id == chat.id,
                Message.seq > after,
                Message.delivery_state.in_(("received", "delivered")),
            )
            .order_by(Message.seq)
        )
        return [
            SeenMessage(
                seq=row.seq,
                sender=_SENDERS.get(row.sender, "assistant"),
                text=words(row),
                at=row.delivered_at or row.created_at,
                client_id=row.client_event_id,
                proven=(told := self._told(row, proven)),
                shown=_exact(told, language),
            )
            for row in rows
        ]

    def _told(self, message: Row[Any], proven: list[Row[Any]]) -> Choice | None:
        """The verified change that this message tells. These templates are for nothing else."""
        action = _TOLD_BY.get(message.template)
        write = next((each for each in proven if each.action == action), None)
        payload = payload_of(self._keyring, write)
        if action is None or message.sender == "customer" or payload is None:
            return None
        return choice_of(action, payload)

    def _text(self, row: Row[Any], language: Language, tapped: set[int]) -> str:
        """A tap is stored in English for the desk. The customer sees the label they tapped."""
        text = read_message(self._keyring, row)
        name = _NAME_OF_LABEL.get(text)
        if row.sender == "customer" and row.turn in tapped and name is not None:
            return say_button(name, language)
        return text


async def _tapped_turns(connection: AsyncConnection, conversation_id: UUID) -> set[int]:
    rows = await connection.scalars(
        select(TurnUsage.turn).where(
            TurnUsage.conversation_id == conversation_id, TurnUsage.understood_by == "buttons"
        )
    )
    return set(rows)


async def _open_offer(
    connection: AsyncConnection, offer: PendingOffer, language: Language
) -> OpenOffer:
    seq = await connection.scalar(
        select(Message.seq)
        .join(Proposal, Proposal.shown_message_id == Message.id)
        .where(Proposal.id == offer.id)
    )
    value = choice_of(action_of(offer.payload), offer.payload)
    return OpenOffer(offer.id, value, int(seq or 0), _exact(value, language))


def _exact(value: Choice | None, language: Language) -> list[str]:
    """The words for this day and time in our texts, so that a page can point at them."""
    if value is None or value.date is None or value.slot is None:
        return []
    return [say_date(value.date, language), say_slot(Slot(value.slot), language)]


async def _progress(connection: AsyncConnection, conversation_id: UUID) -> tuple[int, bool]:
    """Where the next look has to start, and whether a message still waits for its delivery.

    A result gets its number when it is stored, and may be delivered after a later message. So
    we stay before the first one that still waits. The later ones are then sent again.
    """
    last, waiting = (
        await connection.execute(
            select(
                func.max(Message.seq),
                func.min(Message.seq).filter(Message.delivery_state == "queued"),
            ).where(Message.conversation_id == conversation_id)
        )
    ).one()
    return (int(last or 0), False) if waiting is None else (int(waiting) - 1, True)


def _own_demo(scope: Scope, conversation_id: UUID) -> tuple[Any, ...]:
    return (
        Conversation.id == conversation_id,
        Conversation.tenant_id == scope.tenant_id,
        Conversation.source == Source.DEMO,
    )
