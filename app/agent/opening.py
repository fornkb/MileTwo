"""The first message of a chat: when somebody starts it, or when a delivery just failed.

Both ways use the same text and the same checks. The second one is a stored job, so a restart
can delay an opener but can never send it twice.

The customer may have opted out at the courier, and then only the TMS knows it. So the parcel
is read before the first word. Nobody waits for an automatic opener, so without that read it
stays unsent. Somebody who starts a chat does wait, so there the read may fail.
"""

from datetime import datetime, timedelta
from typing import Any
from uuid import UUID

from sqlalchemy import Row, exists, or_, select, update
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from app.agent.records import (
    chat_expiry,
    final_write,
    insert_chat,
    note,
    payload_of,
    proven_writes,
    read_message,
    speak,
)
from app.agent.states import State
from app.agent.store import OpenedChat
from app.agent.wording import Said, opener, outcome_text
from app.clock import Clock
from app.core.locks import lock_shipment
from app.core.tenants import Source, TenantContext, load_brand_policy, load_tenant
from app.crypto import Keyring
from app.db.engine import repeat_lost_races, short_transaction
from app.db.lease import LeaseToken, assert_fence
from app.db.models import Case, Conversation, Message, Proposal, Shipment
from app.ingest.cases import FIRST_CONTACT_TARGET, import_rows
from app.jobs.quiet import QuietHours
from app.jobs.silence import PAUSE_RECHECK, opener_delivered
from app.jobs.store import finish_job, postpone_job
from app.language.texts import say
from app.language.types import Language
from app.outbox.settle import CUSTOMER_CHANGED, Ending
from app.safety.suppression import heed_tms_stop, is_suppressed
from app.tms.client import TmsClient
from app.tms.types import Action, Failure, Lane, NdrRow, ShipmentView, TmsReadFailed

_READ_SECONDS = 6.0  # other jobs wait behind this one
_BUSY_RETRY = timedelta(seconds=15)  # the key is only busy, and somebody may be watching a demo
_NO_CALL_LEFT = frozenset({Failure.BUDGET, Failure.THROTTLED})


