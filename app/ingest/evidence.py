"""Is a second NDR for a handled parcel real? Ask the TMS timeline.

Reopening needs all of this:
- the TMS shows the parcel as waiting again,
- the last delivery event is a failure, newer than the case we have and than our booking,
- we have no unsettled write, and no confirmed return.

Only then does the old booking stop blocking a new one.
"""

from datetime import timedelta
from typing import Any
from uuid import UUID

from sqlalchemy import Row, select, update
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from app.clock import Clock
from app.core.events import record_event
from app.core.locks import lock_shipment
from app.core.proposals import Ended
from app.core.tenants import Tenants
from app.crypto import Keyring
from app.db.engine import short_transaction
from app.db.lease import LeaseToken, assert_fence
from app.db.models import (
    BLOCKING_STATES,
    CLOSED_CONVERSATION_STATES,
    Case,
    Conversation,
    Job,
    Message,
    Outbox,
    Proposal,
    Shipment,
)
from app.ingest.cases import activate_case, case_context
from app.jobs.store import finish_job, postpone_job
from app.safety.suppression import heed_tms_stop, identify
from app.tms.client import TmsClient
from app.tms.types import Action, Customer, Failure, Lane, ShipmentView, TmsReadFailed

_DELIVERY_EVENTS = frozenset({"DELIVERY_FAILED", "REATTEMPT_SCHEDULED", "RTO_CONFIRMED"})
_RETRY = timedelta(minutes=10)
_MAX_TRIES = 6


class EvidenceCheck:
    def __init__(
        self,
        engine: AsyncEngine,
        client: TmsClient,
        tenants: Tenants,
        keyring: Keyring,
        clock: Clock,
    ) -> None:
        self._engine = engine
        self._client = client
        self._tenants = tenants
        self._keyring = keyring
        self._clock = clock

    async def verify(self, job: Row[Any], leader: LeaseToken) -> None:
        tenant = await self._tenants.load(job.tenant_id)
        case_id = UUID(job.payload["case_id"])
        async with short_transaction(self._engine) as connection:
            awb = await connection.scalar(
                select(Shipment.awb)
                .join(Case, Case.shipment_id == Shipment.id)
                .where(Case.id == case_id)
            )
        assert awb is not None  # noqa: S101 - the job was stored together with its case
        if tenant.expired(self._clock.now()):  # its key may be gone, so no answer would come
            await self._give_up(job, case_id, leader)
            return
        view = None
        try:
            view = await self._client.shipment(tenant.credential, awb, lane=Lane.START)
        except TmsReadFailed as exc:
            if exc.failure is not Failure.REJECTED:
                raise  # trouble on the way proves nothing, so it does not use up a try

        async with short_transaction(self._engine) as connection:
            await assert_fence(connection, leader)
            now = self._clock.now()
            case = (await connection.execute(select(Case).where(Case.id == case_id))).one()
            shipment = await lock_shipment(connection, tenant.id, case.shipment_id)
            if view is not None:
                await heed_tms_stop(connection, self._keyring, now, shipment, view)
            current = (
                await connection.execute(select(Case).where(Case.id == shipment.active_case_id))
            ).one()
            if current.attempted_at >= case.attempted_at:
                await connection.execute(
                    update(Case)
                    .where(Case.id == case_id, Case.status == "awaiting_evidence")
                    .values(status="superseded", updated_at=now)
                )
                await finish_job(connection, job, "outdated", now)
                return
            refusal = await _why_not(connection, shipment, current, view)
            if refusal is not None:
                tries = job.payload.get("tries", 0) + 1
                if tries >= _MAX_TRIES or refusal == "returned":
                    await connection.execute(
                        update(Case)
                        .where(Case.id == case_id)
                        .values(status="review", updated_at=now)
                    )
                    await finish_job(connection, job, refusal, now)
                else:
                    await postpone_job(
                        connection, job, now + _RETRY, payload={**job.payload, "tries": tries}
                    )
                await _note(connection, "reopen_refused", case, now, reason=refusal)
                return
            await _close_previous(connection, shipment, now)
            private = self._keyring.open_json(case.pii, case_context(case_id))
            identity = identify(
                self._keyring,
                tenant.id,
                Customer(phone=private["phone"], customer_id=private["customer_id"]),
                phone_is_proof=tenant.spreads_stop_by_phone,
            )
            await activate_case(connection, tenant, shipment, case_id, identity, now)
            await finish_job(connection, job, "reopened", now)
            await _note(connection, "case_reopened", case, now)

    async def _give_up(self, job: Row[Any], case_id: UUID, leader: LeaseToken) -> None:
        now = self._clock.now()
        async with short_transaction(self._engine) as connection:
            await assert_fence(connection, leader)
            await connection.execute(
                update(Case)
                .where(Case.id == case_id, Case.status == "awaiting_evidence")
                .values(status="review", updated_at=now)
            )
            await finish_job(connection, job, "tenant_expired", now)


