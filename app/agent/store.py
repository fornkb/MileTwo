"""The short transactions of a chat turn. Nothing here talks to the TMS or waits for anything.

Each one locks contact, shipment and conversation first (app/core/locks.py), and each one
that speaks to the customer asks the STOP resolver again under that lock.
"""

import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import Row, and_, exists, func, insert, or_, select, update
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from app.agent.buttons import BOUND
from app.agent.demo_limits import no_model_calls_left
from app.agent.policy import (
    ADDRESS_QUESTIONS,
    PAUSED_REASON,
    action_of,
    contradicts,
    decide,
    ends_offer,
    only_refuses,
    says_more,
)
from app.agent.records import (
    final_write,
    insert_chat,
    is_same_request,
    note,
    offer_details,
    one_line,
    open_draft,
    payload_of,
    proven_writes,
    read_message,
    remember,
    request_digest,
    seal_draft,
    speak,
)
from app.agent.situation import read_situation
from app.agent.states import State, check_move
from app.agent.steps import (
    Book,
    Draft,
    NewOffer,
    PendingOffer,
    Reply,
    Situation,
    known_details,
    with_payload,
)
from app.agent.wording import Said, outcome_text, words_for
from app.ai.types import Call
from app.clock import Clock
from app.core.locks import lock_conversation, lock_shipment
from app.core.messages import add_message, message_context
from app.core.proposals import Ended, put_proposal, withdraw_offer
from app.core.rules import Payload
from app.core.tenants import (
    Source,
    TenantContext,
    is_paused,
    load_brand_policy,
    load_tenant,
)
from app.crypto import Keyring
from app.db.engine import repeat_lost_races, short_transaction
from app.db.models import (
    UNSETTLED_STATES,
    Case,
    Conversation,
    Message,
    Outbox,
    Proposal,
    Shipment,
    TurnUsage,
)
from app.ingest.cases import case_context
from app.jobs.silence import cancel_silence_jobs
from app.language.display import safe_display
from app.language.texts import say
from app.language.types import Language, Understood
from app.logs import log_event
from app.outbox.enqueue import RECIPIENT_CHANGED
from app.outbox.settle import CUSTOMER_CHANGED, Ending, lock_write, settle
from app.safety.outbound import Known, Projection, project
from app.safety.promises import PromiseBlocked
from app.safety.suppression import is_suppressed, record_stop
from app.tms.types import Action

logger = logging.getLogger(__name__)

_CONFIRMING = "confirming"
_NEW_MESSAGE = "new_message"
_IN_OLD_CHAT = "wrote_in_old_chat"
_CLEAR = "clear"


class UnknownConversation(Exception):
    """No chat with this id for this kind of traffic, or it has expired, or its tenant has."""


class MessageIdReused(Exception):
    """This client id already belongs to a message with another meaning."""


@dataclass(frozen=True, slots=True)
class _Sent:
    """What a client id stands for, so that a repeat of it can only mean the same again."""

    client_id: str
    digest: str
    saw: int
    received: datetime


@dataclass(frozen=True, slots=True)
class Turn:
    """One customer message with its place in the chat, stored before anything slow happens."""

    tenant_id: UUID
    shipment_id: UUID
    conversation_id: UUID
    number: int
    saw: int  # the last turn whose answer the customer can have read before writing this
    received: datetime
    deadline: float  # monotonic
    source: Source = Source.EVAL
    silent: bool = False  # after STOP, or while a person has to answer
    asks: bool = False  # the message is more than thanks, so somebody has to answer it
    repeats: int | None = None  # the turn that this delivery repeats, proven by its client id
    outbound: str | None = field(default=None, repr=False)  # the masked copy a model may see


@dataclass(frozen=True, slots=True)
class View:
    """The chat at one moment. `write` is unfinished, or has a result nobody has heard yet."""

    chat: Situation
    write: UUID | None
    writing: Payload | None  # what that write changes
    outcome: UUID | None
    write_offer: UUID | None = None  # the offer that the customer confirmed with that write


@dataclass(frozen=True, slots=True)
class OpenedChat:
    conversation_id: UUID
    texts: list[str]
    outcome: UUID | None = None  # show this result instead


@dataclass(frozen=True, slots=True)
class StopTaken:
    turn: Turn
    opt_out_id: UUID | None


@dataclass(frozen=True, slots=True)
class News:
    """A finished write whose result still waits in a chat of our own."""

    write: UUID
    turn: Turn


type Reads = Callable[[View], Understood]
"""What the customer's words mean beside the chat they were written in."""

type Hears = Callable[[Payload, str | None, UUID | None], Understood]
"""What the customer's words mean beside this open write. Then: our last question, and the
offer behind the write."""


