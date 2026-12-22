"""Leader worker: holds the lease, and runs the background duties while it leads.

The heartbeat has its own task, so a slow TMS call cannot cost us the lease. Every duty
runs one bounded piece of work at a time and says when it wants to run again. Duties write
only in transactions that first check the lease fence, so an old leader that wakes up late
fails instead of writing.
"""

import asyncio
import contextlib
import logging
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, field
from datetime import timedelta
from uuid import uuid4

from sqlalchemy.ext.asyncio import AsyncEngine

from app.clock import Clock
from app.db.lease import LeaseLost, LeaseStore, LeaseToken
from app.logs import log_event

logger = logging.getLogger(__name__)

LEASE_TTL = timedelta(seconds=30)
HEARTBEAT_SECONDS = 10.0
_TICK_TIMEOUT_SECONDS = 8.0
_STOP_GRACE_SECONDS = 9.0
_MAX_BACKOFF_SECONDS = 60.0


@dataclass(slots=True)
class Duty:
    """`run` does one bounded piece of work and returns the seconds until the next one."""

    name: str
    run: Callable[[LeaseToken], Awaitable[float]]
    wake: asyncio.Event = field(default_factory=asyncio.Event)


class LeaderWorker:
    def __init__(
        self,
        engine: AsyncEngine,
        clock: Clock,
        *,
        ensure_schema: Callable[[], Awaitable[None]] | None = None,
        ttl: timedelta = LEASE_TTL,
        heartbeat_seconds: float = HEARTBEAT_SECONDS,
        duties: Sequence[Duty] = (),
    ) -> None:
        self._store = LeaseStore(engine, ttl=ttl)
        self._clock = clock
        self._ensure_schema = ensure_schema
        self._ttl_seconds = ttl.total_seconds()
        self._heartbeat = heartbeat_seconds
        self._holder = uuid4()
        self._token: LeaseToken | None = None
        self._deadline = 0.0
        self._stopping = asyncio.Event()
        self._task: asyncio.Task[None] | None = None
        self._duties = tuple(duties)
        self._duty_tasks: list[asyncio.Task[None]] = []

    @property
    def leadership(self) -> LeaseToken | None:
        """The token while we can still prove we lead, using a conservative local deadline."""
        return self._token if self._clock.monotonic() < self._deadline else None

    def start(self) -> None:
        self._task = asyncio.create_task(self._run(), name="leader-worker")
        self._duty_tasks = [
            asyncio.create_task(self._repeat(duty), name=f"duty-{duty.name}")
            for duty in self._duties
        ]

    def wake(self) -> None:
        """Ask every duty for a catch-up pass now. Returns at once and touches nothing."""
        for duty in self._duties:
            duty.wake.set()

    async def stop(self) -> None:
        """Finish the current tick, then hand the lease back so a successor starts at once."""
        self._stopping.set()
        # Durable work is safe to interrupt: leases expire and the next leader checks first.
        for task in self._duty_tasks:
            task.cancel()
        await asyncio.gather(*self._duty_tasks, return_exceptions=True)
        if self._task is not None:
            try:
                async with asyncio.timeout(_STOP_GRACE_SECONDS):
                    await self._task
            except TimeoutError:
                log_event(logger, logging.WARNING, "worker_stop_timed_out")
        if self._token is not None:
            try:
                async with asyncio.timeout(3):
                    await self._store.release(self._token)
            except Exception as exc:
                log_event(
                    logger, logging.WARNING, "lease_release_failed", error_type=type(exc).__name__
                )
            self._token, self._deadline = None, 0.0

    async def _run(self) -> None:
        failures = 0
        while not self._stopping.is_set():
            try:
                await self.tick()
                if failures:
                    self.wake()  # the database is back, so catch up now
                failures = 0
            except Exception as exc:
                failures += 1
                log_event(
                    logger,
                    logging.WARNING,
                    "worker_tick_failed",
                    error_type=type(exc).__name__,
                    attempt=failures,
                )
            # Retry quickly after a failure, but never faster than once a second.
            delay = (
                min(self._heartbeat, float(2 ** min(failures - 1, 5)))
                if failures
                else (self._heartbeat)
            )
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self._stopping.wait(), timeout=delay)

    async def _repeat(self, duty: Duty) -> None:
        failures = 0
        while True:
            duty.wake.clear()
            leader = self.leadership
            delay = 0.5  # not leading yet
            if leader is not None:
                try:
                    delay = await duty.run(leader)
                    failures = 0
                except LeaseLost:
                    delay = 1.0
                except Exception as exc:
                    failures += 1
                    delay = min(_MAX_BACKOFF_SECONDS, float(2 ** min(failures, 6)))
                    log_event(
                        logger,
                        logging.WARNING,
                        "duty_failed",
                        check=duty.name,
                        error_type=type(exc).__name__,
                        attempt=failures,
                    )
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(duty.wake.wait(), timeout=max(0.01, delay))

    async def tick(self) -> None:
        if self._ensure_schema is not None:
            await self._ensure_schema()
            self._ensure_schema = None
        # Measured before the call: our deadline is always earlier than the database's.
        started = self._clock.monotonic()
        async with asyncio.timeout(_TICK_TIMEOUT_SECONDS):
            if self._token is not None and await self._store.renew(self._token):
                self._deadline = started + self._ttl_seconds
                return
            if self._token is not None:
                log_event(logger, logging.WARNING, "lease_lost", fence=self._token.fence)
                self._token, self._deadline = None, 0.0
                started = self._clock.monotonic()
            self._token = await self._store.acquire(self._holder)
        if self._token is not None:
            self._deadline = started + self._ttl_seconds
            log_event(logger, logging.INFO, "lease_acquired", fence=self._token.fence)
