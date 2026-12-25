"""One customer chat as its customer may see it. The random token in the link is the only key.

We store a digest of the token, so nobody who reads our database can open a chat. The person
with the link is the customer, so they see their own messages and our offers in full. They
never see ids of the case or tenant, internal states, or a message that was not delivered.
"""

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from sqlalchemy import Row, func, select, update
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from app.agent.buttons import BUTTONS
from app.agent.demo_limits import no_messages_left
from app.agent.records import proven_writes, read_message
from app.agent.situation import read_situation
from app.agent.states import State
from app.agent.wording import safe_brand
from app.clock import Clock
from app.console.quick_replies import PRESSABLE, QuickReply, quick_replies
from app.console.scope import Scope
from app.core.tenants import Source
from app.crypto import Keyring, SessionKeys
from app.db.engine import short_transaction
from app.db.models import Conversation, Message, Shipment, Tenant, TurnUsage
from app.language.texts import say_button
from app.language.types import Language

Sender = Literal["customer", "assistant", "person"]
Status = Literal["open", "confirming", "done", "ended", "opted_out"]

_SENDERS: dict[str, Sender] = {"customer": "customer", "operator": "person"}
_STATUS: dict[State, Status] = {
    State.WRITING: "confirming",
    State.RESOLVED: "done",
    State.CLOSED: "ended",
    State.OPTED_OUT: "opted_out",
}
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


@dataclass(frozen=True, slots=True)
class ChatView:
    brand: str
    language: Language
    messages: list[SeenMessage]
    last_seq: int
    status: Status
    answered_by: Literal["assistant", "person"]
    offer_id: UUID | None
    quick_replies: list[QuickReply]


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
            situation = await read_situation(
                connection,
                self._keyring,
                shipment,
                chat,
                await proven_writes(connection, chat.case_id),
            )
            messages = await self._messages(connection, chat, after)
            last_seq, result_waits = await _progress(connection, chat.id)
        automatic = chat.owner == "AI" and mode != "paused"
        offer = situation.offer
        waits = offer is not None and offer.agreed_turn is None
        status = _STATUS.get(situation.state, "open")
        if result_waits and status != "opted_out":
            status = "confirming"  # "done" comes together with the message that says what is done
        return ChatView(
            brand=safe_brand(situation.brand),
            language=situation.language,
            messages=messages,
            last_seq=last_seq,
            status=status,
            answered_by="assistant"
            if automatic and situation.state is not State.NEEDS_HUMAN
            else "person",
            offer_id=offer.id if offer is not None and waits else None,
            quick_replies=quick_replies(situation, automatic=automatic, now=self._clock.now()),
        )

    async def _messages(
        self, connection: AsyncConnection, chat: Row[Any], after: int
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
        tapped = set(
            await connection.scalars(
                select(TurnUsage.turn).where(
                    TurnUsage.conversation_id == chat.id, TurnUsage.understood_by == "buttons"
                )
            )
        )
        language = Language(chat.language or Language.ENGLISH)
        return [
            SeenMessage(
                seq=row.seq,
                sender=_SENDERS.get(row.sender, "assistant"),
                text=self._text(row, language, tapped),
                at=row.delivered_at or row.created_at,
                client_id=row.client_event_id,
            )
            for row in rows
        ]

    def _text(self, row: Row[Any], language: Language, tapped: set[int]) -> str:
        """A tap is stored in English for the desk. The customer sees the label they tapped."""
        text = read_message(self._keyring, row)
        name = _NAME_OF_LABEL.get(text)
        if row.sender == "customer" and row.turn in tapped and name is not None:
            return say_button(name, language)
        return text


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
