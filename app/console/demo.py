"""The synthetic parcels of a demo visitor. They are created on the real sandbox.

A route only stores a job, and the worker calls the TMS. So a visitor never waits for the
sandbox, and trouble there delays a parcel instead of losing it.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any
from uuid import UUID

from sqlalchemy import Row, func, select
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from app.clock import Clock
from app.core.tenants import Source, TenantContext, Tenants, load_tenant
from app.crypto import Keyring
from app.db.engine import short_transaction
from app.db.lease import LeaseToken, assert_fence
from app.db.models import Job, Tenant
from app.ingest.cases import import_rows
from app.jobs.store import add_job, finish_job, postpone_job
from app.tms.client import TmsClient
from app.tms.types import Failure, Lane, NdrRow, TmsReadFailed

DEMO_CASE = "demo_case"  # the kind of the job
MAX_CASES = 12  # for one visitor, the first ones included
CUSTOMER_NAME = "Demo customer"
# Reason and preferred language. In most cities "hi" means Hindi in Latin letters, and the
# sandbox chooses the city.
FIRST_CASES = (
    ("CUSTOMER_NOT_REACHABLE", "en"),
    ("ADDRESS_ISSUE", "hi"),
    ("COD_NOT_READY", "ta"),
    ("FUTURE_DELIVERY_REQUESTED", "hi"),
    ("CUSTOMER_REFUSED", "en"),
)
_CREATED = "created"
_CALL_SECONDS = 8.0
_BUSY_WAIT = timedelta(seconds=15)
# Trying again cannot help. A refused key would only use up calls.
_FINAL = {Failure.UNAUTHORIZED: "key_refused", Failure.REJECTED: "rejected"}
_NO_CALL_LEFT = frozenset({Failure.BUDGET, Failure.THROTTLED})


class DemoLimit(Exception):
    """This visitor has all the parcels that one demo may have."""


@dataclass(frozen=True, slots=True)
class DemoStatus:
    prepared: int
    pending: int
    retrying: int  # those of the pending ones that failed before
    failed: int  # given up

    @property
    def total(self) -> int:
        return self.prepared + self.pending + self.failed


async def queue_first_cases(connection: AsyncConnection, tenant_id: UUID, now: datetime) -> None:
    """One parcel for each reason of a failed delivery. The worker creates them."""
    await _queue(connection, tenant_id, FIRST_CASES, 0, now)


async def _queue(
    connection: AsyncConnection,
    tenant_id: UUID,
    cases: Sequence[tuple[str, str]],
    before: int,
    now: datetime,
) -> None:
    for number, (reason_code, language) in enumerate(cases, before + 1):
        await add_job(
            connection,
            DEMO_CASE,
            tenant_id=tenant_id,
            dedupe_key=f"{tenant_id}:{number}",
            payload={"reason_code": reason_code, "language": language},
            due_at=now,
            now=now,
        )


async def _status(connection: AsyncConnection, tenant_id: UUID) -> DemoStatus:
    waiting, created = Job.done_at.is_(None), Job.result == _CREATED
    failed_before = (Job.attempts > 0) & Job.lease_expires_at.is_(None)
    row = (
        await connection.execute(
            select(
                func.count().filter(created),
                func.count().filter(waiting),
                func.count().filter(waiting & failed_before),
                func.count().filter(~waiting & ~created),
            ).where(Job.tenant_id == tenant_id, Job.kind == DEMO_CASE)
        )
    ).one()
    return DemoStatus(*row)


class DemoCases:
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

    async def status(self, tenant_id: UUID) -> DemoStatus:
        async with short_transaction(self._engine) as connection:
            return await _status(connection, tenant_id)

    async def add(self, tenant_id: UUID, reason_code: str, language: str) -> DemoStatus:
        """Queue one more. Raises DemoLimit."""
        async with short_transaction(self._engine) as connection:
            # Two quick clicks take turns here, so they cannot both be the last allowed one.
            await connection.execute(
                select(Tenant.id)
                .where(Tenant.id == tenant_id, Tenant.source == Source.DEMO)
                .with_for_update(key_share=True)
            )
            known = (await _status(connection, tenant_id)).total
            if known >= MAX_CASES:
                raise DemoLimit
            await _queue(connection, tenant_id, [(reason_code, language)], known, self._clock.now())
            return await _status(connection, tenant_id)

    # --- The job

    async def create(self, job: Row[Any], leader: LeaseToken) -> None:
        """No transaction is open during the call. Other failures raise, so the job runs again."""
        allowed = await self._allowed(job, leader)
        if allowed is None:
            return
        tenant, first = allowed
        try:
            row = await self._client.create_sandbox_ndr(
                tenant.credential,
                reason_code=job.payload["reason_code"],
                language=job.payload["language"],
                customer_name=CUSTOMER_NAME,
                # Below the bookings of all visitors, who share this key and its call budget.
                # Only the first parcel goes ahead: its visitor looks at a page that waits for it.
                lane=Lane.START if first else Lane.RECONCILE,
                deadline=self._clock.monotonic() + _CALL_SECONDS,
            )
        except TmsReadFailed as error:
            if error.failure in _FINAL:
                await self._end(job, leader, _FINAL[error.failure])
            elif error.failure in _NO_CALL_LEFT:
                await self._wait(job, leader, error.retry_after)
            else:
                raise
            return
        await self._store(job, leader, tenant, row)

    async def _allowed(
        self, job: Row[Any], leader: LeaseToken
    ) -> tuple[TenantContext, bool] | None:
        """Only a demo that is still open may create parcels. Also: is this its first one?"""
        async with short_transaction(self._engine) as connection:
            await assert_fence(connection, leader)
            now = self._clock.now()
            tenant = await load_tenant(connection, self._keyring, job.tenant_id)
            if tenant.source is Source.DEMO and not tenant.expired(now):
                return tenant, (await _status(connection, tenant.id)).prepared == 0
            await finish_job(connection, job, "not_allowed", now)
            return None

    async def _store(
        self, job: Row[Any], leader: LeaseToken, tenant: TenantContext, row: NdrRow
    ) -> None:
        """The import queues the opener, like for any other new failed delivery."""
        async with short_transaction(self._engine) as connection:
            await assert_fence(connection, leader)
            now = self._clock.now()
            await finish_job(connection, job, _CREATED, now)
            await import_rows(
                connection, self._keyring, tenant, [row], now=now, discovered_by="demo"
            )

    async def _end(self, job: Row[Any], leader: LeaseToken, result: str) -> None:
        async with short_transaction(self._engine) as connection:
            await assert_fence(connection, leader)
            await finish_job(connection, job, result, self._clock.now())

    async def _wait(self, job: Row[Any], leader: LeaseToken, seconds: float | None) -> None:
        """All visitors share the calls of one key. Waiting for a free one is no failure."""
        wait = max(_BUSY_WAIT, timedelta(seconds=seconds or 0))
        async with short_transaction(self._engine) as connection:
            await assert_fence(connection, leader)
            await postpone_job(connection, job, self._clock.now() + wait)
