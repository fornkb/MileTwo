"""Read every open NDR, page by page, for our own tenant only.

Observed on the sandbox (E12): a new NDR appears on the last page, and bookings remove rows
so that later rows move to earlier pages. Hence two readers that share one stored progress:

- The rotation walks all pages again and again, one page at a time, paced so that every
  page is seen within 20 minutes. A finished walk is a full sweep, so there is no separate
  hourly import. If none finished within the hour, or somebody asked for Sync now, the walk
  stops pacing itself and runs as fast as the call budget allows.
- The tail check reads the last page every five minutes, and earlier pages until it meets
  rows we already have. It finds an NDR whose webhook was lost.

Progress is stored with each page, in the same transaction. A restart continues there.
These are targets. A sleeping host or an empty call budget delays them, and the row in
tms_scans records by how much.
"""

import logging
import math
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any
from uuid import UUID

from sqlalchemy import Row, func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from app.clock import Clock
from app.core.events import record_event
from app.core.tenants import Source, TenantContext
from app.crypto import Keyring
from app.db.engine import short_transaction
from app.db.lease import LeaseToken, assert_fence
from app.db.models import TmsScan
from app.ingest.cases import Imported, import_rows
from app.logs import log_event
from app.tms.client import TmsClient
from app.tms.types import Lane, NdrPage

logger = logging.getLogger(__name__)

PER_PAGE = 50
ROTATION_TARGET = timedelta(minutes=20)
TAIL_EVERY = timedelta(minutes=5)
SYNC_COOLDOWN = timedelta(minutes=5)
_MIN_PACE = timedelta(seconds=10)
_RETRY = timedelta(minutes=2)
_MAX_TAIL_PAGES = 6


class ScanRefused(Exception):
    """Only our own tenant may be read in bulk, never a judge's or a visitor's."""


@dataclass(frozen=True, slots=True)
class Progress:
    state: str  # queued, joined or cooldown
    pages_read: int
    total: int | None
    completed_at: datetime | None


