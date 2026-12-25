"""The call budget against a real Postgres.

Most tests use VirtualClock: time stands still until every limiter with work left is asleep,
then jumps to the first wake-up. That gives the tightest schedule the limiter could produce.
"""

# ruff: noqa: S608 - SCHEMA is a constant

import asyncio
import time
from collections.abc import Sequence
from datetime import UTC, datetime
from uuid import UUID, uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.engine import URL
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncEngine

from app.clock import SystemClock
from app.db.engine import create_engine
from app.db.models import SCHEMA
from app.tms.budget import CALLS_PER_WINDOW, WINDOW_SECONDS
from app.tms.limiter import AGING_SECONDS, BudgetExhausted, TmsLimiter
from app.tms.types import Lane
from tests.conftest import FakeClock
from tests.flaky_proxy import FlakyProxy


class VirtualClock(FakeClock):
    def __init__(self) -> None:
        super().__init__()
        self._sleepers: list[tuple[float, asyncio.Future[None]]] = []

    @property
    def sleeping(self) -> int:
        return len(self._sleepers)

    async def sleep(self, seconds: float) -> None:
        sleeper = (self.seconds + seconds, asyncio.get_running_loop().create_future())
        self._sleepers.append(sleeper)
        try:
            await sleeper[1]
        finally:
            self._sleepers.remove(sleeper)

    def advance(self, seconds: float) -> None:
        super().advance(seconds)
        for wake_at, future in self._sleepers:
            if wake_at <= self.seconds and not future.done():
                future.set_result(None)

    async def settle(self) -> None:
        """Let new waiters join and be looked at, until the one busy key sleeps again."""
        await asyncio.sleep(0.05)
        async with asyncio.timeout(10):
            while not self._sleepers:
                await asyncio.sleep(0.001)

    async def run(self, *groups: Sequence[asyncio.Task[None]]) -> None:
        """Let time pass until all tasks end. Each group waits behind one sleeper."""
        await asyncio.sleep(0.05)
        async with asyncio.timeout(25):
            while busy := sum(any(not task.done() for task in group) for group in groups):
                if self.sleeping >= busy:
                    self.advance(max(0.0, min(at for at, _ in self._sleepers) - self.seconds))
                await asyncio.sleep(0.001)
        for group in groups:
            await asyncio.gather(*group)


@pytest.fixture
def clock() -> VirtualClock:
    return VirtualClock()


async def add_credential(engine: AsyncEngine) -> UUID:
    identifier = uuid4()
    async with engine.begin() as connection:
        await connection.execute(
            text(
                f"INSERT INTO {SCHEMA}.tms_credentials"
                " (id, partition, api_key, key_version, created_at)"
                " VALUES (:id, 'house', :key, 1, now())"
            ),
            {"id": identifier, "key": b"x"},
        )
    return identifier


async def counted(engine: AsyncEngine, credential: UUID) -> int:
    async with engine.connect() as connection:
        total = await connection.scalar(
            text(
                f"SELECT coalesce(sum(calls), 0) FROM {SCHEMA}.tms_call_counts"
                " WHERE credential_id = :id"
            ),
            {"id": credential},
        )
    return int(total or 0)


class Calls:
    """Starts tasks that take one slot each and notes when they got it."""

    def __init__(self, clock: FakeClock) -> None:
        self._clock = clock
        self.at: list[float] = []
        self.names: list[str] = []

    def start(
        self, limiter: TmsLimiter, key: UUID, lane: Lane, count: int = 1, name: str = ""
    ) -> list[asyncio.Task[None]]:
        async def call() -> None:
            await limiter.acquire(key, lane)
            self.at.append(self._clock.monotonic())
            self.names.append(name or lane.name)

        return [asyncio.create_task(call()) for _ in range(count)]


def most_in(calls: list[float], seconds: float) -> int:
    return max(sum(start <= other < start + seconds for other in calls) for start in calls)


async def fill(limiter: TmsLimiter, key: UUID, count: int = CALLS_PER_WINDOW) -> None:
    for _ in range(count):
        await limiter.acquire(key, Lane.OPT_OUT)


# --- The window


async def test_100_calls_at_once_never_pass_28_in_any_minute(
    engine: AsyncEngine, clock: VirtualClock
) -> None:
    key, calls = await add_credential(engine), Calls(clock)
    await clock.run(calls.start(TmsLimiter(engine, clock), key, Lane.OPT_OUT, 100))
    assert len(calls.at) == 100
    assert most_in(calls.at, 60) == CALLS_PER_WINDOW
    # As fast as the rule allows: 28 at once, then 28 more after each window.
    assert max(calls.at) - min(calls.at) == pytest.approx(3 * WINDOW_SECONDS, abs=0.01)
    assert await counted(engine, key) == 100


