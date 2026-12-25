"""Pick up writes that nobody finished, and spot-check some that we believe are done.

Runs on the leader about once a minute. Opt-outs go first. Tenants are worked on side by
side, so one key that is out of budget does not hold up the others.

After a minute a write moves up into the lane of new chats, or a rush of openers could keep
it waiting until we gave up. The limiter ages a waiting call too, but it forgets the wait
when a pass ends. A retry never enters the lane of live customers: during an outage a few of
them would use up the calls kept for people who are waiting for an answer.
"""

import asyncio
import logging
from collections import defaultdict
from collections.abc import Sequence
from datetime import datetime, timedelta
from typing import Any
from uuid import UUID

from sqlalchemy import case, or_, select, update
from sqlalchemy.ext.asyncio import AsyncEngine

from app.clock import Clock
from app.core.events import record_event
from app.core.locks import lock_shipment
from app.core.rules import parse_payload
from app.core.tenants import Tenants
from app.crypto import Keyring
from app.db.engine import short_transaction
from app.db.lease import LeaseLost, LeaseToken, assert_fence
from app.db.models import UNSETTLED_STATES, Outbox, Shipment
from app.logs import log_event
from app.outbox.dispatch import Dispatcher
from app.outbox.effects import fields_match
from app.safety.suppression import heed_tms_stop
from app.tms.client import TmsClient
from app.tms.limiter import AGING_SECONDS, UnknownCredential
from app.tms.types import Action, Lane, TmsReadFailed

logger = logging.getLogger(__name__)

PASS_SECONDS = 20.0
_TENANTS_AT_ONCE = 3  # the database pool has five connections
_DRIFT_AFTER = timedelta(minutes=10)
_DRIFT_SECONDS = 10.0  # customers' writes wait behind this check
_DRIFT_RETRY = timedelta(hours=1)


class Reconciler:
    def __init__(
        self,
        engine: AsyncEngine,
        client: TmsClient,
        tenants: Tenants,
        keyring: Keyring,
        clock: Clock,
        dispatcher: Dispatcher,
    ) -> None:
        self._engine = engine
        self._client = client
        self._tenants = tenants
        self._keyring = keyring
        self._clock = clock
        self._dispatcher = dispatcher
        # Finished writes whose parcel could not be read, with the time of the last try.
        self._unread: dict[UUID, datetime] = {}

    async def run_due(self, leader: LeaseToken, *, limit: int = 20) -> int:
        """Returns how many writes were due. A full batch means there may be more."""
        due = await self._due(limit)
        by_tenant: dict[UUID, list[Any]] = defaultdict(list)
        for row in due:
            by_tenant[row.tenant_id].append(row)
        gate = asyncio.Semaphore(_TENANTS_AT_ONCE)

        async def work(rows: list[Any]) -> None:
            async with gate:
                for row in rows:
                    await self._run_one(row, leader)

        results = await asyncio.gather(*map(work, by_tenant.values()), return_exceptions=True)
        for result in results:
            if isinstance(result, BaseException):
                raise result
        return len(due)

    async def _run_one(self, row: Any, leader: LeaseToken) -> None:
        lane = _lane(row.created_at, self._clock.now())
        try:
            await self._dispatcher.run(row.id, lane=lane, seconds=PASS_SECONDS, leader=leader)
        except LeaseLost:
            raise
        except Exception as exc:
            # The row keeps its lease until it expires, then the next pass takes it.
            log_event(logger, logging.WARNING, "write_pass_failed", error_type=type(exc).__name__)

    async def _due(self, limit: int) -> Sequence[Any]:
        now = self._clock.now()
        async with short_transaction(self._engine) as connection:
            rows = await connection.execute(
                select(Outbox.id, Outbox.tenant_id, Outbox.created_at)
                .where(
                    Outbox.state.in_(UNSETTLED_STATES),
                    Outbox.next_attempt_at <= now,
                    or_(Outbox.lease_expires_at.is_(None), Outbox.lease_expires_at <= now),
                )
                .order_by(
                    case((Outbox.action == Action.OPT_OUT, 0), else_=1), Outbox.next_attempt_at
                )
                .limit(limit)
            )
            return rows.all()

    async def sample_drift(self, leader: LeaseToken) -> str | None:
        """Read one finished parcel again. A difference is reported, never repaired.

        "unreadable" means not now. All others have their turn before that one is tried again.
        """
        row = await self._next_sample()
        if row is None:
            return None
        tenant = await self._tenants.load(row.tenant_id)
        action = Action(row.action)
        payload = parse_payload(action, self._keyring.open(row.payload, f"outbox.payload:{row.id}"))
        try:
            view = await self._client.shipment(
                tenant.credential,
                row.awb,
                lane=Lane.POLL,
                deadline=self._clock.monotonic() + _DRIFT_SECONDS,
                attempts=1,
            )
        except (TmsReadFailed, UnknownCredential):
            self._unread[row.id] = self._clock.now()
            return "unreadable"
        self._unread.pop(row.id, None)
        verdict = "same" if fields_match(action, payload, view) else "changed"
        async with short_transaction(self._engine) as connection:
            await assert_fence(connection, leader)
            shipment = await lock_shipment(connection, row.tenant_id, row.shipment_id)
            await heed_tms_stop(connection, self._keyring, self._clock.now(), shipment, view)
            await connection.execute(
                update(Outbox).where(Outbox.id == row.id).values(drift_checked_at=self._clock.now())
            )
            if verdict == "changed":
                await record_event(
                    connection,
                    "drift_found",
                    tenant_id=row.tenant_id,
                    shipment_id=row.shipment_id,
                    case_id=row.case_id,
                    conversation_id=row.conversation_id,
                    outbox_id=row.id,
                    actor="worker",
                    at=self._clock.now(),
                    action=row.action,
                )
        return verdict

    async def _next_sample(self) -> Any:
        now = self._clock.now()
        waiting = (
            select(Outbox, Shipment.awb)
            .join(Shipment, Shipment.id == Outbox.shipment_id)
            .where(
                Outbox.state == "SUCCEEDED",
                Outbox.drift_checked_at.is_(None),
                Outbox.guard_released_at.is_(None),
                Outbox.verified_at <= now - _DRIFT_AFTER,
            )
        )
        newest = waiting.order_by(Outbox.verified_at.desc()).limit(1)
        async with short_transaction(self._engine) as connection:
            row = (
                await connection.execute(newest.where(Outbox.id.not_in(list(self._unread))))
            ).one_or_none()
            if row is not None or not self._unread:
                return row
            oldest = min(self._unread, key=self._unread.__getitem__)
            if now - self._unread[oldest] < _DRIFT_RETRY:
                return None
            row = (await connection.execute(waiting.where(Outbox.id == oldest))).one_or_none()
        if row is None:  # the parcel failed again since, so nobody has to check that write
            del self._unread[oldest]
        return row


def _lane(created_at: datetime, now: datetime) -> Lane:
    waited = (now - created_at).total_seconds()
    return Lane.START if waited >= AGING_SECONDS else Lane.RECONCILE
