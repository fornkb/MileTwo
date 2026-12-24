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

from sqlalchemy import Row, exists, func, insert, or_, select, update
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from app.agent.policy import ADDRESS_QUESTIONS, action_of
from app.agent.records import (
    final_write,
    note,
    open_draft,
    payload_of,
    proven_writes,
    read_message,
    remember,
    seal_draft,
    speak,
)
from app.agent.states import State, check_move
from app.agent.steps import (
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
from app.core.proposals import put_proposal, withdraw_offer
from app.core.rules import Payload, parse_payload
from app.core.tenants import Source, load_brand_policy, load_tenant
from app.crypto import Keyring
from app.db.engine import repeat_lost_races, short_transaction
from app.db.models import (
    UNSETTLED_STATES,
    Case,
    Conversation,
    Message,
    Outbox,
    Proposal,
    TurnUsage,
)
from app.ingest.cases import case_context
from app.jobs.silence import cancel_silence_jobs
from app.language.display import safe_display
from app.language.texts import say
from app.language.types import Language, Understood
from app.logs import log_event
from app.outbox.settle import CUSTOMER_CHANGED, Ending, lock_write, settle
from app.safety.outbound import Known, Projection, project
from app.safety.promises import PromiseBlocked
from app.safety.suppression import is_suppressed, record_stop
from app.tms.types import Action

logger = logging.getLogger(__name__)

_CONFIRMING = "confirming"


class UnknownConversation(Exception):
    """No chat with this id for this kind of traffic, or its tenant has expired."""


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
    silent: bool = False  # after STOP, while a person owns the chat, or while paused
    repeats: int | None = None  # the turn that this delivery repeats, proven by its client id
    outbound: str | None = field(default=None, repr=False)  # the masked copy a model may see


@dataclass(frozen=True, slots=True)
class View:
    """The chat at one moment. `write` is unfinished, or has a result nobody has heard yet."""

    chat: Situation
    write: UUID | None
    writing: Payload | None  # what that write changes
    outcome: UUID | None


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


type Refuses = Callable[[Payload, str | None, datetime], bool]
"""Do the customer's words speak against this open write? Second: our last question."""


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
        refuses: Refuses | None = None,
    ) -> Turn:
        """Store the message and give it its number. From here on it cannot get lost.

        `ahead` counts the messages that were still waiting for an answer when it came in.
        A "no" to a write that is still open counts from this commit on. Otherwise the worker
        could send that write again before we get to the answer.
        """

        async def once() -> Turn:
            now = self._clock.now()
            async with short_transaction(self._engine) as connection:
                shipment, chat = await self._lock(connection, conversation_id, source)
                tenant = await load_tenant(connection, self._keyring, chat.tenant_id)
                if tenant.expired(now):
                    raise UnknownConversation
                earlier = await _same_event(connection, conversation_id, client_event_id)
                outbound = None
                if earlier is None:
                    if refuses is not None and chat.state == State.WRITING:
                        await self._mark_refusal(connection, chat, refuses, received)
                    outbound = await self._store_inbound(
                        connection, shipment, chat, text, heard, client_event_id, now, by
                    )
                number = chat.turns + 1 if earlier is None else chat.turns
                return Turn(
                    tenant_id=chat.tenant_id,
                    shipment_id=shipment.id,
                    conversation_id=chat.id,
                    number=number,
                    saw=number - 1 - ahead,
                    received=received,
                    deadline=deadline,
                    source=tenant.source,
                    silent=await is_suppressed(connection, shipment)
                    or chat.owner != "AI"
                    or tenant.mode == "paused",
                    repeats=earlier,
                    outbound=outbound,
                )

        return await repeat_lost_races(self._clock, deadline, once)

    async def look(self, turn: Turn) -> View | None:
        """The chat as it stands now, or None when we must not say anything any more."""

        async def once() -> View | None:
            async with short_transaction(self._engine) as connection:
                locked = await self._may_speak(connection, turn)
                if locked is None:
                    return None
                shipment, chat = locked
                proven = await proven_writes(connection, chat.case_id)
                finished = final_write(proven)
                write = await _write_with_news(connection, chat.id)
                return View(
                    chat=await self._situation(connection, shipment, chat, proven),
                    write=write.id if write is not None else None,
                    writing=payload_of(self._keyring, write),
                    outcome=finished.id if finished is not None else None,
                )

        return await repeat_lost_races(self._clock, turn.deadline, once)

    async def apply(
        self, turn: Turn, seen: Situation, step: Reply | NewOffer, *, via: str = "rules"
    ) -> str | None:
        """Say it, if the chat is still as we saw it. None means: look again."""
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
                if isinstance(step, NewOffer):
                    await self._show_offer(connection, locked[1], seen, step, said, now, via)
                else:
                    await self._reply(connection, locked[1], seen, step, said, now, via)
                return said.text

        return await repeat_lost_races(self._clock, turn.deadline, once)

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

    async def said_in(self, turn: Turn, number: int) -> tuple[list[str], Payload | None]:
        """What we answered in that turn, for a delivery that is proven to be a repeat.

        The payload is that of a finished write, if its result is all we said.
        """
        async with short_transaction(self._engine) as connection:
            if await self._may_speak(connection, turn) is None:
                return [], None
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
            result_of = None
            if said and all(row.kind == "outcome" for row in said):
                query = select(Outbox).where(Outbox.id == said[-1].outbox_id)
                result_of = payload_of(self._keyring, (await connection.execute(query)).one())
            return [read_message(self._keyring, row) for row in said], result_of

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
                await speak(
                    connection, self._keyring, chat, "reply", _CONFIRMING, Said(text, text), now
                )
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
    ) -> StopTaken:
        """Suppress, cancel and queue the opt-out in one transaction. Safe to repeat."""

        async def once() -> StopTaken:
            now = self._clock.now()
            async with short_transaction(self._engine) as connection:
                shipment, chat = await self._lock(connection, conversation_id, source)
                earlier = await _same_event(connection, conversation_id, client_event_id)
                if earlier is None:
                    await self._store_inbound(
                        connection, shipment, chat, text, heard, client_event_id, now, by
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
                        Said(text_, text_),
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

    async def _may_speak(
        self, connection: AsyncConnection, turn: Turn
    ) -> tuple[Row[Any], Row[Any]] | None:
        """Not after STOP, not while a person owns the chat, not when a newer message came."""
        shipment = await lock_shipment(connection, turn.tenant_id, turn.shipment_id)
        chat = await lock_conversation(connection, turn.tenant_id, turn.conversation_id)
        if (
            chat.state == State.OPTED_OUT
            or chat.owner != "AI"
            or chat.turns != turn.number
            or await is_suppressed(connection, shipment)
        ):
            return None
        return shipment, chat

    async def _mark_refusal(
        self, connection: AsyncConnection, chat: Row[Any], refuses: Refuses, received: datetime
    ) -> None:
        query = select(Outbox).where(
            Outbox.conversation_id == chat.id,
            Outbox.action != Action.OPT_OUT,
            Outbox.state.in_(UNSETTLED_STATES),
        )
        for write in await connection.execute(query):
            payload = payload_of(self._keyring, write)
            if payload is not None and refuses(payload, chat.last_question, received):
                await connection.execute(
                    update(Conversation)
                    .where(Conversation.id == chat.id)
                    .values(unresolved_reason=CUSTOMER_CHANGED)
                )

    async def _store_inbound(
        self,
        connection: AsyncConnection,
        shipment: Row[Any],
        chat: Row[Any],
        text: str,
        heard: Understood,
        client_event_id: str | None,
        now: datetime,
        by: str,
    ) -> str | None:
        """Returns the masked copy that a model may see, or None when it may see nothing."""
        case = (await connection.execute(select(Case).where(Case.id == chat.case_id))).one()
        policy = await load_brand_policy(connection, chat.tenant_id, case.brand)
        spoken = heard.language if heard.language in policy.languages else None
        projection = self._projection(shipment, chat, case, text, heard, by)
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
            client_event_id=client_event_id,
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
        return projection.text

    def _projection(
        self,
        shipment: Row[Any],
        chat: Row[Any],
        case: Row[Any],
        text: str,
        heard: Understood,
        by: str,
    ) -> Projection:
        """What a model would see. Decided here, once, and stored beside the message."""
        if by != "rules" or heard.stop or not heard.unknown:
            return Projection(None, "clear")
        if not self._ai_enabled:
            return Projection(None, "ai_off")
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
        await put_proposal(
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
    ) -> None:
        check_move(State(chat.state), step.state)
        kind = "handover" if step.template == "handover" else "reply"
        await speak(connection, self._keyring, chat, kind, step.template, said, now)
        if step.state is not State.AWAITING_CONFIRMATION:
            await withdraw_offer(connection, now, chat.id)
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
            via=via,
            from_state=chat.state,
            to_state=step.state,
        )

    async def _situation(
        self,
        connection: AsyncConnection,
        shipment: Row[Any],
        chat: Row[Any],
        proven: list[Row[Any]],
    ) -> Situation:
        case = (await connection.execute(select(Case).where(Case.id == chat.case_id))).one()
        policy = await load_brand_policy(connection, chat.tenant_id, case.brand)
        finished = final_write(proven)
        return Situation(
            version=chat.version,
            state=State(chat.state),
            language=Language(chat.language or Language.ENGLISH),
            brand=case.brand,
            city=case.city,
            payment_mode=case.payment_mode,
            actions=frozenset(Action(each) for each in policy.actions),
            languages=frozenset(Language(each) for each in policy.languages),
            tone=policy.tone,
            offer=await self._pending_offer(connection, chat.id),
            draft=open_draft(self._keyring, chat),
            done=frozenset(Action(write.action) for write in proven),
            finished=finished is not None,
            booked=payload_of(self._keyring, finished),
            case_open=case.status == "open",
            superseded=shipment.active_case_id != chat.case_id,
            unclear_turns=chat.unclear_turns,
            redirects=chat.redirects,
            last_question=chat.last_question,
            reason=chat.unresolved_reason,
        )

    async def _pending_offer(
        self, connection: AsyncConnection, conversation_id: UUID
    ) -> PendingOffer | None:
        row = (
            await connection.execute(
                select(Proposal).where(
                    Proposal.conversation_id == conversation_id, Proposal.status == "PENDING"
                )
            )
        ).one_or_none()
        if row is None:
            return None
        raw = self._keyring.open(row.payload, f"proposals.payload:{row.id}")
        payload = parse_payload(Action(row.action), raw)
        return PendingOffer(row.id, row.digest, row.shown_turn, payload)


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


async def _same_event(
    connection: AsyncConnection, conversation_id: UUID, client_event_id: str | None
) -> int | None:
    if client_event_id is None:
        return None
    return await connection.scalar(
        select(Message.turn).where(
            Message.conversation_id == conversation_id,
            Message.client_event_id == client_event_id,
        )
    )