async def test_safe_with_a_clock_that_jumps_on_every_sleep(
    engine: AsyncEngine, fake_clock: FakeClock
) -> None:
    key, calls = await add_credential(engine), Calls(fake_clock)
    limiter = TmsLimiter(engine, fake_clock)
    await asyncio.gather(
        *(task for lane in Lane for task in calls.start(limiter, key, lane, count=20))
    )
    assert len(calls.at) == 100
    assert most_in(calls.at, 60) <= CALLS_PER_WINDOW


async def test_overlapping_processes_share_one_window(
    engine: AsyncEngine, database: URL, clock: VirtualClock
) -> None:
    key, calls = await add_credential(engine), Calls(clock)
    engines = [create_engine(database) for _ in range(4)]
    try:
        await clock.run(
            *(calls.start(TmsLimiter(own, clock), key, Lane.OPT_OUT, 25) for own in engines)
        )
    finally:
        for own in engines:
            await own.dispose()
    assert len(calls.at) == 100
    assert most_in(calls.at, 60) == CALLS_PER_WINDOW


async def test_restart_in_mid_window_keeps_the_count(
    engine: AsyncEngine, clock: VirtualClock
) -> None:
    key, calls = await add_credential(engine), Calls(clock)
    await fill(TmsLimiter(engine, clock), key, 20)
    clock.advance(30)
    await clock.run(calls.start(TmsLimiter(engine, clock), key, Lane.OPT_OUT, 10))
    waits = sorted(at - 1000 for at in calls.at)
    assert waits == pytest.approx([30] * 8 + [WINDOW_SECONDS] * 2, abs=0.01)


async def test_a_call_that_leaves_late_counts_from_then_on(
    engine: AsyncEngine, clock: VirtualClock
) -> None:
    """Otherwise the late calls and those of the next window pass the limit together."""
    key, calls = await add_credential(engine), Calls(clock)
    limiter = TmsLimiter(engine, clock)
    early = [await limiter.acquire(key, Lane.OPT_OUT) for _ in range(4)]
    await fill(limiter, key, CALLS_PER_WINDOW - 4)
    clock.advance(2.5)
    async with engine.begin() as connection:
        assert all([await limiter.renew(connection, call) for call in early])
    await clock.run(calls.start(limiter, key, Lane.OPT_OUT, CALLS_PER_WINDOW))
    waits = sorted(at - 1000 for at in calls.at)
    assert waits == pytest.approx(
        [WINDOW_SECONDS] * (CALLS_PER_WINDOW - 4) + [WINDOW_SECONDS + 2.5] * 4, abs=0.01
    )


async def test_a_call_is_not_renewed_when_the_key_is_paused_or_the_call_too_old(
    engine: AsyncEngine, clock: VirtualClock
) -> None:
    key, limiter = await add_credential(engine), TmsLimiter(engine, clock)
    old = await limiter.acquire(key, Lane.OPT_OUT)
    clock.advance(WINDOW_SECONDS + 1)
    new = await limiter.acquire(key, Lane.OPT_OUT)
    async with engine.begin() as connection:
        assert not await limiter.renew(connection, old)
        assert await limiter.renew(connection, new)
    await limiter.cool_down(key, 5)
    async with engine.begin() as connection:
        assert not await limiter.renew(connection, new)


async def test_real_time_window(engine: AsyncEngine) -> None:
    key = await add_credential(engine)
    limiter = TmsLimiter(engine, SystemClock(), limit=5, window=1.0)
    made: list[float] = []

    async def call() -> None:
        await limiter.acquire(key, Lane.OPT_OUT)
        made.append(time.monotonic())

    await asyncio.gather(*(call() for _ in range(20)))
    assert len(made) == 20
    # The tenth of a second is the same kind of margin that 61 s gives over 60 s.
    assert most_in(made, 0.9) <= 5
    assert max(made) - min(made) < 6


async def test_two_keys_do_not_slow_each_other(engine: AsyncEngine, clock: VirtualClock) -> None:
    limiter = TmsLimiter(engine, clock)
    first, second = Calls(clock), Calls(clock)
    await clock.run(
        first.start(limiter, await add_credential(engine), Lane.OPT_OUT, 100),
        second.start(limiter, await add_credential(engine), Lane.OPT_OUT, 100),
    )
    for calls in (first, second):
        assert most_in(calls.at, 60) == CALLS_PER_WINDOW
        assert max(calls.at) - 1000 == pytest.approx(3 * WINDOW_SECONDS, abs=0.01)


