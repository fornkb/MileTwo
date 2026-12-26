"""T2 through the judge routes: kill the real app between the booking and the receipt.

FAULT_REAL_WAIT=1 waits for the leases of the dead process instead of ending them by hand.
"""

import asyncio
import contextlib
import time
from collections.abc import Callable
from pathlib import Path

import httpx
from sqlalchemy.engine import URL
from sqlalchemy.ext.asyncio import AsyncEngine

from app.clock import SystemClock
from app.db.models import Message
from fake_tms.faults import Fault
from fake_tms.transport import serve
from tests.eval_world import KEY, JudgeClient, Reply, judge_process
from tests.faults.report import save
from tests.faults.test_t2_kill import REAL_WAIT, _skip_the_lease_waits
from tests.world import PHONE, World


async def until_healthy(http: httpx.AsyncClient, since: float) -> float:
    """Seconds from the start of the process to its first answer."""
    while True:
        with contextlib.suppress(httpx.TransportError):
            if (await http.get("/healthz")).status_code == 200:
                return time.monotonic() - since
        assert time.monotonic() - since < 40, "the process does not start"
        await asyncio.sleep(0.05)


async def until_started(judge: JudgeClient, awb: str, since: float) -> tuple[Reply, float]:
    """Seconds from the start of the process to the first chat a judge gets."""
    while (reply := await judge.start(awb)).status == 503:
        assert time.monotonic() - since < 60, "no chat after the start"
        await asyncio.sleep(0.1)
    return reply, time.monotonic() - since


async def test_t2_kill_between_the_booking_and_the_receipt(
    engine: AsyncEngine,
    database: URL,
    tmp_path: Path,
    record_property: Callable[[str, object], None],
) -> None:
    world = World.build(engine, SystemClock())
    world.tms.create_tenant(KEY)
    awb = world.tms.add_ndr(world.tms.tenants[KEY], "CUSTOMER_NOT_REACHABLE", "hi", "T", PHONE)[
        "awb"
    ]
    world.tms.faults.slow_seconds = 30
    log, seconds = tmp_path / "app.log", dict[str, float]()

    async with serve(world.app) as tms:
        began = time.monotonic()
        with judge_process(database, tms, log) as url:
            async with httpx.AsyncClient(base_url=url, timeout=60) as http:
                judge = JudgeClient(http, time.monotonic, {PHONE})
                seconds["first_start_healthz"] = await until_healthy(http, began)
                started, seconds["first_start_judge"] = await until_started(judge, awb, began)
                chat = started.conversation_id
                offer = await judge.say(chat, "kal shaam")
                assert offer.texts
                world.tms.faults.next("write", Fault.SLOW)
                turn = asyncio.create_task(judge.say(chat, "haan"))
                while not world.tms.bookings(awb):
                    assert not turn.done(), "the booking goes out inside this request"
                    await asyncio.sleep(0.01)
                killed = time.monotonic()
        # The process is gone. The judge sees a dropped connection, not an answer.
        dropped = (await asyncio.gather(turn, return_exceptions=True))[0]
        assert isinstance(dropped, httpx.TransportError), dropped
        assert await world.count(Message, Message.kind == "outcome") == 0
        if not REAL_WAIT:
            await _skip_the_lease_waits(engine)

        began = time.monotonic()
        with judge_process(database, tms, log) as url:
            async with httpx.AsyncClient(base_url=url, timeout=60) as http:
                judge = JudgeClient(http, time.monotonic, {PHONE})
                seconds["restart_healthz"] = await until_healthy(http, began)
                while (receipt := await judge.say(chat, "haan")).status == 503:
                    assert time.monotonic() - began < (150 if REAL_WAIT else 60), receipt.body
                    await asyncio.sleep(0.5)
                seconds["restart_receipt"] = time.monotonic() - began
                assert (await judge.say(chat, "haan")).texts == receipt.texts
                assert (await judge.start(awb)).texts == receipt.texts

    assert len(receipt.texts) == 1
    attempt = world.tms.tenants[KEY].shipments[awb].next_attempt
    assert attempt is not None
    assert str(int(attempt["date"][-2:])) in receipt.text
    record_property("bookings", world.tms.bookings(awb))
    record_property("duplicate_bookings", max(0, world.tms.bookings(awb) - 1))
    record_property("new_process_first_answer_seconds", round(seconds["restart_receipt"], 1))
    assert world.tms.bookings(awb) == 1
    assert world.traffic(awb).count("reattempt") == 1
    assert await world.count(Message, Message.kind == "outcome") == 1
    written = log.read_text(encoding="utf-8")
    for secret in (KEY, awb, PHONE, chat):
        assert secret not in written
    save(
        "eval_t2_kill",
        bookings=1,
        booking_requests=1,
        waited_for_leases=REAL_WAIT,
        seconds_dead=round(began - killed, 1),
        **{f"seconds_{name}": round(value, 2) for name, value in seconds.items()},
    )
