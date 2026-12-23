"""The short transactions of a chat turn. Nothing here talks to the TMS or waits for anything.

Each one locks contact, shipment and conversation first (app/core/locks.py), and each one
that speaks to the customer asks the STOP resolver again under that lock.
"""

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import Row, exists, func, insert, or_, select, update
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from app.agent.policy import (
    Draft,
    NewOffer,
    PendingOffer,
    Reply,
    Situation,
    known_details,
)
from app.agent.states import State, check_move
from app.agent.wording import offer_text, opener, outcome_text, reply_text
from app.clock import Clock
from app.core.events import record_event
from app.core.locks import lock_conversation, lock_shipment
from app.core.messages import add_message, message_context
from app.core.proposals import put_proposal, withdraw_offer
from app.core.rules import Reattempt, Slot, parse_payload
from app.core.tenants import TenantContext, load_tenant
from app.crypto import Keyring
from app.db.engine import repeat_lost_races, short_transaction
from app.db.models import UNSETTLED_STATES, Case, Conversation, Message, Outbox, Proposal, Shipment
from app.ingest.cases import import_rows
from app.jobs.silence import cancel_silence_jobs, opener_delivered
from app.language.display import safe_display
from app.language.texts import say
from app.language.types import Language, Understood
from app.outbox.enqueue import FINAL_ACTIONS
from app.outbox.settle import CUSTOMER_CHANGED, Ending, lock_write, settle
from app.safety.suppression import is_suppressed, record_stop
from app.tms.types import Action, NdrRow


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
    silent: bool = False  # after STOP, while a person owns the chat, or while paused
    repeats: int | None = None  # the turn that this delivery repeats, proven by its client id


@dataclass(frozen=True, slots=True)
class View:
    """The chat at one moment. `write` is unfinished, or has a result nobody has heard yet."""

    chat: Situation
    write: UUID | None
    writing: Reattempt | None  # what that write books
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