class ChatStore:
    def __init__(
        self,
        engine: AsyncEngine,
        keyring: Keyring,
        clock: Clock,
        *,
        ops_contact: str | None,
        ai_enabled: bool = False,
    ) -> None:
        self._engine = engine
        self._keyring = keyring
        self._clock = clock
        self._ops_contact = ops_contact
        self._ai_enabled = ai_enabled

    # --- A regular turn

    async def accept(
        self,
        conversation_id: UUID,
        source: str,
        text: str,
        heard: Understood,
        *,
        client_event_id: str | None,
        ahead: int,
        received: datetime,
        deadline: float,
        by: str = "rules",
        hears: Hears | None = None,
        reads: Reads | None = None,
        seen: int | None = None,
        button: str | None = None,
        offer_id: UUID | None = None,
    ) -> Turn:
        """Store the message and give it its number. From here on it cannot get lost.

        `ahead` counts the messages that were still waiting for an answer when it came in.
        A "no" to a write that is still open counts from this commit on. Otherwise the worker
        could send that write again before we get to the answer.
        `seen` is the number of the last message on the customer's screen, if the page says so.
        A yes cannot mean an offer that arrived while they were typing.
        `offer_id` is the offer beside a yes or no button. It proves that they saw that offer.

        A client id that comes again keeps what it was first stored with: what the customer had
        seen, and when. Otherwise "tomorrow" could move, or a yes could reach a newer offer.
        """

        async def once() -> Turn:
            now = self._clock.now()
            async with short_transaction(self._engine) as connection:
                shipment, chat = await self._lock(connection, conversation_id, source)
                tenant = await load_tenant(connection, self._keyring, chat.tenant_id)
                ended = chat.expires_at is not None and chat.expires_at <= now
                if ended or tenant.expired(now):
                    raise UnknownConversation
                earlier = await _same_event(connection, conversation_id, client_event_id)
                digest = self._digest(chat, text, button, offer_id)
                if earlier is not None and not is_same_request(
                    self._keyring, earlier, digest, text
                ):
                    raise MessageIdReused
                before = chat.turns if earlier is None else chat.turns - 1
                if earlier is not None and earlier.saw is not None:
                    saw = earlier.saw
                elif button in BOUND:
                    saw = before
                else:
                    saw = await _last_turn_seen(connection, chat.id, before - ahead, seen)
                since = received
                if earlier is not None and earlier.received_at is not None:
                    since = earlier.received_at
                # A yes or no beside an offer that is no longer open means nothing.
                stale = button in BOUND and not await _is_open(connection, chat.id, offer_id)
                meant = Understood(empty=True) if stale else heard
                outbound = None
                if earlier is None:
                    if hears is not None and chat.state == State.WRITING:
                        await self._hear_during_write(connection, tenant, chat, hears, received)
                    sent = (
                        _Sent(client_event_id, digest, saw, received) if client_event_id else None
                    )
                    outbound = await self._store_inbound(
                        connection, tenant, shipment, chat, text, heard, sent, now, by
                    )
                    chat = await lock_conversation(connection, chat.tenant_id, chat.id)
                suppressed = await is_suppressed(connection, shipment)
                suspended = chat.recipient_changed_at is not None
                nobody_answers = chat.owner != "AI" or tenant.mode == "paused" or suspended
                asks = not _only_polite(meant)
                if suppressed:
                    pass  # never to be answered again
                elif earlier is not None:
                    # Heard before. But if we failed before the answer and a pause began since,
                    # nobody has told the desk.
                    last = tenant.mode == "paused" and earlier.turn == chat.turns and asks
                    ours = chat.owner == "AI" and chat.state != State.WRITING
                    if last and ours and not await _was_answered(connection, chat.id, chat.turns):
                        await self._leave_to_the_desk(connection, chat, now, PAUSED_REASON)
                elif nobody_answers:
                    if shipment.active_case_id != chat.case_id:
                        if asks:
                            await self._leave_to_the_newer_chat(connection, shipment, chat, now)
                    elif suspended:
                        if asks:
                            await self._leave_to_the_desk(connection, chat, now, RECIPIENT_CHANGED)
                    elif chat.owner != "AI":
                        await self._hear_for_the_owner(
                            connection, shipment, chat, meant, reads, saw, received, now, by
                        )
                    elif asks and chat.state != State.WRITING:
                        await self._leave_to_the_desk(connection, chat, now, PAUSED_REASON)
                elif chat.state == State.AWAITING_CONFIRMATION and reads is not None:
                    await self._hear_beside_our_offer(
                        connection, shipment, chat, reads, received, now, by
                    )
                return Turn(
                    tenant_id=chat.tenant_id,
                    shipment_id=shipment.id,
                    conversation_id=chat.id,
                    number=chat.turns,
                    saw=saw,
                    received=since,
                    deadline=deadline,
                    source=tenant.source,
                    silent=suppressed or nobody_answers,
                    asks=asks,
                    repeats=None if earlier is None else earlier.turn,
                    outbound=outbound,
                )

        return await repeat_lost_races(self._clock, deadline, once)

    async def hear_early(
        self,
        conversation_id: UUID,
        source: str,
        client_event_id: str | None,
        *,
        hears: Hears,
        reads: Reads,
        received: datetime,
        deadline: float,
    ) -> None:
        """A no stops a booking that has not left yet, although its own turn has to wait.

        This only leaves a mark. The message is stored, counted and answered in its turn.
        """

        async def once() -> None:
            async with short_transaction(self._engine) as connection:
                shipment, chat = await self._lock(connection, conversation_id, source)
                if await _same_event(connection, conversation_id, client_event_id) is not None:
                    return  # a repeat of something that was heard before
                if chat.state == State.WRITING:
                    for write, payload in await self._open_writes(connection, chat):
                        meant = hears(payload, chat.last_question, write.proposal_id)
                        if contradicts(payload, meant, received):
                            await _mark(connection, chat, CUSTOMER_CHANGED)
                elif chat.state == State.AWAITING_CONFIRMATION:
                    proven = await proven_writes(connection, chat.case_id)
                    now = await read_situation(connection, self._keyring, shipment, chat, proven)
                    if now.offer is None:
                        return
                    meant = reads(View(now, None, None, None))
                    if ends_offer(now.offer.payload, meant, received):
                        await _mark(connection, chat, CUSTOMER_CHANGED)

        await repeat_lost_races(self._clock, deadline, once)

    async def look(self, turn: Turn) -> View | None:
        """The chat as it stands now, or None when we must not say anything any more.

        A pause that began during this turn also ends it. The desk gets the message then.
        """

        async def once() -> View | None:
            async with short_transaction(self._engine) as connection:
                locked = await self._may_speak(connection, turn)
                if locked is None:
                    return None
                shipment, chat = locked
                if await is_paused(connection, turn.tenant_id):
                    if turn.asks:
                        now = self._clock.now()
                        await self._leave_to_the_desk(connection, chat, now, PAUSED_REASON)
                    return None
                proven = await proven_writes(connection, chat.case_id)
                finished = final_write(proven)
                write = await _write_with_news(connection, chat.id)
                return View(
                    chat=await read_situation(connection, self._keyring, shipment, chat, proven),
                    write=write.id if write is not None else None,
                    writing=payload_of(self._keyring, write),
                    outcome=finished.id if finished is not None else None,
                    write_offer=write.proposal_id if write is not None else None,
                )

        return await repeat_lost_races(self._clock, turn.deadline, once)

    async def apply(
        self,
        turn: Turn,
        seen: Situation,
        step: Reply | NewOffer,
        *,
        via: str = "rules",
        heard: Understood | None = None,
    ) -> str | None:
        """Say it, if the chat is still as we saw it. None means: look again.

        `heard` is the message that this answers. It tells why an open offer ends.
        """
        try:
            said = words_for(step, seen, self._ops_contact)
        except PromiseBlocked as error:
            # Something the customer or the client wrote would read as an offer of money.
            log_event(logger, logging.WARNING, "text_blocked", check=error.code)
            step = Reply("handover", State.NEEDS_HUMAN, "text_blocked")
            said = words_for(step, seen, self._ops_contact)

        async def once() -> str | None:
            now = self._clock.now()
            async with short_transaction(self._engine) as connection:
                locked = await self._may_speak(connection, turn)
                if locked is None or locked[1].version != seen.version:
                    return None
                if await is_paused(connection, turn.tenant_id):
                    return None
                if isinstance(step, NewOffer):
                    await self._show_offer(connection, locked[1], seen, step, said, now, via)
                else:
                    await self._reply(connection, locked[1], seen, step, said, now, via, heard)
                return said.text

        return await repeat_lost_races(self._clock, turn.deadline, once)

    async def tell_result(self, turn: Turn, seen: Situation, write_id: UUID) -> str | None:
        """A proven booking or return whose own message was never sent.

        That happens when a person had the chat at that moment and gave it back later.
        """

        async def once() -> str | None:
            now = self._clock.now()
            async with short_transaction(self._engine) as connection:
                locked = await self._may_speak(connection, turn)
                if locked is None or locked[1].version != seen.version:
                    return None
                chat = locked[1]
                query = select(Outbox).where(Outbox.id == write_id, Outbox.state == "SUCCEEDED")
                write = (await connection.execute(query)).one()
                payload = payload_of(self._keyring, write)
                assert payload is not None  # noqa: S101 - only an opt-out has none
                told = (Action(write.action), payload, Ending.SUCCEEDED)
                template, text = outcome_text(*told, chat.language)
                said = Said(text, text, outcome_text(*told, Language.ENGLISH)[1])
                await speak(connection, self._keyring, chat, "reply", template, said, now)
                await remember(connection, chat, now, unresolved_reason=chat.unresolved_reason)
                await note(connection, "reply_sent", chat, now, code=template)
                return text

        return await repeat_lost_races(self._clock, turn.deadline + 1, once)

    async def take_back(self, turn: Turn, write_id: UUID) -> bool:
        """The customer changed their mind while the write was still open.

        True: it was never sent and is over now. A worker that holds it cannot send it any
        more, because it checks again right before that.
        False: it may have left already, so only the TMS can tell what is true. It is marked,
        so that it is read back but never sent again.
        """

        async def once() -> bool:
            now = self._clock.now()
            async with short_transaction(self._engine) as connection:
                allowed = await self._may_speak(connection, turn)
                if allowed is None:
                    return False
                locked = await lock_write(connection, write_id)
                payload = payload_of(self._keyring, locked.write)
                if payload is not None and locked.write.state == Ending.REVIEW:
                    # Nobody knows yet whether it happened. If it did, a person hears of the no.
                    await connection.execute(
                        update(Conversation)
                        .where(Conversation.id == turn.conversation_id)
                        .values(unresolved_reason=CUSTOMER_CHANGED)
                    )
                    return False
                if payload is None or locked.write.state not in UNSETTLED_STATES:
                    return False
                draft = with_payload(open_draft(self._keyring, allowed[1]), payload)
                await connection.execute(
                    update(Conversation)
                    .where(Conversation.id == turn.conversation_id)
                    .values(
                        draft=seal_draft(self._keyring, turn.conversation_id, draft),
                        unresolved_reason=CUSTOMER_CHANGED,
                    )
                )
                if locked.write.state != "PENDING" or locked.write.ever_uncertain:
                    return False
                await settle(
                    connection,
                    self._keyring,
                    now,
                    locked,
                    Ending.CANCELLED,
                    payload,
                    reason=CUSTOMER_CHANGED,
                    text=outcome_text,
                )
                return True

        return await repeat_lost_races(self._clock, turn.deadline, once)

    async def may_speak(self, turn: Turn) -> bool:
        async with short_transaction(self._engine) as connection:
            return await self._may_speak(connection, turn) is not None

    async def has_stopped(self, turn: Turn) -> bool:
        """Whether a STOP came in while we worked. Asked last, right before an answer leaves."""
        async with short_transaction(self._engine) as connection:
            shipment = (
                await connection.execute(select(Shipment).where(Shipment.id == turn.shipment_id))
            ).one()
            state = await connection.scalar(
                select(Conversation.state).where(Conversation.id == turn.conversation_id)
            )
            return state == State.OPTED_OUT or await is_suppressed(connection, shipment)

    async def said_in(
        self, turn: Turn, number: int
    ) -> tuple[list[str], Payload | None, UUID | None]:
        """What we answered in that turn, for a delivery that is proven to be a repeat.

        The payload is that of a finished write, if its result is all we said. Last: the offer
        behind that write.
        """
        async with short_transaction(self._engine) as connection:
            if await self._may_speak(connection, turn) is None:
                return [], None, None
            rows = await connection.execute(
                select(Message)
                .where(
                    Message.conversation_id == turn.conversation_id,
                    Message.turn == number,
                    Message.sender == "ai",
                    Message.delivery_state == "delivered",
                )
                .order_by(Message.seq)
            )
            said = list(rows)
            result_of, offer_id = None, None
            if said and all(row.kind == "outcome" for row in said):
                query = select(Outbox).where(Outbox.id == said[-1].outbox_id)
                write = (await connection.execute(query)).one()
                result_of, offer_id = payload_of(self._keyring, write), write.proposal_id
            return [read_message(self._keyring, row) for row in said], result_of, offer_id

    async def keep_draft(self, turn: Turn, seen: Situation, draft: Draft) -> None:
        """New details that came while a write is open. They are asked about after it."""
        if draft == seen.draft:
            return

        async def once() -> None:
            async with short_transaction(self._engine) as connection:
                if await self._may_speak(connection, turn) is not None:
                    sealed = seal_draft(self._keyring, turn.conversation_id, draft)
                    await connection.execute(
                        update(Conversation)
                        .where(Conversation.id == turn.conversation_id)
                        .values(draft=sealed)
                    )

        await repeat_lost_races(self._clock, turn.deadline + 1, once)

    async def say_confirming(self, turn: Turn, write_id: UUID) -> str | None:
        """Our own chats may wait for the result. Say so once for each write."""

        async def once() -> str | None:
            now = self._clock.now()
            async with short_transaction(self._engine) as connection:
                locked = await self._may_speak(connection, turn)
                if locked is None:
                    return None
                chat = locked[1]
                write = (
                    await connection.execute(select(Outbox).where(Outbox.id == write_id))
                ).one()
                known = await connection.scalar(
                    select(
                        exists().where(
                            Message.conversation_id == chat.id,
                            Message.template == _CONFIRMING,
                            Message.created_at >= write.created_at,
                        )
                    )
                )
                if known or write.state not in UNSETTLED_STATES:
                    return None
                text = say(_CONFIRMING, Language(chat.language or Language.ENGLISH))
                said = Said(text, text, say(_CONFIRMING, Language.ENGLISH))
                await speak(connection, self._keyring, chat, "reply", _CONFIRMING, said, now)
                await note(connection, "reply_sent", chat, now, code=_CONFIRMING)
                return text

        return await repeat_lost_races(self._clock, turn.deadline + 1, once)

    async def untold(self, *, limit: int = 20) -> list[News]:
        """Results that the worker proved while nobody was asking. Judges collect their own."""
        now, deadline = self._clock.now(), self._clock.monotonic() + 15
        async with short_transaction(self._engine) as connection:
            rows = await connection.execute(
                select(Message.outbox_id, Conversation)
                .join(Conversation, Conversation.id == Message.conversation_id)
                .where(
                    Message.kind == "outcome",
                    Message.delivery_state == "queued",
                    Conversation.source != Source.EVAL,
                )
                .order_by(Message.created_at)
                .limit(limit)
            )
            return [
                News(
                    row.outbox_id,
                    Turn(
                        tenant_id=row.tenant_id,
                        shipment_id=row.shipment_id,
                        conversation_id=row.id,
                        number=row.turns,
                        saw=row.turns,
                        received=now,
                        deadline=deadline,
                        source=Source(row.source),
                    ),
                )
                for row in rows
            ]

    async def record_calls(self, turn: Turn, calls: tuple[Call, ...]) -> None:
        """One row for each request to a model. No text, only names, counts and times."""
        if not calls:
            return
        now = self._clock.now()
        async with short_transaction(self._engine) as connection:
            await connection.execute(
                insert(TurnUsage),
                [
                    {
                        "tenant_id": turn.tenant_id,
                        "conversation_id": turn.conversation_id,
                        "turn": turn.number,
                        "understood_by": "ai",
                        "provider": call.provider,
                        "model": call.model[:64],
                        "input_tokens": call.input_tokens,
                        "output_tokens": call.output_tokens,
                        "latency_ms": call.latency_ms,
                        "error_category": None if call.outcome == "ok" else call.outcome[:32],
                        "at": now,
                    }
                    for call in calls
                ],
            )

    # --- STOP

    async def take_stop(
        self,
        conversation_id: UUID,
        source: str,
        text: str,
        heard: Understood,
        *,
        client_event_id: str | None,
        deadline: float,
        by: str = "rules",
        button: str | None = None,
    ) -> StopTaken:
        """Suppress, cancel and queue the opt-out in one transaction. Safe to repeat.

        A STOP under the id of another message still counts. It is then stored without that id.
        """

        async def once() -> StopTaken:
            now = self._clock.now()
            async with short_transaction(self._engine) as connection:
                shipment, chat = await self._lock(connection, conversation_id, source)
                earlier = await _same_event(connection, conversation_id, client_event_id)
                digest = self._digest(chat, text, button, None)
                other = earlier is not None and not is_same_request(
                    self._keyring, earlier, digest, text
                )
                if earlier is None or (other and chat.state != State.OPTED_OUT):
                    tenant = await load_tenant(connection, self._keyring, chat.tenant_id)
                    sent = None
                    if client_event_id is not None and not other:
                        sent = _Sent(client_event_id, digest, chat.turns, now)
                    await self._store_inbound(
                        connection, tenant, shipment, chat, text, heard, sent, now, by
                    )
                stopped = await record_stop(
                    connection,
                    self._keyring,
                    now,
                    shipment,
                    origin="customer",
                    conversation_id=chat.id,
                )
                chat = await lock_conversation(connection, chat.tenant_id, chat.id)
                if stopped.acknowledge:
                    text_ = say("opted_out", Language(chat.language or Language.ENGLISH))
                    await speak(
                        connection,
                        self._keyring,
                        chat,
                        "stop_ack",
                        "opted_out",
                        Said(text_, text_, say("opted_out", Language.ENGLISH)),
                        now,
                        delivery_state="queued",
                    )
                turn = Turn(
                    tenant_id=chat.tenant_id,
                    shipment_id=shipment.id,
                    conversation_id=chat.id,
                    number=chat.turns,
                    saw=chat.turns,
                    received=now,
                    deadline=deadline,
                )
                return StopTaken(turn, stopped.opt_out_id)

        return await repeat_lost_races(self._clock, deadline, once, also_lost_connections=True)

    async def take_acknowledgement(self, turn: Turn) -> str | None:
        """The one answer to STOP. Whoever asks first gets it, everybody else gets nothing."""

        async def once() -> str | None:
            now = self._clock.now()
            async with short_transaction(self._engine) as connection:
                await lock_shipment(connection, turn.tenant_id, turn.shipment_id)
                row = (
                    await connection.execute(
                        update(Message)
                        .where(
                            Message.conversation_id == turn.conversation_id,
                            Message.kind == "stop_ack",
                            Message.delivery_state == "queued",
                        )
                        .values(delivery_state="delivered", delivered_at=now)
                        .returning(Message.id, Message.body)
                    )
                ).one_or_none()
                if row is None:
                    return None
                chat = await lock_conversation(connection, turn.tenant_id, turn.conversation_id)
                await note(connection, "stop_acknowledged", chat, now)
                return self._keyring.open(row.body, message_context(row.id)).decode()

        return await repeat_lost_races(self._clock, turn.deadline + 1, once)

    # --- Shared

    async def _lock(
        self, connection: AsyncConnection, conversation_id: UUID, source: str
    ) -> tuple[Row[Any], Row[Any]]:
        """`source` comes from the route, so a judge's id can never open one of our own chats."""
        found = (
            await connection.execute(
                select(Conversation.tenant_id, Conversation.shipment_id).where(
                    Conversation.id == conversation_id, Conversation.source == source
                )
            )
        ).one_or_none()
        if found is None:
            raise UnknownConversation
        shipment = await lock_shipment(connection, found.tenant_id, found.shipment_id)
        return shipment, await lock_conversation(connection, found.tenant_id, conversation_id)

    def _digest(self, chat: Row[Any], text: str, button: str | None, offer_id: UUID | None) -> str:
        kind, words = ("text", one_line(text)) if button is None else ("button", button)
        beside = None if offer_id is None else str(offer_id)
        return request_digest(self._keyring, chat.tenant_id, kind, words, beside)

    async def _may_speak(
        self, connection: AsyncConnection, turn: Turn
    ) -> tuple[Row[Any], Row[Any]] | None:
        """Not after STOP, not while a person owns the chat, not when a newer message came.

        And not while nobody has checked whether this is still the recipient.
        """
        shipment = await lock_shipment(connection, turn.tenant_id, turn.shipment_id)
        chat = await lock_conversation(connection, turn.tenant_id, turn.conversation_id)
        if (
            chat.state == State.OPTED_OUT
            or chat.owner != "AI"
            or chat.recipient_changed_at is not None
            or chat.turns != turn.number
            or await is_suppressed(connection, shipment)
        ):
            return None
        return shipment, chat

    async def _hear_for_the_owner(
        self,
        connection: AsyncConnection,
        shipment: Row[Any],
        chat: Row[Any],
        heard: Understood,
        reads: Reads | None,
        saw: int,
        received: datetime,
        now: datetime,
        by: str,
    ) -> None:
        """A person owns this chat, so nothing is answered here. Note what it means for them.

        Only a clear yes to their open offer lets that person execute it, by the same rules
        that the automation follows. A no or another wish ends the offer for good, agreed or not.
        The person has to make a new one. Words that we do not understand only end the yes.
        """
        if chat.state in (State.RESOLVED, State.CLOSED):
            if not _only_polite(heard):
                await remember(
                    connection,
                    chat,
                    now,
                    state=State.NEEDS_HUMAN,
                    unresolved_reason=_NEW_MESSAGE,
                )
            return
        if chat.state != State.AWAITING_CONFIRMATION or reads is None:
            return
        proven = await proven_writes(connection, chat.case_id)
        situation = await read_situation(connection, self._keyring, shipment, chat, proven)
        offer = situation.offer
        if offer is None:
            return
        meant = reads(View(situation, None, None, None))
        step = decide(situation, meant, saw=saw, received=received, now=now)
        if isinstance(step, Book):
            # After "or would Friday be better?" a typed yes can mean either. A button cannot.
            doubtful = by == "rules" and await _doubt_since(connection, offer.id, chat.turns)
            if offer.agreed_turn is not None or doubtful:
                return
            await _set_agreement(connection, offer.id, chat.turns)
            await note(connection, "offer_agreed", chat, now, actor="customer", via=by)
        elif _only_polite(meant):
            return
        elif ends_offer(offer.payload, meant, received):
            if offer.agreed_turn is not None:
                await _set_agreement(connection, offer.id, None)
            why = Ended.DECLINED if only_refuses(offer.payload, meant) else Ended.CHANGED
            await self._end_offer(connection, chat, offer, now, why, by)
            await remember(
                connection,
                chat,
                now,
                state=State.NEEDS_HUMAN,
                unresolved_reason=_NEW_MESSAGE,
                last_question=None,  # so a bare yes answers nothing
            )
        elif offer.agreed_turn is not None and not meant.plain_yes:
            await _set_agreement(connection, offer.id, None)
            await note(connection, "agreement_ended", chat, now, actor="customer", via=by)

    async def _hear_beside_our_offer(
        self,
        connection: AsyncConnection,
        shipment: Row[Any],
        chat: Row[Any],
        reads: Reads,
        received: datetime,
        now: datetime,
        by: str,
    ) -> None:
        """A no to our own offer counts from here on, even if we never get to answer it.

        The answer ends or repeats the offer and clears this mark. If the process ended before
        that, the mark is still there when the next message comes. The offer is over then, so a
        yes leads to a new offer and not to a booking.
        """
        proven = await proven_writes(connection, chat.case_id)
        situation = await read_situation(connection, self._keyring, shipment, chat, proven)
        offer = situation.offer
        if offer is None:
            return
        meant = reads(View(situation, None, None, None))
        if meant.unknown or ends_offer(offer.payload, meant, received):
            await _mark(connection, chat, CUSTOMER_CHANGED)
        elif chat.unresolved_reason == CUSTOMER_CHANGED:
            await self._end_offer(connection, chat, offer, now, Ended.CHANGED, by)
            await remember(connection, chat, now, state=State.COLLECTING)

    async def _end_offer(
        self,
        connection: AsyncConnection,
        chat: Row[Any],
        offer: PendingOffer,
        now: datetime,
        why: Ended,
        by: str,
    ) -> None:
        await withdraw_offer(connection, now, chat.id, why)
        action = action_of(offer.payload).value
        await note(
            connection,
            "offer_declined",
            chat,
            now,
            actor="customer",
            code=why.value,
            action=action,
            via=by,
        )

    async def _leave_to_the_desk(
        self, connection: AsyncConnection, chat: Row[Any], now: datetime, reason: str
    ) -> None:
        """The automation does not answer, so the message must reach a person."""
        if chat.recipient_changed_at is not None:
            reason = RECIPIENT_CHANGED  # they have to know this first, whatever else happened
        if chat.state == State.NEEDS_HUMAN:
            return
        if chat.state == State.WRITING:
            await _mark(connection, chat, reason)
            return
        if chat.owner != "AI" and chat.state not in (State.RESOLVED, State.CLOSED):
            # It is with a person already. A new version makes them look at it again.
            await remember(connection, chat, now, unresolved_reason=reason)
            return
        await withdraw_offer(connection, now, chat.id, Ended.HANDED_OVER)
        await cancel_silence_jobs(connection, chat.id, now)
        await remember(connection, chat, now, state=State.NEEDS_HUMAN, unresolved_reason=reason)
        await note(connection, "handed_over", chat, now, reason=reason)

    async def _leave_to_the_newer_chat(
        self, connection: AsyncConnection, shipment: Row[Any], old: Row[Any], now: datetime
    ) -> None:
        """The delivery failed again since, and this chat ended with the older failure.

        A parcel has one open chat, so the desk hears of the message in the newest one. If no
        chat was opened for the newer failure, one begins here, without a first message.
        """
        newest = Conversation.case_id == shipment.active_case_id
        query = select(Conversation.id).where(newest).order_by(Conversation.created_at.desc())
        current = await connection.scalar(query.limit(1))
        if current is not None:
            chat = await lock_conversation(connection, old.tenant_id, current)
            await self._leave_to_the_desk(connection, chat, now, _IN_OLD_CHAT)
            return
        case = (
            await connection.execute(select(Case).where(Case.id == shipment.active_case_id))
        ).one()
        chat = await insert_chat(
            connection,
            case,
            now,
            source=old.source,
            state=State.NEEDS_HUMAN,
            language=old.language,
            unresolved_reason=_IN_OLD_CHAT,
        )
        await note(connection, "handed_over", chat, now, reason=_IN_OLD_CHAT)

    async def _hear_during_write(
        self,
        connection: AsyncConnection,
        tenant: TenantContext,
        chat: Row[Any],
        hears: Hears,
        received: datetime,
    ) -> None:
        """A "no" counts from now on. Where nobody answers, other words wait for a person."""
        for write, payload in await self._open_writes(connection, chat):
            heard = hears(payload, chat.last_question, write.proposal_id)
            if contradicts(payload, heard, received):
                await _mark(connection, chat, CUSTOMER_CHANGED)
            elif says_more(payload, heard, received) or heard.unknown or heard.off_topic:
                if chat.owner != "AI":
                    await _mark(connection, chat, _NEW_MESSAGE)
                elif tenant.mode == "paused":
                    await _mark(connection, chat, PAUSED_REASON)

    async def _open_writes(
        self, connection: AsyncConnection, chat: Row[Any]
    ) -> list[tuple[Row[Any], Payload]]:
        rows = await connection.execute(
            select(Outbox).where(
                Outbox.conversation_id == chat.id,
                Outbox.action != Action.OPT_OUT,
                Outbox.state.in_(UNSETTLED_STATES),
            )
        )
        found = [(row, payload_of(self._keyring, row)) for row in rows]
        return [(row, payload) for row, payload in found if payload is not None]

    async def _store_inbound(
        self,
        connection: AsyncConnection,
        tenant: TenantContext,
        shipment: Row[Any],
        chat: Row[Any],
        text: str,
        heard: Understood,
        sent: _Sent | None,
        now: datetime,
        by: str,
    ) -> str | None:
        """Returns the masked copy that a model may see, or None when it may see nothing."""
        case = (await connection.execute(select(Case).where(Case.id == chat.case_id))).one()
        policy = await load_brand_policy(connection, chat.tenant_id, case.brand)
        spoken = heard.language if heard.language in policy.languages else None
        projection = self._projection(tenant, shipment, chat, case, text, heard, by)
        if projection.text is not None and await no_model_calls_left(connection, tenant, now):
            projection = Projection(None, "demo_limit")
        await connection.execute(
            update(Conversation)
            .where(Conversation.id == chat.id)
            .values(
                turns=Conversation.turns + 1,
                version=Conversation.version + 1,
                language=spoken or chat.language,
                replied_at=func.coalesce(Conversation.replied_at, now),
                last_inbound_at=now,
                updated_at=now,
            )
        )
        chat = await lock_conversation(connection, chat.tenant_id, chat.id)
        await add_message(
            connection,
            self._keyring,
            chat,
            sender="customer",
            kind="inbound",
            text=text,
            display_text=safe_display(text),
            delivery_state="received",
            client_event_id=sent.client_id if sent is not None else None,
            request_digest=sent.digest if sent is not None else None,
            saw=sent.saw if sent is not None else None,
            received_at=sent.received if sent is not None else None,
            now=now,
            classifier_input=projection.text,
            classifier_skip_reason=None if projection.text is not None else projection.reason,
        )
        await connection.execute(
            insert(TurnUsage).values(
                tenant_id=chat.tenant_id,
                conversation_id=chat.id,
                turn=chat.turns,
                understood_by=by,
                latency_ms=0,
                at=now,
            )
        )
        await cancel_silence_jobs(connection, chat.id, now)
        await note(connection, "message_received", chat, now, actor="customer")
        if heard.never_came and chat.attempt_disputed_at is None:
            # Only shown to the desk. It proves nothing and changes no answer.
            await connection.execute(
                update(Conversation)
                .where(Conversation.id == chat.id)
                .values(attempt_disputed_at=now)
            )
            await note(connection, "attempt_disputed", chat, now, actor="customer")
        return projection.text

    def _projection(
        self,
        tenant: TenantContext,
        shipment: Row[Any],
        chat: Row[Any],
        case: Row[Any],
        text: str,
        heard: Understood,
        by: str,
    ) -> Projection:
        """What a model would see. Decided here, once, and stored beside the message."""
        if by != "rules" or heard.stop or not heard.unknown:
            return Projection(None, _CLEAR)
        if not self._ai_enabled or not tenant.ai_enabled:
            return Projection(None, "ai_off")
        if tenant.mode == "paused":
            return Projection(None, "paused")
        if chat.recipient_changed_at is not None:  # we may not know the writer's name any more
            return Projection(None, "not_needed")
        if chat.owner != "AI" or chat.state in (State.NEEDS_HUMAN, State.RESOLVED, State.WRITING):
            return Projection(None, "not_needed")
        if chat.last_question in ADDRESS_QUESTIONS or heard.address is not None:
            return Projection(None, "address_talk")
        private = self._keyring.open_json(case.pii, case_context(case.id))
        draft, address = open_draft(self._keyring, chat), private["address"]
        places = [address.get(part) for part in ("line1", "landmark", "city", "pincode")]
        places += [case.city, draft.house, draft.landmark, draft.city, draft.pincode]
        known = Known(
            name=private["name"],
            phone=private["phone"],
            awb=shipment.awb,
            brand=case.brand,
            places=tuple(place for place in places if place),
        )
        return project(text, known)

    async def _show_offer(
        self,
        connection: AsyncConnection,
        chat: Row[Any],
        seen: Situation,
        step: NewOffer,
        said: Said,
        now: datetime,
        via: str,
    ) -> None:
        check_move(State(chat.state), State.AWAITING_CONFIRMATION)
        action = action_of(step.payload)
        message_id = await speak(connection, self._keyring, chat, "reply", step.template, said, now)
        proposal_id, _ = await put_proposal(
            connection,
            self._keyring,
            now,
            chat,
            action,
            step.payload,
            shown_message_id=message_id,
        )
        draft = with_payload(step.draft or known_details(seen), step.payload)
        await remember(
            connection,
            chat,
            now,
            last_question=step.template,
            draft=seal_draft(self._keyring, chat.id, draft),
        )
        await note(
            connection,
            "offer_shown",
            chat,
            now,
            code=step.template,
            action=action.value,
            via=via,
            from_state=chat.state,
            to_state=State.AWAITING_CONFIRMATION,
            **await offer_details(connection, self._keyring, chat, proposal_id, step.payload),
        )

    async def _reply(
        self,
        connection: AsyncConnection,
        chat: Row[Any],
        seen: Situation,
        step: Reply,
        said: Said,
        now: datetime,
        via: str,
        heard: Understood | None,
    ) -> None:
        check_move(State(chat.state), step.state)
        kind = "handover" if step.template == "handover" else "reply"
        await speak(connection, self._keyring, chat, kind, step.template, said, now)
        if step.state is not State.AWAITING_CONFIRMATION:
            await withdraw_offer(connection, now, chat.id, _why_over(seen, step, heard))
        draft = step.draft or known_details(seen)
        await remember(
            connection,
            chat,
            now,
            state=step.state,
            last_question=step.template,
            unresolved_reason=step.reason,
            unclear_turns=chat.unclear_turns + 1 if step.unclear else 0,
            redirects=chat.redirects + 1 if step.redirect else chat.redirects,
            draft=seal_draft(self._keyring, chat.id, draft),
        )
        await note(
            connection,
            "reply_sent",
            chat,
            now,
            code=step.template,
            kind=step.lead,
            reason=step.reason,
            **_named(step, heard),
            via=via,
            from_state=chat.state,
            to_state=step.state,
        )


