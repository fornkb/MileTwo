"""The inline time limit with a real clock and a real socket. Nothing is simulated here."""

import time
from collections.abc import Callable

import pytest
from sqlalchemy.ext.asyncio import AsyncEngine

from app.clock import SystemClock
from app.config import Settings
from app.services import Services
from fake_tms.faults import Fault
from fake_tms.transport import serve
from tests.faults.report import save
from tests.world import World, secret_settings

BUDGET = 15.0


async def connect(engine: AsyncEngine, base_url: str, world: World) -> World:
    """The same world, reached over HTTP instead of in memory."""
    settings = Settings(_env_file=None, app_env="test", **secret_settings(tms_base_url=base_url))
    services = Services.build(settings, engine, world.clock)
    assert services is not None
    return World(engine, world.clock, world.tms, world.app, services)


@pytest.mark.parametrize("trouble", ["drop_after", "failed_twice", "all_slow", "hanging_reads"])
async def test_an_answer_or_an_honest_unknown_within_15_seconds(
    engine: AsyncEngine, trouble: str, record_property: Callable[[str, object], None]
) -> None:
    world = World.build(engine, SystemClock())
    chat = await world.open_chat(await world.tenant())
    day = 2 if world.slot(1).date.weekday() == 6 else 1
    write = await world.enqueue(chat, world.slot(day))
    faults = world.tms.faults
    async with serve(world.app) as base_url:
        remote = await connect(engine, base_url, world)
        match trouble:
            case "drop_after":
                faults.next("write", Fault.DROP_AFTER)
            case "failed_twice":
                faults.next("write", Fault.ERROR_BEFORE, Fault.ERROR_BEFORE)
            case "all_slow":
                faults.next("read", None)
                faults.next("write", *[Fault.SLOW] * 5)
                faults.next("read", *[Fault.SLOW] * 10)
            case "hanging_reads":
                faults.outage = Fault.SLOW
        world.tms.calls_log.clear()
        started = time.monotonic()
        done = await remote.dispatch(write, seconds=BUDGET)
        seconds = time.monotonic() - started
        calls = remote.traffic(chat.awb)
        await remote.services.close()

    record_property("longest_answer_seconds", round(seconds, 2))
    record_property("duplicate_bookings", max(0, world.tms.bookings(chat.awb) - 1))
    assert seconds < BUDGET + 0.5
    if trouble in ("drop_after", "failed_twice"):
        assert done.state == "SUCCEEDED"
        assert world.tms.bookings(chat.awb) == 1
        assert calls.count("reattempt") == (1 if trouble == "drop_after" else 3)
    else:
        assert not done.resolved, "never a guess"
        assert done.retry_after is not None
        assert await world.outcome(write) is None
        assert world.tms.bookings(chat.awb) <= 1
    save(
        f"real_time_{trouble}",
        seconds=round(seconds, 2),
        budget_seconds=BUDGET,
        state=done.state,
        bookings=world.tms.bookings(chat.awb),
        calls=calls,
    )