class Scanner:
    def __init__(
        self,
        engine: AsyncEngine,
        client: TmsClient,
        keyring: Keyring,
        clock: Clock,
        *,
        full_sweep_every: timedelta = timedelta(hours=1),
    ) -> None:
        self._engine = engine
        self._client = client
        self._keyring = keyring
        self._clock = clock
        self._full_sweep_every = full_sweep_every

    async def ensure(self, tenant: TenantContext) -> None:
        """Create the progress row. A restart keeps the existing one."""
        if tenant.source is not Source.PILOT:
            raise ScanRefused
        now = self._clock.now()
        async with short_transaction(self._engine) as connection:
            await connection.execute(
                insert(TmsScan)
                .values(
                    tenant_id=tenant.id,
                    source=tenant.source,
                    next_page=1,
                    pages_read=0,
                    urgent=True,
                    page_due_at=now,
                    tail_due_at=now,
                    completed_passes=0,
                    new_cases=0,
                    worst_lag_seconds=0,
                    missed_targets=0,
                    worst_pass_seconds=0,
                    updated_at=now,
                )
                .on_conflict_do_nothing()
            )

    async def sync_now(self, tenant_id: UUID) -> Progress:
        """Speed up the running walk and check the tail. Never starts a second reader."""
        now = self._clock.now()
        async with short_transaction(self._engine) as connection:
            scan = await _locked(connection, tenant_id)
            state = "joined" if scan.pages_read else "queued"
            if scan.manual_requested_at and now - scan.manual_requested_at < SYNC_COOLDOWN:
                state = "cooldown"
            else:
                await connection.execute(
                    update(TmsScan)
                    .where(TmsScan.tenant_id == tenant_id)
                    .values(urgent=True, page_due_at=now, tail_due_at=now, manual_requested_at=now)
                )
            return Progress(state, scan.pages_read, scan.last_total, scan.completed_at)

    async def check_tail_soon(self, tenant_id: UUID) -> None:
        """A webhook told us something is new, but not what."""
        async with short_transaction(self._engine) as connection:
            await connection.execute(
                update(TmsScan)
                .where(TmsScan.tenant_id == tenant_id)
                .values(tail_due_at=func.least(TmsScan.tail_due_at, self._clock.now()))
            )

    async def step(self, tenant: TenantContext, leader: LeaseToken) -> float:
        """One bounded piece of work. Returns the seconds until the next one is due."""
        now = self._clock.now()
        async with short_transaction(self._engine) as connection:
            scan = (
                await connection.execute(select(TmsScan).where(TmsScan.tenant_id == tenant.id))
            ).one()
        overdue = scan.completed_at is None or now - scan.completed_at >= self._full_sweep_every
        # Before the first full walk everything is new, so the tail tells us nothing.
        if scan.completed_passes and scan.tail_due_at <= now:
            # Plan the next try first. A tail that cannot be read must not stop the walk.
            async with short_transaction(self._engine) as connection:
                await assert_fence(connection, leader)
                await connection.execute(
                    update(TmsScan)
                    .where(TmsScan.tenant_id == tenant.id)
                    .values(tail_due_at=now + _RETRY)
                )
            await self._check_tail(tenant, leader, scan)
            return 0
        if scan.page_due_at <= now:
            return await self._read_page(tenant, leader, scan, urgent=scan.urgent or overdue)
        due = min(scan.page_due_at, scan.tail_due_at)
        return max(0.0, (due - now).total_seconds())

    # --- Rotation

    async def _read_page(
        self, tenant: TenantContext, leader: LeaseToken, scan: Row[Any], *, urgent: bool
    ) -> float:
        page = await self._client.open_ndrs(tenant.credential, scan.next_page, lane=Lane.POLL)
        async with short_transaction(self._engine) as connection:
            await assert_fence(connection, leader)
            now = self._clock.now()
            current = await _locked(connection, tenant.id)
            imported = await import_rows(
                connection, self._keyring, tenant, page.data, now=now, discovered_by="scan"
            )
            await _note_unreadable(connection, tenant, page, now)
            if current.next_page != scan.next_page or current.pages_read != scan.pages_read:
                return 0  # the cursor moved while we were reading. The rows are still useful
            values = _advance(current, page, now, urgent=urgent)
            await connection.execute(
                update(TmsScan)
                .where(TmsScan.tenant_id == tenant.id)
                .values(**values, **_statistics(current, imported), updated_at=now)
            )
        if "completed_at" in values:
            log_event(logger, logging.INFO, "scan_completed", count=page.total)
        return max(0.0, (values["page_due_at"] - now).total_seconds())

    # --- Tail

    async def _check_tail(self, tenant: TenantContext, leader: LeaseToken, scan: Row[Any]) -> None:
        number = scan.tail_page or _pages(scan.last_total or 0)
        page, imported = await self._import_tail(tenant, leader, number)
        if not page.data and page.total:
            # Bookings removed rows and the list got shorter.
            number = _pages(page.total)
            page, imported = await self._import_tail(tenant, leader, number)
        first, last, reads = number, number, 1
        met_known = imported.known > 0
        while page.next_page is not None and page.next_page > last and reads < _MAX_TAIL_PAGES:
            last, reads = page.next_page, reads + 1
            page, _ = await self._import_tail(tenant, leader, last)
        while not met_known and first > 1 and reads < _MAX_TAIL_PAGES:
            first, reads = first - 1, reads + 1
            _, imported = await self._import_tail(tenant, leader, first)
            met_known = imported.known > 0
        async with short_transaction(self._engine) as connection:
            await assert_fence(connection, leader)
            now = self._clock.now()
            await connection.execute(
                update(TmsScan)
                .where(TmsScan.tenant_id == tenant.id)
                .values(tail_page=last, tail_due_at=now + TAIL_EVERY, updated_at=now)
            )

    async def _import_tail(
        self, tenant: TenantContext, leader: LeaseToken, number: int
    ) -> tuple[NdrPage, Imported]:
        page = await self._client.open_ndrs(tenant.credential, number, lane=Lane.POLL)
        async with short_transaction(self._engine) as connection:
            await assert_fence(connection, leader)
            now = self._clock.now()
            current = await _locked(connection, tenant.id)
            imported = await import_rows(
                connection, self._keyring, tenant, page.data, now=now, discovered_by="tail"
            )
            await connection.execute(
                update(TmsScan)
                .where(TmsScan.tenant_id == tenant.id)
                .values(**_statistics(current, imported))
            )
        return page, imported