def _named(step: Reply, heard: Understood | None) -> dict[str, Any]:
    """What the message gave us, for the line under it at the desk. Never an address itself."""
    named: dict[str, Any] = {}
    if heard is not None and (parts := heard.address) is not None:
        given = {"house": parts.house, "landmark": parts.landmark, "pincode": parts.pincode}
        named["given"] = "-".join(part for part, value in given.items() if value) or None
        named["digits"] = parts.pin_digits if parts.bad_pincode else None
    if step.wish is not None:
        named["wish_day"] = None if step.wish.day is None else step.wish.day.isoformat()
        named["wish_slot"] = step.wish.slot
    return named


def _only_polite(heard: Understood) -> bool:
    """Nothing, or just thanks. It changes nothing that was agreed before."""
    return heard.empty or heard == Understood(thanks=True, language=heard.language)


def _why_over(seen: Situation, step: Reply, heard: Understood | None) -> Ended:
    """Why this answer ends the offer that was open."""
    if step.state is State.NEEDS_HUMAN:
        refused = heard is not None and (heard.no or heard.maybe_stop)
        return Ended.DECLINED if refused else Ended.HANDED_OVER
    if heard is None or seen.offer is None or not only_refuses(seen.offer.payload, heard):
        return Ended.CHANGED
    return Ended.DECLINED


