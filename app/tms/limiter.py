"""Rolling call budget per TMS key, shared by every task, process and restart.

The TMS allows 30 calls a minute per key. We stop at 28 in any 61 seconds.

Rules:
- A call is counted in Postgres before it is made. No database, no call.
- Locking the credential row makes overlapping processes take turns. Nothing sleeps inside
  a transaction or holds a connection while it waits.
- Each lane stops at its own ceiling, so background work cannot use up the window and make a
  customer wait for it to pass.
- A background waiter moves up one lane per minute, so nothing starves. It never reaches the
  opt-out lane.
- Order between lanes is kept within one process. Across processes only the budget, the
  ceilings and the cooldown are shared.
"""

import asyncio
from collections.abc import Sequence
from contextlib import suppress
from dataclasses import dataclass, field
from datetime import timedelta
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from app.clock import Clock
from app.db.engine import short_transaction
from app.db.models import SCHEMA
from app.tms.budget import CALLS_PER_WINDOW, WINDOW_SECONDS
from app.tms.types import Lane

AGING_SECONDS = 60.0

# A lane may reserve while fewer calls than this are in the window. Scaled for other limits.
_CEILINGS = {
    Lane.OPT_OUT: 28,
    Lane.INTERACTIVE: 27,
    Lane.START: 24,
    Lane.RECONCILE: 20,
    Lane.POLL: 14,
}

_LOCK = text(f"""
    SELECT cooldown_until FROM {SCHEMA}.tms_credentials WHERE id = :credential FOR UPDATE
""")  # noqa: S608 - SCHEMA is a constant

_USED = text(f"""
    WITH expired AS (
        DELETE FROM {SCHEMA}.tms_calls WHERE credential_id = :credential AND reserved_at <= :cutoff
    )
    SELECT reserved_at FROM {SCHEMA}.tms_calls
    WHERE credential_id = :credential AND reserved_at > :cutoff
    ORDER BY reserved_at
""")  # noqa: S608

# The clock moved back. Without this the calls would stay "just used" until it caught up.
_CLAMP = text(f"""
    UPDATE {SCHEMA}.tms_calls SET reserved_at = :now
    WHERE credential_id = :credential AND reserved_at > :now
""")  # noqa: S608

_RESERVE = text(f"""
    WITH call AS (
        INSERT INTO {SCHEMA}.tms_calls (credential_id, lane, reserved_at)
        VALUES (:credential, :lane, :now)
        RETURNING id
    ), counted AS (
        INSERT INTO {SCHEMA}.tms_call_counts AS counts
            (credential_id, hour, lane, calls, longest_wait_ms)
        VALUES (:credential, :hour, :lane, 1, :waited_ms)
        ON CONFLICT (credential_id, hour, lane) DO UPDATE SET
            calls = counts.calls + 1,
            longest_wait_ms = greatest(counts.longest_wait_ms, excluded.longest_wait_ms)
    )
    SELECT id FROM call
""")  # noqa: S608

# The caller did other work after the wait. Count the call from now, unless the key was
# paused meanwhile or the call is too old to be in the window.
_RENEW = text(f"""
    UPDATE {SCHEMA}.tms_calls AS call SET reserved_at = greatest(reserved_at, :now)
    WHERE id = :call AND NOT EXISTS (
        SELECT FROM {SCHEMA}.tms_credentials AS key
        WHERE key.id = call.credential_id AND key.cooldown_until > :now
    )
    RETURNING id
""")  # noqa: S608

_COOL_DOWN = text(f"""
    UPDATE {SCHEMA}.tms_credentials
    SET cooldown_until = greatest(cooldown_until, :until)
    WHERE id = :credential
    RETURNING id
""")  # noqa: S608


class BudgetExhausted(Exception):
    """No slot can be had before the deadline. No call was counted."""


class UnknownCredential(LookupError):
    """We do not hold this key, or no longer."""

    def __init__(self) -> None:
        super().__init__("unknown TMS credential")


# All times below are clock.monotonic() values.


@dataclass(eq=False, slots=True)
class _Waiter:
    lane: Lane
    since: float
    deadline: float | None
    granted: asyncio.Future[int]

    def reaches(self, lane: int) -> float:
        """When aging has moved this waiter up to that lane."""
        return self.since + AGING_SECONDS * (self.lane - lane)

    def lane_at(self, now: float) -> Lane:
        lane = self.lane
        while lane > Lane.INTERACTIVE and self.reaches(lane - 1) <= now:
            lane = Lane(lane - 1)
        return lane

    def missed(self, moment: float) -> bool:
        return self.deadline is not None and moment >= self.deadline


@dataclass(frozen=True, slots=True)
class _Window:
    expiries: Sequence[float]  # oldest call first
    paused_until: float

    def opens_at(self, ceiling: int) -> float:
        excess = len(self.expiries) - ceiling
        return self.paused_until if excess < 0 else max(self.paused_until, self.expiries[excess])


@dataclass(eq=False, slots=True)
class _Queue:
    """The waiters of one key in order of arrival, and the task that serves them."""

    waiters: list[_Waiter] = field(default_factory=list)
    changed: asyncio.Event = field(default_factory=asyncio.Event)
    server: asyncio.Task[None] | None = None


