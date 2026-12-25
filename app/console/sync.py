"""Sync now: one shared, low-priority look at the TMS that people can watch.

A press only stores a run and a job. The worker does the reading, so a request never waits
for the TMS, and a restart continues where the last one stopped. Everybody who presses while
a run is open joins it.

- Staff: the sweep of all open NDRs already runs in the background. A run hurries it, and its
  job watches the stored progress of the sweep until a walk is complete.
- A demo visitor: the TMS key is shared by all visitors, so there is no sweep. The job reads
  the visitor's own parcels one by one, a few per pass.

A run always ends. When the TMS does not answer, it ends with `failed` above zero, and
pressing again starts a new one. Waiting for a free call is no failure: everybody shares the
key's calls of a minute and a refresh goes last, so the run just goes on a little later.
"""

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import Row, func, insert, select, update
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from app.clock import Clock
from app.console.scope import Scope, anywhere
from app.core.events import record_event
from app.core.tenants import Source
from app.db.engine import short_transaction
from app.db.lease import LeaseToken, assert_fence
from app.db.models import Shipment, SyncRun, Tenant, TmsScan
from app.ingest.hints import RETRY_SOON, Hints
from app.ingest.scan import PER_PAGE, SYNC_COOLDOWN, Scanner
from app.jobs.store import add_job, finish_job, postpone_job
from app.tms.types import Failure, Lane, TmsReadFailed

DEMO_SYNC = "demo_sync"  # the kind of the job, for staff runs too

# Openers wait in the same queue as this job, so one pass stays short.
_PARCELS_PER_PASS = 3
_PASS_SECONDS = 10.0
_READ_SECONDS = 8.0
_LOOK_AGAIN = timedelta(seconds=5)
_BUSY_WAIT = timedelta(seconds=10)
_PATIENCE = timedelta(minutes=1)  # then a visitor's run moves up one lane, so it cannot starve
_NO_CALL_LEFT = frozenset({Failure.BUDGET, Failure.THROTTLED})
_STALLED_AFTER = timedelta(minutes=3)
# After this a run ends as failed, whatever the reason. No run may stay open for ever.
_LONGEST_RUN = timedelta(minutes=30)


class _Busy(Exception):
    """No call was free now."""

    def __init__(self, seconds: float | None) -> None:
        super().__init__("busy")
        self.wait = max(_BUSY_WAIT, timedelta(seconds=seconds or 0))


class SyncCooldown(Exception):
    """The last run ended a moment ago."""

    def __init__(self, seconds: float) -> None:
        super().__init__("sync_cooldown")
        self.seconds = seconds


@dataclass(frozen=True, slots=True)
class SyncView:
    job_id: UUID | None
    state: str  # never, queued, running, done or failed
    done: int
    total: int | None
    failed: int
    requested_at: datetime | None
    last_success_at: datetime | None
    cooldown_seconds: float
    retryable: bool