async def test_a_blocked_key_leaves_the_other_free(
    engine: AsyncEngine, clock: VirtualClock
) -> None:
    blocked, free = await add_credential(engine), await add_credential(engine)
    limiter, calls = TmsLimiter(engine, clock), Calls(clock)
    await limiter.cool_down(blocked, 600)
    waiting = calls.start(limiter, blocked, Lane.OPT_OUT, 5)
    await clock.settle()
    await limiter.acquire(free, Lane.POLL)
    assert clock.seconds == 1000
    await clock.run(waiting)


async def test_clock_moved_back_never_frees_slots(engine: AsyncEngine, clock: VirtualClock) -> None:
    key, calls = await add_credential(engine), Calls(clock)
    limiter = TmsLimiter(engine, clock)
    await fill(limiter, key)
    clock.start = clock.start.replace(hour=2)  # the wall clock only: monotonic goes on
    await clock.run(calls.start(limiter, key, Lane.OPT_OUT))
    # Used "now", so one full window. Not free at once, and not blocked for ten hours.
    assert calls.at == pytest.approx([1000 + WINDOW_SECONDS], abs=0.01)


# --- Lanes


async def test_better_lanes_go_first_and_each_lane_is_first_come_first_served(
    engine: AsyncEngine, clock: VirtualClock
) -> None:
    key, calls = await add_credential(engine), Calls(clock)
    limiter = TmsLimiter(engine, clock)
    await fill(limiter, key)
    clock.advance(30)  # the next slot is 31 s away, too soon for aging
    waiting: list[asyncio.Task[None]] = []
    for lane in reversed(Lane):
        for turn in ("1", "2"):
            waiting += calls.start(limiter, key, lane, name=f"{lane.name} {turn}")
        await clock.settle()  # each better lane arrives while the others sleep
    await clock.run(waiting)
    assert calls.names == [f"{lane.name} {turn}" for lane in Lane for turn in ("1", "2")]


async def test_polling_leaves_room_for_customers(engine: AsyncEngine, clock: VirtualClock) -> None:
    key, calls = await add_credential(engine), Calls(clock)
    limiter = TmsLimiter(engine, clock)
    polling = calls.start(limiter, key, Lane.POLL, 40)
    await clock.settle()
    assert len(calls.at) == 14
    for lane, room in ((Lane.RECONCILE, 6), (Lane.START, 4), (Lane.INTERACTIVE, 3)):
        for _ in range(room):
            await limiter.acquire(key, lane)
    await limiter.acquire(key, Lane.OPT_OUT)
    assert clock.seconds == 1000  # nobody waited
    with pytest.raises(BudgetExhausted):
        await limiter.acquire(key, Lane.OPT_OUT, deadline=clock.seconds + 60)
    for task in polling:
        task.cancel()
    await asyncio.gather(*polling, return_exceptions=True)


async def test_aging_lets_polling_through_under_constant_load(
    engine: AsyncEngine, clock: VirtualClock
) -> None:
    key, calls = await add_credential(engine), Calls(clock)
    limiter = TmsLimiter(engine, clock)
    # Always more customers waiting than the window can serve.
    customers = calls.start(limiter, key, Lane.INTERACTIVE, 30)
    poll = calls.start(limiter, key, Lane.POLL)
    while not poll[0].done():
        customers += calls.start(limiter, key, Lane.INTERACTIVE, 30)
        await clock.settle()
        clock.advance(20)
        await clock.settle()
        assert clock.seconds < 1000 + 10 * AGING_SECONDS
    waited = calls.at[calls.names.index("POLL")] - 1000
    assert 3 * AGING_SECONDS <= waited <= 3 * AGING_SECONDS + 2 * WINDOW_SECONDS
    for task in customers:
        task.cancel()
    await asyncio.gather(*customers, return_exceptions=True)