class ChatStore:
    def __init__(
        self,
        engine: AsyncEngine,
        keyring: Keyring,
        clock: Clock,
        *,
        ops_contact: str | None,
        remind_after: timedelta,
    ) -> None:
        self._engine = engine
        self._keyring = keyring
        self._clock = clock
        self._ops_contact = ops_contact
        self._remind_after = remind_after

    # --- Start

    async def open_chat(
        self, tenant: TenantContext, awb: str, rows: list[NdrRow], *, deadline: float
    ) -> OpenedChat:
        """The chat for this parcel's failed delivery: the one we have, or a new one."""
        shipment_id = await repeat_lost_races(
            self._clock, deadline, lambda: self._import(tenant, awb, rows)
        )
        return await repeat_lost_races(
            self._clock, deadline, lambda: self._open(tenant, shipment_id)
        )

    async def _import(self, tenant: TenantContext, awb: str, rows: list[NdrRow]) -> UUID:
        now = self._clock.now()
        mine = select(Shipment.id).where(Shipment.tenant_id == tenant.id, Shipment.awb == awb)
        waiting = [row for row in rows if row.status != "closed"]
        async with short_transaction(self._engine) as connection:
            await import_rows(
                connection, self._keyring, tenant, waiting, now=now, discovered_by="direct"
            )
            shipment_id = await connection.scalar(mine)
            if shipment_id is None:
                # Somebody else already dealt with this parcel. Remember it as closed, so that
                # the chat can say so and can never book it again.
                latest = max(rows, key=lambda row: row.attempted_at)
                await import_rows(
                    connection, self._keyring, tenant, [latest], now=now, discovered_by="direct"
                )
                shipment_id = (await connection.execute(mine)).scalar_one()
                await connection.execute(
                    update(Case)
                    .where(Case.shipment_id == shipment_id, Case.status == "open")
                    .values(status="closed", updated_at=now)
                )
            return shipment_id

    async def _open(self, tenant: TenantContext, shipment_id: UUID) -> OpenedChat:
        now = self._clock.now()
        async with short_transaction(self._engine) as connection:
            shipment = await lock_shipment(connection, tenant.id, shipment_id)
            case = (
                await connection.execute(select(Case).where(Case.id == shipment.active_case_id))
            ).one()
            suppressed = await is_suppressed(connection, shipment)
            known = (
                await connection.execute(
                    select(Conversation)
                    .where(Conversation.case_id == case.id)
                    .order_by(Conversation.created_at.desc())
                    .limit(1)
                )
            ).one_or_none()
            if known is None:
                return await self._first_message(connection, tenant, case, now, suppressed)
            if suppressed:
                return OpenedChat(known.id, [])
            finished = await _finished_write(connection, case.id)
            if finished is not None:
                return OpenedChat(known.id, [], outcome=finished.id)
            return OpenedChat(known.id, await self._what_stands(connection, known))

    async def _first_message(
        self,
        connection: AsyncConnection,
        tenant: TenantContext,
        case: Row[Any],
        now: datetime,
        suppressed: bool,
    ) -> OpenedChat:
        language, template, text = opener(case.brand, case.reason_code, case.language, case.city)
        state, kind = State.OPENED, "opener"
        if suppressed:
            state = State.OPTED_OUT
        elif case.status != "open":
            state, kind, template = State.CLOSED, "reply", "already_handled"
            text = say(template, language)
        conversation_id = uuid4()
        await connection.execute(
            insert(Conversation).values(
                id=conversation_id,
                tenant_id=tenant.id,
                shipment_id=case.shipment_id,
                case_id=case.id,
                source=tenant.source,
                state=state,
                owner="AI",
                version=1,
                turns=0,
                unclear_turns=0,
                redirects=0,
                language=language,
                last_question=template,
                created_at=now,
                updated_at=now,
                opened_at=None if suppressed else now,
            )
        )
        conversation = await lock_conversation(connection, tenant.id, conversation_id)
        await self._note(
            connection, "chat_opened", conversation, now, code=template, to_state=state
        )
        if suppressed:
            return OpenedChat(conversation_id, [])
        await self._speak(connection, conversation, kind, template, text, now)
        if state is State.OPENED:
            await opener_delivered(connection, conversation, now, remind_after=self._remind_after)
        return OpenedChat(conversation_id, [text])

    async def _what_stands(self, connection: AsyncConnection, chat: Row[Any]) -> list[str]:
        """The first message again, and the offer that a yes would confirm, if there is one."""
        offered = select(Proposal.shown_message_id).where(
            Proposal.conversation_id == chat.id, Proposal.status == "PENDING"
        )
        rows = await connection.execute(
            select(Message)
            .where(
                Message.conversation_id == chat.id,
                Message.delivery_state == "delivered",
                or_(Message.kind == "opener", Message.id.in_(offered), Message.turn == 0),
            )
            .order_by(Message.seq)
        )
        return [self._read(row) for row in rows]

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
    ) -> Turn:
        """Store the message and give it its number. From here on it cannot get lost.

        `ahead` counts the messages that were still waiting for an answer when it came in.
        """

        async def once() -> Turn:
            now = self._clock.now()
            async with short_transaction(self._engine) as connection:
                shipment, chat = await self._lock(connection, conversation_id, source)
                tenant = await load_tenant(connection, self._keyring, chat.tenant_id)
                if tenant.expired(now):
                    raise UnknownConversation
                earlier = await _same_event(connection, conversation_id, client_event_id)
                if earlier is None:
                    await self._store_inbound(connection, chat, text, heard, client_event_id, now)
                number = chat.turns + 1 if earlier is None else chat.turns
                return Turn(
                    tenant_id=chat.tenant_id,
                    shipment_id=shipment.id,
                    conversation_id=chat.id,
                    number=number,
                    saw=number - 1 - ahead,
                    received=received,
                    deadline=deadline,
                    silent=await is_suppressed(connection, shipment)
                    or chat.owner != "AI"
                    or tenant.mode == "paused",
                    repeats=earlier,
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
                case_status = await connection.scalar(
                    select(Case.status).where(Case.id == chat.case_id)
                )
                finished = await _finished_write(connection, chat.case_id)
                write = await _write_with_news(connection, chat.id)
                return View(
                    chat=self._situation(
                        chat,
                        offer=await self._pending_offer(connection, chat.id),
                        finished=finished,
                        case_open=case_status == "open",
                        superseded=shipment.active_case_id != chat.case_id,
                    ),
                    write=write.id if write is not None else None,
                    writing=self._booking_of(write),
                    outcome=finished.id if finished is not None else None,
                )

        return await repeat_lost_races(self._clock, turn.deadline, once)

    async def apply(self, turn: Turn, seen: Situation, step: Reply | NewOffer) -> str | None:
        """Say it, if the chat is still as we saw it. None means: look again."""

        async def once() -> str | None:
            now = self._clock.now()
            async with short_transaction(self._engine) as connection:
                locked = await self._may_speak(connection, turn)
                if locked is None or locked[1].version != seen.version:
                    return None
                chat = locked[1]
                if isinstance(step, NewOffer):
                    return await self._show_offer(connection, chat, seen, step, now)
                return await self._reply(connection, chat, seen, step, now)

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
                if await self._may_speak(connection, turn) is None:
                    return False
                locked = await lock_write(connection, write_id)
                booking = self._booking_of(locked.write)
                if booking is None or locked.write.state not in UNSETTLED_STATES:
                    return False
                draft = Draft(booking.date, booking.slot, booking.note or None)
                await connection.execute(
                    update(Conversation)
                    .where(Conversation.id == turn.conversation_id)
                    .values(
                        draft=self._seal_draft(turn.conversation_id, draft),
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
                    booking,
                    reason=CUSTOMER_CHANGED,
                    text=outcome_text,
                )
                return True

        return await repeat_lost_races(self._clock, turn.deadline, once)

    async def may_speak(self, turn: Turn) -> bool:
        async with short_transaction(self._engine) as connection:
            return await self._may_speak(connection, turn) is not None

    async def said_in(self, turn: Turn, number: int) -> list[str]:
        """What we answered in that turn, for a delivery that is proven to be a repeat."""
        async with short_transaction(self._engine) as connection:
            if await self._may_speak(connection, turn) is None:
                return []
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
            return [self._read(row) for row in rows]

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
    ) -> StopTaken:
        """Suppress, cancel and queue the opt-out in one transaction. Safe to repeat."""

        async def once() -> StopTaken:
            now = self._clock.now()
            async with short_transaction(self._engine) as connection:
                shipment, chat = await self._lock(connection, conversation_id, source)
                earlier = await _same_event(connection, conversation_id, client_event_id)
                if earlier is None:
                    await self._store_inbound(connection, chat, text, heard, client_event_id, now)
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
                    await self._speak(
                        connection,
                        chat,
                        "stop_ack",
                        "opted_out",
                        say("opted_out", Language(chat.language or Language.ENGLISH)),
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
                await self._note(connection, "stop_acknowledged", chat, now)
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

    async def _store_inbound(
        self,
        connection: AsyncConnection,
        chat: Row[Any],
        text: str,
        heard: Understood,
        client_event_id: str | None,
        now: datetime,
    ) -> None:
        await connection.execute(
            update(Conversation)
            .where(Conversation.id == chat.id)
            .values(
                turns=Conversation.turns + 1,
                version=Conversation.version + 1,
                language=heard.language or chat.language,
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
        )
        await cancel_silence_jobs(connection, chat.id, now)
        await self._note(connection, "message_received", chat, now, actor="customer")

    async def _show_offer(
        self,
        connection: AsyncConnection,
        chat: Row[Any],
        seen: Situation,
        step: NewOffer,
        now: datetime,
    ) -> str:
        check_move(State(chat.state), State.AWAITING_CONFIRMATION)
        text = offer_text(step.template, step.payload, seen.language)
        message_id = await self._speak(connection, chat, "reply", step.template, text, now)
        await put_proposal(
            connection,
            self._keyring,
            now,
            chat,
            Action.REATTEMPT,
            step.payload,
            shown_message_id=message_id,
        )
        await self._remember(connection, chat, now, last_question=step.template)
        await self._note(
            connection,
            "offer_shown",
            chat,
            now,
            code=step.template,
            from_state=chat.state,
            to_state=State.AWAITING_CONFIRMATION,
        )
        return text

    async def _reply(
        self,
        connection: AsyncConnection,
        chat: Row[Any],
        seen: Situation,
        step: Reply,
        now: datetime,
    ) -> str:
        check_move(State(chat.state), step.state)
        text = reply_text(step, seen.language, self._ops_contact)
        kind = "handover" if step.template == "handover" else "reply"
        await self._speak(connection, chat, kind, step.template, text, now)
        if step.state is not State.AWAITING_CONFIRMATION:
            await withdraw_offer(connection, now, chat.id)
        draft = step.draft or known_details(seen)
        await self._remember(
            connection,
            chat,
            now,
            state=step.state,
            last_question=step.template,
            unresolved_reason=step.reason,
            unclear_turns=chat.unclear_turns + 1 if step.unclear else 0,
            draft=self._seal_draft(chat.id, draft),
        )
        await self._note(
            connection,
            "reply_sent",
            chat,
            now,
            code=step.template,
            reason=step.reason,
            from_state=chat.state,
            to_state=step.state,
        )
        return text

    async def _remember(
        self, connection: AsyncConnection, chat: Row[Any], now: datetime, **values: Any
    ) -> None:
        cleared = {"unresolved_reason": None, "unclear_turns": 0, "draft": None}
        await connection.execute(
            update(Conversation)
            .where(Conversation.id == chat.id)
            .values(**{**cleared, **values}, version=Conversation.version + 1, updated_at=now)
        )

    async def _speak(
        self,
        connection: AsyncConnection,
        chat: Row[Any],
        kind: str,
        template: str,
        text: str,
        now: datetime,
        *,
        delivery_state: str = "delivered",
    ) -> UUID:
        """Our texts hold a brand, a date and a slot, so staff lists may show them as they are."""
        return await add_message(
            connection,
            self._keyring,
            chat,
            sender="ai",
            kind=kind,
            template=template,
            text=text,
            display_text=text,
            delivery_state=delivery_state,
            now=now,
        )

    async def _note(
        self,
        connection: AsyncConnection,
        event: str,
        chat: Row[Any],
        now: datetime,
        *,
        actor: str = "ai",
        **data: Any,
    ) -> None:
        await record_event(
            connection,
            event,
            tenant_id=chat.tenant_id,
            shipment_id=chat.shipment_id,
            case_id=chat.case_id,
            conversation_id=chat.id,
            actor=actor,
            at=now,
            turn=chat.turns,
            **data,
        )

    def _read(self, message: Row[Any]) -> str:
        return self._keyring.open(message.body, message_context(message.id)).decode()

    # --- Stored details

    def _situation(
        self,
        chat: Row[Any],
        *,
        offer: PendingOffer | None,
        finished: Row[Any] | None,
        case_open: bool,
        superseded: bool,
    ) -> Situation:
        return Situation(
            version=chat.version,
            state=State(chat.state),
            language=Language(chat.language or Language.ENGLISH),
            offer=offer,
            draft=self._open_draft(chat),
            finished=finished is not None,
            booked=self._booking_of(finished),
            case_open=case_open,
            superseded=superseded,
            unclear_turns=chat.unclear_turns,
            last_question=chat.last_question,
            reason=chat.unresolved_reason,
        )

    def _booking_of(self, write: Row[Any] | None) -> Reattempt | None:
        if write is None or write.action != Action.REATTEMPT:
            return None
        raw = self._keyring.open(write.payload, f"outbox.payload:{write.id}")
        payload = parse_payload(Action.REATTEMPT, raw)
        assert isinstance(payload, Reattempt)  # noqa: S101 - parse_payload picks by action
        return payload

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
        if row is None or row.action != Action.REATTEMPT:
            return None
        raw = self._keyring.open(row.payload, f"proposals.payload:{row.id}")
        payload = parse_payload(Action.REATTEMPT, raw)
        assert isinstance(payload, Reattempt)  # noqa: S101 - parse_payload picks by action
        return PendingOffer(row.id, row.digest, row.shown_turn, payload)

    def _seal_draft(self, conversation_id: UUID, draft: Draft) -> bytes | None:
        if draft == Draft():
            return None
        value = {
            "day": draft.day.isoformat() if draft.day else None,
            "slot": draft.slot,
            "note": draft.note,
        }
        return self._keyring.seal_json(value, f"conversations.draft:{conversation_id}")

    def _open_draft(self, chat: Row[Any]) -> Draft:
        if chat.draft is None:
            return Draft()
        value = self._keyring.open_json(chat.draft, f"conversations.draft:{chat.id}")
        return Draft(
            day=date.fromisoformat(value["day"]) if value["day"] else None,
            slot=Slot(value["slot"]) if value["slot"] else None,
            note=value["note"],
        )


async def _finished_write(connection: AsyncConnection, case_id: UUID) -> Row[Any] | None:
    """The verified booking or return of this failed delivery."""
    return (
        await connection.execute(
            select(Outbox)
            .where(
                Outbox.case_id == case_id,
                Outbox.action.in_(FINAL_ACTIONS),
                Outbox.state == "SUCCEEDED",
            )
            .limit(1)
        )
    ).one_or_none()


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