async def _mark(connection: AsyncConnection, chat: Row[Any], reason: str) -> None:
    """For the moment when the running write settles. Nothing outweighs a change of mind."""
    if chat.unresolved_reason is None or reason == CUSTOMER_CHANGED:
        await connection.execute(
            update(Conversation)
            .where(Conversation.id == chat.id)
            .values(unresolved_reason=reason, version=Conversation.version + 1)
        )


async def _set_agreement(connection: AsyncConnection, proposal_id: UUID, turn: int | None) -> None:
    await connection.execute(
        update(Proposal).where(Proposal.id == proposal_id).values(agreed_turn=turn)
    )


async def _doubt_since(connection: AsyncConnection, proposal_id: UUID, turn: int) -> bool:
    """Can a typed yes in this turn mean something else than this offer?

    It can if we said anything after the message that shows the offer, or if the customer wrote
    something before this turn that the rules could not place.
    """
    shown = (
        select(Message.conversation_id, Message.seq)
        .join(Proposal, Proposal.shown_message_id == Message.id)
        .where(Proposal.id == proposal_id)
        .subquery()
    )
    return bool(
        await connection.scalar(
            select(
                exists().where(
                    Message.conversation_id == shown.c.conversation_id,
                    Message.seq > shown.c.seq,
                    or_(
                        and_(
                            Message.sender != "customer",
                            Message.delivery_state == "delivered",
                        ),
                        and_(
                            Message.sender == "customer",
                            Message.turn < turn,
                            Message.classifier_skip_reason.is_distinct_from(_CLEAR),
                        ),
                    ),
                )
            )
        )
    )