async def test_counts_and_longest_wait_are_kept_per_hour_and_lane(
    engine: AsyncEngine, clock: VirtualClock
) -> None:
    key, calls = await add_credential(engine), Calls(clock)
    limiter = TmsLimiter(engine, clock)
    await fill(limiter, key)
    await clock.run(calls.start(limiter, key, Lane.START))
    async with engine.connect() as connection:
        rows = await connection.execute(
            text(
                f"SELECT hour, lane, calls, longest_wait_ms FROM {SCHEMA}.tms_call_counts"
                " ORDER BY lane"
            )
        )
        stored = [tuple(row) for row in rows]
        left = await connection.scalar(text(f"SELECT count(*) FROM {SCHEMA}.tms_calls"))
    hour = datetime(2026, 12, 22, 12, tzinfo=UTC)
    assert stored == [
        (hour, Lane.OPT_OUT, CALLS_PER_WINDOW, 0),
        (hour, Lane.START, 1, WINDOW_SECONDS * 1000),
    ]
    assert left == 1  # calls older than the window are deleted


# --- Cooldown, deadlines, cancellation, outage


async def test_cooldown_survives_a_restart_and_pauses_every_lane(
    engine: AsyncEngine, clock: VirtualClock
) -> None:
    key, calls = await add_credential(engine), Calls(clock)
    await TmsLimiter(engine, clock).cool_down(key, 45)
    restarted = TmsLimiter(engine, clock)
    await restarted.cool_down(key, 5)  # a shorter one never ends a longer one
    await clock.run([task for lane in Lane for task in calls.start(restarted, key, lane)])
    assert calls.at == pytest.approx([1045] * len(Lane))


async def test_impossible_deadline_is_refused_at_once(
    engine: AsyncEngine, clock: VirtualClock
) -> None:
    key = await add_credential(engine)
    limiter = TmsLimiter(engine, clock)
    await fill(limiter, key)
    for deadline in (clock.seconds - 1, clock.seconds, clock.seconds + 60):
        with pytest.raises(BudgetExhausted):
            await limiter.acquire(key, Lane.OPT_OUT, deadline=deadline)
    assert clock.seconds == 1000
    assert await counted(engine, key) == CALLS_PER_WINDOW


async def test_cooldown_refuses_a_waiter_that_can_no_longer_make_it(
    engine: AsyncEngine, clock: VirtualClock
) -> None:
    key = await add_credential(engine)
    limiter = TmsLimiter(engine, clock)
    await fill(limiter, key)
    waiter = asyncio.create_task(limiter.acquire(key, Lane.OPT_OUT, deadline=clock.seconds + 90))
    await clock.settle()
    await limiter.cool_down(key, 100)
    with pytest.raises(BudgetExhausted):
        await waiter
    assert clock.seconds == 1000


async def test_cancelled_waiter_leaves_no_trace(engine: AsyncEngine, clock: VirtualClock) -> None:
    key, calls = await add_credential(engine), Calls(clock)
    limiter = TmsLimiter(engine, clock)
    await fill(limiter, key)
    first = calls.start(limiter, key, Lane.OPT_OUT, name="cancelled")[0]
    await clock.settle()
    second = calls.start(limiter, key, Lane.OPT_OUT, name="next")
    first.cancel()
    with pytest.raises(asyncio.CancelledError):
        await first
    await clock.run(second)
    assert calls.names == ["next"]
    assert await counted(engine, key) == CALLS_PER_WINDOW + 1

    alone = calls.start(limiter, key, Lane.OPT_OUT, count=CALLS_PER_WINDOW + 1)
    await clock.settle()
    for task in alone:
        task.cancel()
    await asyncio.gather(*alone, return_exceptions=True)
    async with asyncio.timeout(5):
        while clock.sleeping or limiter._queues:
            await asyncio.sleep(0.001)


async def test_unknown_credential_is_an_error(engine: AsyncEngine, clock: VirtualClock) -> None:
    limiter = TmsLimiter(engine, clock)
    with pytest.raises(LookupError):
        await limiter.acquire(uuid4(), Lane.OPT_OUT)
    with pytest.raises(LookupError):
        await limiter.cool_down(uuid4(), 1)


async def test_no_database_means_no_call(
    engine: AsyncEngine, proxy: FlakyProxy, clock: VirtualClock
) -> None:
    key = await add_credential(engine)
    through_proxy = create_engine(proxy.url)
    limiter = TmsLimiter(through_proxy, clock)
    try:
        await limiter.acquire(key, Lane.OPT_OUT)
        proxy.cut()
        results = await asyncio.gather(
            *(limiter.acquire(key, Lane.OPT_OUT) for _ in range(3)), return_exceptions=True
        )
        assert all(isinstance(result, SQLAlchemyError) for result in results)
        assert await counted(engine, key) == 1
        proxy.restore()
        await limiter.acquire(key, Lane.OPT_OUT)
    finally:
        await through_proxy.dispose()
    assert await counted(engine, key) == 2