async def _note_unreadable(
    connection: AsyncConnection, tenant: TenantContext, page: NdrPage, now: datetime
) -> None:
    """Only the walk stores this. The tail check reads the last pages far more often."""
    if page.unreadable:
        log_event(logger, logging.WARNING, "ndr_rows_unreadable", count=page.unreadable)
        await record_event(
            connection,
            "ndr_rows_unreadable",
            tenant_id=tenant.id,
            actor="tms",
            at=now,
            count=page.unreadable,
        )


async def _locked(connection: AsyncConnection, tenant_id: UUID) -> Row[Any]:
    return (
        await connection.execute(
            select(TmsScan).where(TmsScan.tenant_id == tenant_id).with_for_update()
        )
    ).one()


def _pages(total: int) -> int:
    return max(1, math.ceil(total / PER_PAGE))


def _advance(scan: Row[Any], page: NdrPage, now: datetime, *, urgent: bool) -> dict[str, Any]:
    """Where the walk goes after this page."""
    started = scan.started_at if scan.pages_read else now
    read = scan.pages_read + 1
    pages = _pages(page.total)
    removed = max(0, (scan.last_total or 0) - page.total) if scan.pages_read else 0
    target = page.next_page
    # Rows moved up by this many places, some of them to pages we already read. Go back for
    # them. With steady bookings that could go on for ever, so past two walks' worth of
    # reads we only go forward, and the next walk finds what is left.
    back = scan.next_page > 1 and removed and read < 2 * pages
    if back:
        target = max(1, scan.next_page - math.ceil(removed / PER_PAGE))
    # A page number that does not grow, or far too many pages, means a broken list.
    looping = target is not None and (
        (not back and target <= scan.next_page) or read > 3 * pages + 10
    )
    if looping:
        log_event(logger, logging.WARNING, "scan_cycle", count=read)
        return {
            "next_page": 1,
            "pages_read": 0,
            "last_total": page.total,
            "page_due_at": now + _RETRY,
        }
    pace = max(_MIN_PACE, ROTATION_TARGET * 0.8 / pages)
    if target is not None:
        return {
            "next_page": target,
            "pages_read": read,
            "last_total": page.total,
            "started_at": started,
            "urgent": urgent,
            "page_due_at": now if urgent else now + pace,
        }
    seconds = int((now - started).total_seconds())
    return {
        "next_page": 1,
        "pages_read": 0,
        "last_total": page.total,
        "urgent": False,
        "page_due_at": now + pace,
        "completed_at": now,
        "completed_passes": scan.completed_passes + 1,
        "worst_pass_seconds": max(scan.worst_pass_seconds, seconds),
        **({} if scan.completed_passes else {"tail_due_at": now + TAIL_EVERY}),
    }


def _statistics(scan: Row[Any], imported: Imported) -> dict[str, Any]:
    """Lag only counts after the first full walk. The backlog before it is not a miss."""
    if not scan.completed_passes:
        return {"new_cases": scan.new_cases + imported.new}
    return {
        "new_cases": scan.new_cases + imported.new,
        "worst_lag_seconds": max(scan.worst_lag_seconds, imported.worst_lag_seconds),
        "missed_targets": scan.missed_targets + imported.late,
    }