async def _why_not(
    connection: AsyncConnection, shipment: Row[Any], current: Row[Any], view: ShipmentView | None
) -> str | None:
    writes = (
        await connection.execute(
            select(Outbox.action, Outbox.state, Outbox.last_dispatched_at).where(
                Outbox.shipment_id == shipment.id,
                Outbox.action != Action.OPT_OUT,
                Outbox.state.in_(BLOCKING_STATES),
                Outbox.guard_released_at.is_(None),
            )
        )
    ).all()
    if any(write.action == Action.RTO and write.state == "SUCCEEDED" for write in writes):
        return "returned"
    if any(write.state != "SUCCEEDED" for write in writes):
        return "unsettled_write"
    if view is None:
        return "read_refused"
    # The customer may have booked while the TMS was answering us. That answer still shows
    # the older failure, which the new booking has already dealt with.
    since = max(
        [current.attempted_at]
        + [
            write.last_dispatched_at
            for write in writes
            if write.action == Action.REATTEMPT and write.last_dispatched_at is not None
        ]
    )
    history = sorted(
        (event for event in view.timeline if event.event in _DELIVERY_EVENTS),
        key=lambda event: event.at,
    )
    proven = (
        view.status == "NDR"
        and bool(history)
        and history[-1].event == "DELIVERY_FAILED"
        and history[-1].at > since
    )
    return None if proven else "no_newer_failure"


async def _close_previous(connection: AsyncConnection, shipment: Row[Any], now: Any) -> None:
    """The earlier booking failed on the road. Its chat and its duplicate guard end here."""
    await connection.execute(
        update(Outbox)
        .where(
            Outbox.shipment_id == shipment.id,
            Outbox.state == "SUCCEEDED",
            Outbox.guard_released_at.is_(None),
        )
        .values(guard_released_at=now, updated_at=now)
    )
    chats = (
        await connection.execute(
            update(Conversation)
            .where(
                Conversation.shipment_id == shipment.id,
                Conversation.state.not_in(CLOSED_CONVERSATION_STATES),
            )
            .values(
                state="CLOSED",
                unresolved_reason="newer_failure",
                version=Conversation.version + 1,
                updated_at=now,
            )
            .returning(Conversation.id)
        )
    ).scalars()
    closed = list(chats)
    await connection.execute(
        update(Proposal)
        .where(Proposal.conversation_id.in_(closed), Proposal.status == "PENDING")
        .values(status="REVOKED", decided_at=now, ended_by=Ended.NEWER_FAILURE)
    )
    await connection.execute(
        update(Message)
        .where(Message.conversation_id.in_(closed), Message.delivery_state == "queued")
        .values(delivery_state="cancelled")
    )
    await connection.execute(
        update(Job)
        .where(Job.conversation_id.in_(closed), Job.done_at.is_(None))
        .values(done_at=now, result="case_closed")
    )


async def _note(
    connection: AsyncConnection, event: str, case: Row[Any], now: Any, reason: str | None = None
) -> None:
    await record_event(
        connection,
        event,
        tenant_id=case.tenant_id,
        shipment_id=case.shipment_id,
        case_id=case.id,
        actor="worker",
        at=now,
        reason=reason,
        attempt_no=case.attempt_no,
    )
