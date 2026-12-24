"""A webhook only tells us where to look. The TMS record itself is what we store."""

import re
from datetime import datetime, timedelta
from typing import Any
from uuid import UUID

from sqlalchemy import Row, func, select, update
from sqlalchemy.ext.asyncio import AsyncEngine

from app.clock import Clock
from app.core.tenants import Tenants
from app.crypto import Keyring
from app.db.engine import short_transaction
from app.db.lease import LeaseToken, assert_fence
from app.db.models import Job
from app.ingest.cases import Imported, import_rows
from app.jobs.store import add_job, finish_job
from app.tms.client import TmsClient
from app.tms.types import Lane

REREAD = "reread"
MAX_WAITING_HINTS = 200
RETRY_SOON = timedelta(seconds=30)
_AWB = re.compile(r"[A-Za-z0-9_\-]{1,64}")


def find_awb(body: Any, depth: int = 3) -> str | None:
    """The payload shape was never observed (E13), so accept an awb at any near level."""
    if not isinstance(body, dict) or depth == 0:
        return None
    awb = body.get("awb")
    if isinstance(awb, str) and _AWB.fullmatch(awb):
        return awb
    return next((found for value in body.values() if (found := find_awb(value, depth - 1))), None)


class Hints:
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

    async def accept(self, tenant_id: UUID, awb: str) -> bool:
        """Queue one re-read per parcel, however often the hint arrives before it starts.

        False when too many are waiting. The caller then asks for a tail check instead.
        """
        now = self._clock.now()
        async with short_transaction(self._engine) as connection:
            waiting = await connection.scalar(
                select(func.count())
                .select_from(Job)
                .where(Job.kind == REREAD, Job.tenant_id == tenant_id, Job.done_at.is_(None))
            )
            if (waiting or 0) >= MAX_WAITING_HINTS:
                return False
            key = f"{tenant_id}:{awb}"
            added = await add_job(
                connection,
                REREAD,
                tenant_id=tenant_id,
                dedupe_key=key,
                payload={"awb": awb},
                due_at=now,
                now=now,
            )
            if not added:
                # That job may be waiting for a retry, perhaps for an hour. This hint is
                # news, so the job starts soon and has all its tries again.
                await connection.execute(
                    update(Job)
                    .where(Job.kind == REREAD, Job.dedupe_key == key)
                    .values(due_at=func.least(Job.due_at, now + RETRY_SOON), attempts=0)
                )
            return True

    async def reread(self, job: Row[Any], leader: LeaseToken) -> None:
        async def finish(connection: Any, now: datetime) -> None:
            await assert_fence(connection, leader)
            await finish_job(connection, job, "read", now)

        await self.read_parcel(
            job.tenant_id, job.payload["awb"], lane=Lane.START, by="webhook", then=finish
        )

    async def read_parcel(
        self,
        tenant_id: UUID,
        awb: str,
        *,
        lane: Lane,
        by: str,
        then: Any = None,
        deadline: float | None = None,
    ) -> Imported:
        """Import the open NDRs of one parcel. Works for every tenant, unlike a scan."""
        tenant = await self._tenants.load(tenant_id)
        rows = await self._client.ndrs_for_awb(tenant.credential, awb, lane=lane, deadline=deadline)
        still_open = [row for row in rows if row.status != "closed" and row.awb == awb]
        async with short_transaction(self._engine) as connection:
            now = self._clock.now()
            if then is not None:
                await then(connection, now)
            return await import_rows(
                connection, self._keyring, tenant, still_open, now=now, discovered_by=by
            )
