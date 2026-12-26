"""The judge's 15 seconds with a real clock, a real process and real sockets on both sides."""

import asyncio
import time
from collections.abc import Callable
from pathlib import Path

import httpx
import pytest
from sqlalchemy.engine import URL
from sqlalchemy.ext.asyncio import AsyncEngine

from app.clock import SystemClock
from app.db.models import Message
from fake_tms.faults import Fault
from fake_tms.transport import serve
from tests.eval_world import BUDGET, KEY, JudgeClient, judge_process
from tests.faults.report import save
from tests.faults.test_eval_t2_kill import until_healthy, until_started
from tests.world import PHONE, World


@pytest.mark.parametrize("trouble", ["none", "drop_after", "all_slow", "outage"])
async def test_a_receipt_or_an_honest_503_in_real_time(
    engine: AsyncEngine,
    database: URL,
    tmp_path: Path,
    trouble: str,
    record_property: Callable[[str, object], None],
) -> None:
    world = World.build(engine, SystemClock())
    world.tms.create_tenant(KEY)
    owner, faults = world.tms.tenants[KEY], world.tms.faults
    awb = world.tms.add_ndr(owner, "CUSTOMER_NOT_REACHABLE", "hi", "T", PHONE)["awb"]
    async with serve(world.app) as tms:
        began = time.monotonic()
        with judge_process(database, tms, tmp_path / "app.log") as url:
            async with httpx.AsyncClient(base_url=url, timeout=60) as http:
                judge = JudgeClient(http, time.monotonic, {PHONE})
                await until_healthy(http, began)
                chat = (await until_started(judge, awb, began))[0].conversation_id
                assert (await judge.say(chat, "kal shaam")).texts
                match trouble:
                    case "drop_after":
                        faults.next("write", Fault.DROP_AFTER)
                    case "all_slow":  # each reply takes 10 s, and our client waits 3 s at most
                        faults.next("read", None, *[Fault.SLOW] * 20)
                        faults.next("write", *[Fault.SLOW] * 20)
                    case "outage":
                        faults.outage = Fault.UNREACHABLE
                world.tms.calls_log.clear()
                reply = await judge.say(chat, "haan")
                calls = world.traffic(awb)
                record_property("longest_answer_seconds", round(reply.seconds, 2))
                assert reply.seconds <= BUDGET + 0.5

                recovered = 0.0
                if trouble in ("none", "drop_after"):
                    assert len(reply.texts) == 1
                    assert calls.count("reattempt") == 1
                    receipt = reply
                else:
                    assert reply.status == 503
                    assert await world.count(Message, Message.kind == "outcome") == 0
                    faults.outage = None
                    faults._queue.clear()
                    back = time.monotonic()
                    while (receipt := await judge.say(chat, "haan")).status == 503:
                        assert time.monotonic() - back < 90, "the TMS works again"
                        await asyncio.sleep(1)
                    recovered = time.monotonic() - back
                assert (await judge.say(chat, "haan")).texts == receipt.texts

    record_property("duplicate_bookings", max(0, world.tms.bookings(awb) - 1))
    assert world.tms.bookings(awb) == 1
    keys = {call.key for call in world.tms.calls_log if call.path.endswith("/reattempt")}
    assert len(keys) == 1
    assert None not in keys
    if trouble == "all_slow":
        assert world.traffic(awb).count("reattempt") == 1, "the first request had worked"
    assert await world.count(Message, Message.kind == "outcome") == 1
    save(
        f"eval_real_time_{trouble}",
        seconds=round(reply.seconds, 2),
        budget_seconds=BUDGET,
        status=reply.status,
        retry_after=reply.retry_after,
        calls=calls,
        bookings=1,
        seconds_to_receipt_after_recovery=round(recovered, 1),
    )