class Openings:
    def __init__(
        self,
        engine: AsyncEngine,
        client: TmsClient,
        keyring: Keyring,
        clock: Clock,
        *,
        remind_after: timedelta,
        quiet: QuietHours | None = None,
    ) -> None:
        self._engine = engine
        self._client = client
        self._keyring = keyring
        self._clock = clock
        self._remind_after = remind_after
        self._quiet = quiet

    # --- Somebody starts the chat

    async def has_chat(self, tenant: TenantContext, awb: str, ndr_id: str | None = None) -> bool:
        """About this failed delivery, or about any of the parcel."""
        about = [] if ndr_id is None else [Case.ndr_id == ndr_id]
        async with short_transaction(self._engine) as connection:
            found = await connection.scalar(
                select(
                    exists().where(
                        Shipment.tenant_id == tenant.id,
                        Shipment.awb == awb,
                        Conversation.shipment_id == Shipment.id,
                        Case.id == Conversation.case_id,
                        *about,
                    )
                )
            )
            return bool(found)

    async def open_chat(
        self,
        tenant: TenantContext,
        awb: str,
        rows: list[NdrRow],
        view: ShipmentView | None,
        *,
        deadline: float,
    ) -> OpenedChat:
        """The chat for this parcel's failed delivery: the one we have, or a new one."""
        shipment_id = await repeat_lost_races(
            self._clock, deadline, lambda: self._import(tenant, awb, rows)
        )
        return await repeat_lost_races(
            self._clock, deadline, lambda: self._open(tenant, shipment_id, view)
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

    async def _open(
        self, tenant: TenantContext, shipment_id: UUID, view: ShipmentView | None
    ) -> OpenedChat:
        now = self._clock.now()
        async with short_transaction(self._engine) as connection:
            shipment = await lock_shipment(connection, tenant.id, shipment_id)
            if view is not None:
                await heed_tms_stop(connection, self._keyring, now, shipment, view)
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
            await connection.execute(
                update(Conversation)
                .where(Conversation.id == known.id)
                .values(expires_at=chat_expiry(known.source, now))
            )
            if suppressed or known.recipient_changed_at is not None:
                return OpenedChat(known.id, [])
            finished = final_write(await proven_writes(connection, case.id))
            if finished is not None:
                told = await self._told_otherwise(connection, known, finished)
                return OpenedChat(known.id, told, outcome=None if told else finished.id)
            return OpenedChat(known.id, await self._what_stands(connection, known))

    async def _told_otherwise(
        self, connection: AsyncConnection, chat: Row[Any], write: Row[Any]
    ) -> list[str]:
        """The result, if it has no message of its own, because it was proven later."""
        own = exists().where(
            Message.outbox_id == write.id,
            Message.kind == "outcome",
            Message.delivery_state != "cancelled",
        )
        payload = payload_of(self._keyring, write)
        if payload is None or await connection.scalar(select(own)):
            return []
        return [outcome_text(Action(write.action), payload, Ending.SUCCEEDED, chat.language)[1]]

    async def _what_stands(self, connection: AsyncConnection, chat: Row[Any]) -> list[str]:
        """The first message again, and the offer that a yes would confirm, if there is one."""
        # After a no that we never answered, the next yes will not confirm that offer.
        refused = chat.unresolved_reason == CUSTOMER_CHANGED
        offered = select(Proposal.shown_message_id).where(
            Proposal.conversation_id == chat.id, Proposal.status == "PENDING"
        )
        shown = [Message.kind == "opener", Message.turn == 0]
        if not refused:
            shown.append(Message.id.in_(offered))
        rows = await connection.execute(
            select(Message)
            .where(
                Message.conversation_id == chat.id,
                Message.delivery_state == "delivered",
                or_(*shown),
            )
            .order_by(Message.seq)
        )
        return [read_message(self._keyring, row) for row in rows]

    # --- A delivery just failed

    async def send(self, job: Row[Any], leader: LeaseToken) -> None:
        """The job behind each new case of a tenant that opted in. Everything is read again.

        Our own checks come first, so an opener that must not go out costs no call to the TMS.
        They are repeated after the read, because the world went on during it.
        """
        async with short_transaction(self._engine) as connection:
            await assert_fence(connection, leader)
            shipment = await lock_shipment(connection, job.tenant_id, job.shipment_id)
            ready = await self._ready(connection, job, shipment)
            looking = ready is not None and await _waits_for_first_chat(connection, ready[0])
        if ready is None:
            return
        view = await self._read(job, leader, ready[0], shipment.awb, looking=looking)
        if view is None:
            return
        async with short_transaction(self._engine) as connection:
            await assert_fence(connection, leader)
            now = self._clock.now()
            shipment = await lock_shipment(connection, job.tenant_id, job.shipment_id)
            if await heed_tms_stop(connection, self._keyring, now, shipment, view):
                return  # a STOP ends every job of the parcel, this one too
            ready = await self._ready(connection, job, shipment)
            if ready is None:
                return
            await self._first_message(connection, *ready, now, suppressed=False)
            await finish_job(connection, job, "sent", now)

    async def _ready(
        self, connection: AsyncConnection, job: Row[Any], shipment: Row[Any]
    ) -> tuple[TenantContext, Row[Any]] | None:
        """The tenant and the case, or None when the job has been ended or postponed."""
        now = self._clock.now()
        tenant = await load_tenant(connection, self._keyring, job.tenant_id)
        case = (
            await connection.execute(
                select(Case).where(
                    Case.id == UUID(job.payload["case_id"]), Case.tenant_id == tenant.id
                )
            )
        ).one()
        reason = await _why_not(connection, tenant, shipment, case, now)
        if reason is not None:
            await finish_job(connection, job, reason, now)
            return None
        if tenant.mode == "paused":
            await postpone_job(connection, job, now + PAUSE_RECHECK)
            return None
        if self._quiet is not None and tenant.source is Source.PILOT:
            ends = self._quiet.ends_after(now)
            if ends is not None:
                await postpone_job(connection, job, ends)
                return None
        return tenant, case

    async def _read(
        self,
        job: Row[Any],
        leader: LeaseToken,
        tenant: TenantContext,
        awb: str,
        *,
        looking: bool,
    ) -> ShipmentView | None:
        """None: not readable now, so the job waits. No transaction is open during the call."""
        try:
            return await self._client.shipment(
                tenant.credential,
                awb,
                # Below everybody who waits for an answer: a rush of new failed deliveries may
                # not use up the calls of people who are writing to us or opening a chat.
                # A visitor whose page still waits for its first chat is one of those people.
                lane=Lane.START if looking else Lane.RECONCILE,
                deadline=self._clock.monotonic() + _READ_SECONDS,
                attempts=1,
            )
        except TmsReadFailed as error:
            if error.failure not in _NO_CALL_LEFT:
                raise  # the job runner tries less and less often, and reports it
            wait = max(_BUSY_RETRY, timedelta(seconds=error.retry_after or 0))
        async with short_transaction(self._engine) as connection:
            await assert_fence(connection, leader)
            await postpone_job(connection, job, self._clock.now() + wait)
        return None

    # --- Both

    async def _first_message(
        self,
        connection: AsyncConnection,
        tenant: TenantContext,
        case: Row[Any],
        now: datetime,
        suppressed: bool,
    ) -> OpenedChat:
        policy = await load_brand_policy(connection, tenant.id, case.brand)
        about = (case.brand, case.reason_code, case.language, case.city)
        allowed = frozenset(Language(each) for each in policy.languages)
        language, template, text = opener(*about, languages=allowed, tone=policy.tone)
        only_english = frozenset({Language.ENGLISH})
        english = opener(*about, languages=only_english, tone=policy.tone)[2]
        state, kind = State.OPENED, "opener"
        if suppressed:
            state = State.OPTED_OUT
        elif case.status != "open":
            state, kind, template = State.CLOSED, "reply", "already_handled"
            text, english = say(template, language), say(template, Language.ENGLISH)
        conversation = await insert_chat(
            connection,
            case,
            now,
            source=tenant.source,
            state=state,
            language=language,
            last_question=template,
            opened_at=None if suppressed else now,
        )
        late = now - case.attempted_at - FIRST_CONTACT_TARGET
        await note(
            connection,
            "chat_opened",
            conversation,
            now,
            code=template,
            to_state=state,
            late_seconds=max(0, int(late.total_seconds())),
        )
        if suppressed:
            return OpenedChat(conversation.id, [])
        said = Said(text, text, english)
        await speak(connection, self._keyring, conversation, kind, template, said, now)
        if state is State.OPENED:
            after = tenant.remind_after or self._remind_after
            await opener_delivered(connection, conversation, now, remind_after=after)
        return OpenedChat(conversation.id, [text])


async def _waits_for_first_chat(connection: AsyncConnection, tenant: TenantContext) -> bool:
    """A visitor who tries the page and has no chat yet. Everybody else can wait in the queue."""
    if tenant.source is not Source.DEMO:
        return False
    chats = exists().where(Conversation.tenant_id == tenant.id)
    return not await connection.scalar(select(chats))


async def _why_not(
    connection: AsyncConnection,
    tenant: TenantContext,
    shipment: Row[Any],
    case: Row[Any],
    now: datetime,
) -> str | None:
    """A reason to never send this opener. A pause or a quiet hour only delays it."""
    if await is_suppressed(connection, shipment):
        return "suppressed"
    if case.status != "open" or shipment.active_case_id != case.id:
        return "case_not_active"
    if tenant.source is Source.EVAL or tenant.expired(now) or not tenant.openers_enabled:
        return "not_allowed"
    started = await connection.scalar(select(exists().where(Conversation.case_id == case.id)))
    return "already_open" if started else None