class Syncs:
    def __init__(self, engine: AsyncEngine, scanner: Scanner, hints: Hints, clock: Clock) -> None:
        self._engine = engine
        self._scanner = scanner
        self._hints = hints
        self._clock = clock

    # --- For the desk

    async def press(self, scope: Scope) -> SyncView:
        """Start a run for the person's own tenant, or join the open one."""
        staff = scope.own_source is Source.PILOT
        async with short_transaction(self._engine) as connection:
            now = self._clock.now()
            # Two presses at the same moment wait for each other here.
            await connection.execute(
                select(Tenant.id)
                .where(Tenant.id == scope.tenant_id)
                .with_for_update(key_share=True)
            )
            run = await _open_run(connection, scope.tenant_id)
            if run is not None:
                return await _view(connection, run, now)
            wait = _cooldown(await _latest_run(connection, scope.tenant_id), now)
            if wait > 0:
                raise SyncCooldown(wait)
            run = await self._start(connection, scope, now, staff=staff)
            view = await _view(connection, run, now)
        if staff:
            await self._hurry(scope.tenant_id, now)
        return view

    async def latest(self, scope: Scope) -> SyncView:
        async with short_transaction(self._engine) as connection:
            run = await _latest_run(connection, scope.tenant_id)
            if run is None:
                success = await _last_success(connection, scope.tenant_id)
                return SyncView(None, "never", 0, None, 0, None, success, 0, retryable=False)
            return await _view(connection, run, self._clock.now())

    async def find(self, scope: Scope, run_id: UUID) -> SyncView | None:
        async with short_transaction(self._engine) as connection:
            run = (
                await connection.execute(
                    select(SyncRun).where(SyncRun.id == run_id, anywhere(scope, SyncRun.tenant_id))
                )
            ).one_or_none()
            return None if run is None else await _view(connection, run, self._clock.now())

    async def _start(
        self, connection: AsyncConnection, scope: Scope, now: datetime, *, staff: bool
    ) -> Row[Any]:
        if staff:
            scan = await _scan(connection, scope.tenant_id)
            total = scan.last_total if scan else None
            passes = scan.completed_passes if scan else 0
        else:
            total, passes = await _count_parcels(connection, scope.tenant_id, now), 0
        run = (
            await connection.execute(
                insert(SyncRun)
                .values(
                    id=uuid4(),
                    tenant_id=scope.tenant_id,
                    requested_by=scope.actor,
                    requested_at=now,
                    total=total,
                    done=0,
                    failed=0,
                )
                .returning(SyncRun)
            )
        ).one()
        await add_job(
            connection,
            DEMO_SYNC,
            tenant_id=scope.tenant_id,
            dedupe_key=str(run.id),
            payload={"run_id": str(run.id), "staff": staff, "passes": passes, "after": ""},
            due_at=now,
            now=now,
        )
        await record_event(
            connection, "sync_requested", tenant_id=scope.tenant_id, actor=scope.actor, at=now
        )
        return run

    async def _hurry(self, tenant_id: UUID, requested_at: datetime) -> None:
        """Ask the sweep once per run. A sweep that never started yet hurries by itself."""
        async with short_transaction(self._engine) as connection:
            scan = await _scan(connection, tenant_id)
        asked = scan.manual_requested_at if scan else None
        if scan is not None and (asked is None or asked < requested_at):
            await self._scanner.sync_now(tenant_id)

    # --- For the worker

    async def refresh_demo(self, job: Row[Any], leader: LeaseToken) -> None:
        """One pass of a run, for a visitor or for staff."""
        async with short_transaction(self._engine) as connection:
            run = (
                await connection.execute(
                    select(SyncRun).where(SyncRun.id == UUID(job.payload["run_id"]))
                )
            ).one_or_none()
            if run is None or run.finished_at is not None:
                await finish_job(connection, job, "outdated", self._clock.now())
                return
        if self._clock.now() - run.requested_at >= _LONGEST_RUN:
            missing = max(1, (run.total or 0) - run.done)
            await self._save(job, leader, run, done=run.done, failed=missing, finished=True)
        elif job.payload["staff"]:
            await self._watch_sweep(job, leader, run)
        else:
            await self._read_parcels(job, leader, run)

    async def _watch_sweep(self, job: Row[Any], leader: LeaseToken, run: Row[Any]) -> None:
        # The press asked already. This repeats it when that request was lost in a crash.
        await self._hurry(run.tenant_id, run.requested_at)
        async with short_transaction(self._engine) as connection:
            scan = await _scan(connection, run.tenant_id)
        if scan is not None and scan.completed_passes > job.payload["passes"]:
            total = scan.last_total or 0
            await self._save(job, leader, run, done=total, failed=0, total=total, finished=True)
            return
        moved = max(run.requested_at, scan.updated_at) if scan else run.requested_at
        stalled = self._clock.now() - moved >= _STALLED_AFTER
        done, total = _swept(run, scan)
        missing = max(1, (total or 0) - done) if stalled else 0
        await self._save(job, leader, run, done=done, failed=missing, total=total, finished=stalled)

    async def _read_parcels(self, job: Row[Any], leader: LeaseToken, run: Row[Any]) -> None:
        async with short_transaction(self._engine) as connection:
            awbs = list(
                (
                    await connection.execute(
                        select(Shipment.awb)
                        .where(
                            Shipment.tenant_id == run.tenant_id,
                            Shipment.created_at <= run.requested_at,
                            Shipment.awb > job.payload["after"],
                        )
                        .order_by(Shipment.awb)
                        .limit(_PARCELS_PER_PASS + 1)
                    )
                ).scalars()
            )
        done, failed, last = run.done, run.failed, job.payload["after"]
        waited = self._clock.now() - run.requested_at > _PATIENCE
        lane = Lane.RECONCILE if waited else Lane.POLL
        started, read, pause = self._clock.monotonic(), 0, timedelta(0)
        for awb in awbs[:_PARCELS_PER_PASS]:
            if read and self._clock.monotonic() - started > _PASS_SECONDS:
                break
            try:
                if await self._read(run.tenant_id, awb, lane):
                    done += 1
                else:
                    failed += 1
            except _Busy as busy:
                pause = busy.wait
                break
            last, read = awb, read + 1
        await self._save(
            job,
            leader,
            run,
            done=done,
            failed=failed,
            total=max(run.total or 0, done + failed),
            finished=read == len(awbs),
            payload={**job.payload, "after": last},
            pause=pause,
        )

    async def _read(self, tenant_id: UUID, awb: str, lane: Lane) -> bool:
        """Trouble with one parcel must not hide the others."""
        deadline = self._clock.monotonic() + _READ_SECONDS
        try:
            await self._hints.read_parcel(tenant_id, awb, lane=lane, by="sync", deadline=deadline)
        except TmsReadFailed as error:
            if error.failure in _NO_CALL_LEFT:
                raise _Busy(error.retry_after) from None
            return False
        return True

    async def _save(
        self,
        job: Row[Any],
        leader: LeaseToken,
        run: Row[Any],
        *,
        done: int,
        failed: int,
        finished: bool,
        total: int | None = None,
        payload: dict[str, Any] | None = None,
        pause: timedelta = timedelta(0),
    ) -> None:
        """The progress and the next step of the job belong together."""
        async with short_transaction(self._engine) as connection:
            await assert_fence(connection, leader)
            now = self._clock.now()
            await connection.execute(
                update(SyncRun)
                .where(SyncRun.id == run.id, SyncRun.finished_at.is_(None))
                .values(
                    done=done,
                    failed=failed,
                    total=run.total if total is None else total,
                    finished_at=now if finished else None,
                )
            )
            if not finished:
                due = now + (_LOOK_AGAIN if job.payload["staff"] else pause)
                await postpone_job(connection, job, due, payload=payload)
                return
            await finish_job(connection, job, "failed" if failed else "synced", now)
            await record_event(
                connection,
                "sync_finished",
                tenant_id=run.tenant_id,
                actor="worker",
                at=now,
                count=done,
                code="failed" if failed else "done",
            )


