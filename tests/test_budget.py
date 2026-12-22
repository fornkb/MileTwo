import asyncio

import pytest

from app.tms.budget import CALLS_PER_WINDOW, WINDOW_SECONDS, RollingBudget


class Time:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now

    async def sleep(self, seconds: float) -> None:
        self.now += seconds
        await asyncio.sleep(0)


def most_in_a_minute(calls: list[float]) -> int:
    return max(sum(start <= other < start + 60 for other in calls) for start in calls)


async def test_never_more_than_28_calls_in_any_rolling_minute() -> None:
    time = Time()
    budget = RollingBudget(now=time, sleep=time.sleep)
    made: list[float] = []

    async def call(index: int) -> None:
        if index % 7 == 0:
            time.now += 0.9
        await budget.acquire()
        made.append(time.now)

    await asyncio.gather(*(call(index) for index in range(100)))
    assert len(made) == 100
    assert most_in_a_minute(made) == CALLS_PER_WINDOW


async def test_history_from_an_earlier_run_still_counts() -> None:
    time = Time()
    history = [time.now - 10.0] * CALLS_PER_WINDOW
    budget = RollingBudget(now=time, sleep=time.sleep, history=history)
    await budget.acquire()
    assert time.now == pytest.approx(1000 - 10 + WINDOW_SECONDS)


async def test_clock_going_backwards_never_frees_slots() -> None:
    time = Time()
    budget = RollingBudget(now=time, sleep=time.sleep, history=[time.now + 500] * CALLS_PER_WINDOW)
    await budget.acquire()
    assert time.now == pytest.approx(1000 + WINDOW_SECONDS)


async def test_cool_down_blocks_every_caller() -> None:
    time = Time()
    budget = RollingBudget(now=time, sleep=time.sleep)
    budget.cool_down(25)
    await asyncio.gather(budget.acquire(), budget.acquire())
    assert min(budget.history) == pytest.approx(1025)