async def _last_turn_seen(
    connection: AsyncConnection, conversation_id: UUID, saw: int, seen: int | None
) -> int:
    if seen is None:
        return saw
    unseen = await connection.scalar(
        select(func.min(Message.turn)).where(
            Message.conversation_id == conversation_id,
            Message.seq > seen,
            Message.sender != "customer",
            Message.delivery_state == "delivered",
        )
    )
    return saw if unseen is None else min(saw, unseen - 1)


async def _write_with_news(connection: AsyncConnection, conversation_id: UUID) -> Row[Any] | None:
    """A write that is still open, or whose result nobody has delivered yet."""
    untold = exists().where(
        Message.outbox_id == Outbox.id,
        Message.kind == "outcome",
        Message.delivery_state == "queued",
    )
    return (
        await connection.execute(
            select(Outbox)
            .where(
                Outbox.conversation_id == conversation_id,
                or_(Outbox.state.in_(UNSETTLED_STATES), untold),
            )
            .order_by(Outbox.created_at.desc())
            .limit(1)
        )
    ).one_or_none()


async def _was_answered(connection: AsyncConnection, conversation_id: UUID, turn: int) -> bool:
    answer = exists().where(
        Message.conversation_id == conversation_id,
        Message.turn == turn,
        Message.sender != "customer",
        Message.delivery_state == "delivered",
    )
    return bool(await connection.scalar(select(answer)))


async def _is_open(
    connection: AsyncConnection, conversation_id: UUID, offer_id: UUID | None
) -> bool:
    """Does this offer still wait for an answer, or its write for a result?"""
    if offer_id is None:
        return False
    writing = exists().where(Outbox.proposal_id == Proposal.id, Outbox.state.in_(UNSETTLED_STATES))
    query = select(Proposal.id).where(
        Proposal.id == offer_id,
        Proposal.conversation_id == conversation_id,
        or_(Proposal.status == "PENDING", writing),
    )
    return await connection.scalar(query) is not None


async def _same_event(
    connection: AsyncConnection, conversation_id: UUID, client_event_id: str | None
) -> Row[Any] | None:
    if client_event_id is None:
        return None
    query = select(Message).where(
        Message.conversation_id == conversation_id,
        Message.client_event_id == client_event_id,
    )
    return (await connection.execute(query)).one_or_none()