async def _open_run(connection: AsyncConnection, tenant_id: UUID) -> Row[Any] | None:
    return (
        await connection.execute(
            select(SyncRun).where(SyncRun.tenant_id == tenant_id, SyncRun.finished_at.is_(None))
        )
    ).one_or_none()


async def _latest_run(connection: AsyncConnection, tenant_id: UUID) -> Row[Any] | None:
    return (
        await connection.execute(
            select(SyncRun)
            .where(SyncRun.tenant_id == tenant_id)
            # Several runs share a moment only in tests with a stopped clock.
            .order_by(SyncRun.requested_at.desc(), SyncRun.finished_at.desc().nulls_first())
            .limit(1)
        )
    ).one_or_none()


async def _scan(connection: AsyncConnection, tenant_id: UUID) -> Row[Any] | None:
    return (
        await connection.execute(select(TmsScan).where(TmsScan.tenant_id == tenant_id))
    ).one_or_none()


async def _count_parcels(connection: AsyncConnection, tenant_id: UUID, now: datetime) -> int:
    counted = await connection.scalar(
        select(func.count())
        .select_from(Shipment)
        .where(Shipment.tenant_id == tenant_id, Shipment.created_at <= now)
    )
    return counted or 0


async def _last_success(connection: AsyncConnection, tenant_id: UUID) -> datetime | None:
    """For staff the regular sweep counts too, because it reads the same."""
    pressed = await connection.scalar(
        select(func.max(SyncRun.finished_at)).where(
            SyncRun.tenant_id == tenant_id, SyncRun.failed == 0
        )
    )
    scan = await _scan(connection, tenant_id)
    moments = [moment for moment in (pressed, scan and scan.completed_at) if moment]
    return max(moments, default=None)


async def _view(connection: AsyncConnection, run: Row[Any], now: datetime) -> SyncView:
    done, total = run.done, run.total
    if run.finished_at is None:
        # Fresher than the run itself, which the worker updates only every few seconds.
        done, total = _swept(run, await _scan(connection, run.tenant_id))
        state = "running" if done or run.failed else "queued"
    else:
        state = "failed" if run.failed else "done"
    return SyncView(
        job_id=run.id,
        state=state,
        done=done,
        total=total,
        failed=run.failed,
        requested_at=run.requested_at,
        last_success_at=await _last_success(connection, run.tenant_id),
        cooldown_seconds=_cooldown(run, now),
        retryable=state == "failed",
    )


def _swept(run: Row[Any], scan: Row[Any] | None) -> tuple[int, int | None]:
    """How many parcels the sweep has read, never less than we already showed."""
    if scan is None or scan.last_total is None:
        return run.done, run.total
    total = scan.last_total
    return min(total, max(run.done, scan.pages_read * PER_PAGE)), total


def _cooldown(run: Row[Any] | None, now: datetime) -> float:
    """Seconds until the next run may start. After a failure a retry is possible soon."""
    if run is None or run.finished_at is None:
        return 0
    wait = RETRY_SOON if run.failed else SYNC_COOLDOWN
    return max(0.0, (run.finished_at + wait - now).total_seconds())