class TmsLimiter:
    def __init__(
        self,
        engine: AsyncEngine,
        clock: Clock,
        *,
        limit: int = CALLS_PER_WINDOW,
        window: float = WINDOW_SECONDS,
    ) -> None:
        self._engine = engine
        self._clock = clock
        self._window = timedelta(seconds=window)
        self._ceilings = {
            lane: max(1, limit * ceiling // CALLS_PER_WINDOW) for lane, ceiling in _CEILINGS.items()
        }
        self._queues: dict[UUID, _Queue] = {}

    async def acquire(
        self, credential_id: UUID, lane: Lane, *, deadline: float | None = None
    ) -> int:
        """Wait for a slot and count the call. Every attempt needs its own slot.

        Returns the id of the counted call, for renew().

        The deadline is a clock.monotonic() value. Database errors reach the caller.
        """
        queue = self._queues.get(credential_id)
        if queue is None:
            queue = self._queues[credential_id] = _Queue()
            queue.server = asyncio.create_task(self._serve(credential_id, queue))
        granted: asyncio.Future[int] = asyncio.get_running_loop().create_future()
        waiter = _Waiter(lane, self._clock.monotonic(), deadline, granted)
        queue.waiters.append(waiter)
        queue.changed.set()
        try:
            return await granted
        finally:
            with suppress(ValueError):  # already gone, unless this task was cancelled
                queue.waiters.remove(waiter)
                queue.changed.set()

    async def renew(self, connection: AsyncConnection, call: int) -> bool:
        """The call leaves only now. False: it must not leave, so wait for a new slot.

        Without this, calls that were counted early and sent late could meet the next
        window's calls and pass the limit of the TMS.
        """
        return await connection.scalar(_RENEW, {"call": call, "now": self._clock.now()}) is not None

    async def cool_down(self, credential_id: UUID, seconds: float) -> None:
        """Honour Retry-After for every caller of this key, in every lane and process."""
        until = self._clock.now() + timedelta(seconds=max(0.0, seconds))
        async with short_transaction(self._engine) as connection:
            found = await connection.scalar(
                _COOL_DOWN, {"credential": credential_id, "until": until}
            )
        if found is None:
            raise UnknownCredential
        if queue := self._queues.get(credential_id):
            queue.changed.set()

    async def _serve(self, credential_id: UUID, queue: _Queue) -> None:
        """Serve one key until nobody waits. Other keys have their own task."""
        try:
            while queue.waiters:
                queue.changed.clear()
                now = self._clock.monotonic()
                best = min(queue.waiters, key=lambda waiter: waiter.lane_at(now))
                call, window = await self._reserve(credential_id, best)
                if call is not None:
                    self._settle(queue, best, call)
                now = self._clock.monotonic()
                for waiter in list(queue.waiters):
                    if waiter.missed(max(now, self._ready_at(waiter, window, now))):
                        self._settle(queue, waiter, BudgetExhausted("no call slot in time"))
                if queue.waiters:
                    ready = min(self._ready_at(waiter, window, now) for waiter in queue.waiters)
                    await self._pause(queue, ready - now)
        except Exception as error:
            for waiter in list(queue.waiters):
                self._settle(queue, waiter, error)
        finally:
            del self._queues[credential_id]

    @staticmethod
    def _settle(queue: _Queue, waiter: _Waiter, result: int | Exception) -> None:
        if waiter in queue.waiters:
            queue.waiters.remove(waiter)
        if waiter.granted.done():  # cancelled meanwhile. A slot taken for it stays counted.
            return
        if isinstance(result, Exception):
            waiter.granted.set_exception(result)
        else:
            waiter.granted.set_result(result)

    def _ready_at(self, waiter: _Waiter, window: _Window, now: float) -> float:
        """The earliest time this waiter could reserve, in its lane now or in a better one."""
        current = waiter.lane_at(now)
        best = min(current, Lane.INTERACTIVE)
        return min(
            max(waiter.reaches(lane), window.opens_at(self._ceilings[Lane(lane)]))
            for lane in range(current, best - 1, -1)
        )

    async def _pause(self, queue: _Queue, seconds: float) -> None:
        """Sleep, but wake for a new waiter, a cancelled one or a cooldown."""
        if seconds <= 0 or queue.changed.is_set():
            return
        tasks = (
            asyncio.ensure_future(self._clock.sleep(seconds)),
            asyncio.ensure_future(queue.changed.wait()),
        )
        try:
            await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        finally:
            for task in tasks:
                task.cancel()

    async def _reserve(self, credential_id: UUID, waiter: _Waiter) -> tuple[int | None, _Window]:
        """Take a slot if the window allows it now. Returns the window as it then stands."""
        key = {"credential": credential_id}
        async with short_transaction(self._engine) as connection:
            credential = (await connection.execute(_LOCK, key)).one_or_none()
            if credential is None:
                raise UnknownCredential
            # Read the time after the lock wait, or the call would look older than it is.
            now, moment = self._clock.now(), self._clock.monotonic()
            rows = await connection.scalars(_USED, {**key, "cutoff": now - self._window})
            used = rows.all()
            if used and used[-1] > now:
                await connection.execute(_CLAMP, {**key, "now": now})
            expiries = [
                moment + (min(reserved_at, now) + self._window - now).total_seconds()
                for reserved_at in used
            ]
            cooldown = credential.cooldown_until
            paused = 0.0 if cooldown is None else max(0.0, (cooldown - now).total_seconds())
            window = _Window(expiries, moment + paused)
            if waiter.missed(moment) or self._ready_at(waiter, window, moment) > moment:
                return None, window
            call = await connection.scalar(
                _RESERVE,
                {
                    **key,
                    "lane": waiter.lane,
                    "now": now,
                    "hour": now.replace(minute=0, second=0, microsecond=0),
                    "waited_ms": round((moment - waiter.since) * 1000),
                },
            )
        return call, _Window([*expiries, moment + self._window.total_seconds()], moment + paused)
