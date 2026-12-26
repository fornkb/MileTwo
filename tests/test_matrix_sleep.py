"""A host that sleeps, wakes and restarts: what is late, what is lost, what happens twice.

The times after a sleep are kept apart from the times of a host that is awake. The start of a
new Python process is not in them. tests/faults/test_eval_t2_kill.py measures that one.
"""

import asyncio
import statistics
import time
from collections import Counter
from collections.abc import Callable
from datetime import timedelta
from typing import Any
from uuid import UUID

import pytest
from sqlalchemy import select
from sqlalchemy.engine import URL
from sqlalchemy.ext.asyncio import AsyncEngine

from app.db.models import Case, Event, Message, TmsScan
from app.tms.types import Lane
from fake_tms.faults import Fault
from tests.conftest import FakeClock
from tests.desk_world import PILOT_KEY, DeskWorld
from tests.eval_world import december, names
from tests.test_api_demo import wake
from tests.test_api_sync import quiet
from tests.test_matrix_tenants import linked, of_visitor
from tests.world import World

type Record = Callable[[str, object], None]
ASLEEP = timedelta(minutes=130)
LOST = Fault.ERROR_BEFORE


# --- T10


async def test_t10_restarts_around_the_reminder_time(database: URL) -> None:
    """Restarts just before it is due and several times after. The customer's page counts."""
    async with DeskWorld.running(database) as desk:
        customer, _ = await of_visitor(desk, await desk.visitor())
        path = f"/api/chat/{customer.token}"

        async def shown() -> int:
            page = await (await desk.browser()).get(path, after=0)
            assert page.status == 200, page.body
            return len(page.body["messages"])

        async def later(seconds: float) -> None:
            """Time passes and the process of this moment does all that is due."""
            desk.clock.advance(seconds)
            await desk.app.state.worker.tick()
            wake(desk)
            await quiet(desk)

        assert await shown() == 1
        opened = await _opened_at(desk)
        await later((opened + timedelta(hours=1) - desk.clock.now()).total_seconds() - 30)
        await desk.restart()
        assert await shown() == 1, "not a second too early"
        await later(30)
        assert await shown() == 2, "the reminder is due"
        for _ in range(3):
            await desk.restart()
            await later(60)
            wake(desk)
        assert await shown() == 2, "exactly one reminder"


async def _opened_at(desk: DeskWorld) -> Any:
    async with desk.engine.connect() as connection:
        return await connection.scalar(
            select(Message.created_at).where(Message.kind == "opener").order_by(Message.created_at)
        )


# --- Awake and asleep, measured apart


async def test_the_first_answer_after_a_sleep_and_the_answers_before_it(
    database: URL, record_property: Record
) -> None:
    """Real seconds. Before the sleep one booking got lost, and one customer never replied."""
    async with DeskWorld.running(database, live=True, at=december(21)) as desk:
        awake: list[float] = []
        for number in range(8):  # a key of its own each, so nobody waits for a free call
            key = f"AWAKE_KEY_{number}"
            chat = (await desk.judge.start(desk.new_parcel(key), key)).conversation_id
            for words in ("kal shaam", "haan"):
                reply = await desk.judge.say(chat, words)
                assert reply.texts
                awake.append(reply.seconds)

        lost_awb = desk.new_parcel()
        lost_chat = await desk.offered(lost_awb)
        desk.tms.faults.next("read", None, *[LOST] * 40)
        desk.tms.faults.next("write", Fault.DROP_AFTER)
        assert (await desk.judge.say(lost_chat, "haan")).status == 503
        silent_awb = desk.new_parcel(PILOT_KEY, phone="9000000041")
        pilot = await desk.pilot()
        desk.tms.faults._queue.clear()
        started = await desk.services.agent.start(pilot, silent_awb)

        await desk._stack.aclose()  # the host ends the process, and later starts a new one
        desk.clock.advance(ASLEEP.total_seconds())
        woke = time.monotonic()
        await desk.restart()
        first = await desk.judge.say(lost_chat, "haan")
        while first.status == 503:
            assert time.monotonic() - woke < 30, first.body
            await asyncio.sleep(0.2)
            first = await desk.judge.say(lost_chat, "haan")
        first_answer = time.monotonic() - woke

        async def reminded() -> bool:
            return await desk.count(Message, Message.kind == "reminder") == 1

        async with asyncio.timeout(60):
            while not await reminded():
                await asyncio.sleep(0.1)
        caught_up = time.monotonic() - woke

        assert names(first.text, 22, "evening"), first.text
        assert desk.bookings(lost_awb) == 1
        assert desk.traffic(lost_awb).count("reattempt") == 1
        page = await linked(desk, started.conversation_id)
        view = await page.phone.get(f"/api/chat/{page.token}", after=0)
        assert len(view.body["messages"]) == 2, "the opener and one late reminder"
        async with desk.engine.connect() as connection:
            late = [
                event.data["late_seconds"]
                for event in await connection.execute(select(Event).where(Event.type == "job_late"))
                if event.data["kind"] == "reminder"
            ]
        assert len(late) == 1
        assert 65 * 60 <= late[0] <= 75 * 60, "the delay is on record"

    record_property("awake_answers", len(awake))
    record_property("awake_median_seconds", round(statistics.median(awake), 3))
    record_property("awake_slowest_seconds", round(max(awake), 3))
    record_property("after_sleep_first_answer_seconds", round(first_answer, 3))
    record_property("after_sleep_all_work_done_seconds", round(caught_up, 3))
    record_property("reminder_late_minutes", round(late[0] / 60))
    assert max(awake) < 15
    assert first_answer < 15


# --- The hourly sweep, Sync now and a lost webhook at one moment


@pytest.mark.parametrize("slept", [False, True], ids=["awake", "after-a-sleep"])
async def test_sweep_and_sync_at_the_same_moment_after_a_lost_webhook(
    engine: AsyncEngine, fake_clock: FakeClock, slept: bool, record_property: Record
) -> None:
    """500 open parcels, and one more that no webhook told us about.

    An awake host never needs the hourly sweep, because its steady walk is faster. After more
    than an hour of sleep the sweep is due at once, and somebody presses Sync now as well.
    """
    world = World.build(engine, fake_clock, seeded=500)
    tenant, leader = await world.tenant(), await world.lead()
    scanner, owner = world.services.scanner, world.tms.tenants["fake-key"]
    await scanner.ensure(tenant)

    async def scan() -> TmsScan:
        async with engine.connect() as connection:
            return (await connection.execute(select(TmsScan))).one()  # type: ignore[return-value]

    async def step() -> None:
        await fake_clock.sleep(await scanner.step(tenant, leader))

    while (await scan()).completed_passes < 2:
        await step()
    tail_due = (await scan()).tail_due_at
    while (await scan()).tail_due_at == tail_due:  # the worst moment: just after a look
        await step()

    owner.webhook_url = "https://hook.test/x"
    world.tms.faults.next("webhook", Fault.WEBHOOK_DROP)
    hidden = world.tms.add_ndr(owner, "ADDRESS_ISSUE", "en", "Test New", "9000000009")
    await world.tms.announce(owner, hidden)
    assert world.tms.deliveries == [], "the webhook is lost"
    created = fake_clock.now()
    fake_clock.advance(ASLEEP.total_seconds() if slept else 60)

    pressed, before, started = fake_clock.now(), len(world.tms.calls_log), await scan()
    assert started.completed_at is not None
    assert (pressed - started.completed_at >= timedelta(hours=1)) is slept, "the sweep is due"
    presses, _ = await asyncio.gather(
        asyncio.gather(*(scanner.sync_now(tenant.id) for _ in range(3))),
        scanner.step(tenant, leader),
    )
    assert [press.state for press in presses].count("cooldown") == 2, "one press counts"
    found = None
    while (await scan()).completed_passes == started.completed_passes:
        if found is None and await world.count(Case, Case.ndr_id == hidden["ndr_id"]):
            found = fake_clock.now()
        await step()
    assert found is not None

    calls, moments = world.tms.calls_log[before:], [call.at for call in world.tms.calls_log]
    busiest = max(sum(start <= at < start + 60 for at in moments) for start in moments)
    lag, since = (found - created).total_seconds(), (found - pressed).total_seconds()
    name = "after_sleep" if slept else "awake"
    record_property(f"{name}_sweep_and_sync_calls", len(calls))
    record_property(f"{name}_detection_lag_seconds", round(lag, 1))
    record_property(f"{name}_found_after_wake_or_press_seconds", round(since, 1))
    record_property("most_calls_in_60_seconds", busiest)

    assert await world.count(Case) == 501, "every parcel once"
    assert since <= 60
    assert len(calls) <= 11 + 3, "one walk over at most 11 pages and a look at the end"
    assert busiest <= 30
    assert {call.status for call in calls} == {200}


# --- A lease that ends while its owner is still busy


@pytest.mark.parametrize("arrives", ["before", "after"])
async def test_a_booking_whose_lease_ended_is_finished_by_one_process(
    world: World, fake_clock: FakeClock, arrives: str
) -> None:
    """The first process hangs in its request for minutes. The next one settles the write, and
    the old request reaches the TMS before or after that. Then the first process wakes up."""
    reached, go_on = asyncio.Event(), asyncio.Event()

    @world.app.middleware("http")
    async def hang(request: Any, call_next: Any) -> Any:
        if request.method == "POST" and not reached.is_set():
            early = await call_next(request) if arrives == "before" else None
            reached.set()
            await go_on.wait()
            return early or await call_next(request)
        return await call_next(request)

    chat = await world.open_chat(await world.tenant())
    write = await world.enqueue(chat, world.slot())
    first = asyncio.create_task(world.dispatch(write))
    await asyncio.wait_for(reached.wait(), 5)
    row = await world.write_row(write)
    assert row.state == "IN_FLIGHT"
    fake_clock.advance((row.lease_expires_at - fake_clock.now()).total_seconds() + 1)
    second = world.restarted()
    await second.services.reconciler.run_due(await second.lead())
    assert (await world.write_row(write)).state == "SUCCEEDED"
    receipt = await second.outcome(write)
    go_on.set()
    await asyncio.wait([first], timeout=10)
    assert first.done()

    requests = [call for call in world.tms.calls_log if call.path.endswith("/reattempt")]
    assert world.tms.bookings(chat.awb) == 1
    assert len({call.key for call in requests}) == 1
    assert len(requests) == (1 if arrives == "before" else 2)
    row = await world.write_row(write)
    assert row.state == "SUCCEEDED", "the late process changes nothing"
    assert await world.outcome(write) == receipt
    assert Counter(kind for kind, _ in await world.messages(chat))["outcome"] == 1


async def test_a_write_lease_that_still_runs_is_left_alone(world: World) -> None:
    hold, sent = asyncio.Event(), asyncio.Event()

    @world.app.middleware("http")
    async def hang(request: Any, call_next: Any) -> Any:
        if request.method == "POST":
            sent.set()
            await hold.wait()
        return await call_next(request)

    chat = await world.open_chat(await world.tenant())
    write = await world.enqueue(chat, world.slot())
    first = asyncio.create_task(world.dispatch(write))
    await asyncio.wait_for(sent.wait(), 5)
    second = world.restarted()
    assert await second.services.reconciler.run_due(await second.lead()) == 0
    hold.set()
    assert (await first).state == "SUCCEEDED"
    assert world.traffic(chat.awb) == ["read", "reattempt"]


async def test_the_history_of_a_case_reads_the_same_after_a_restart(database: URL) -> None:
    """The story is built from stored events, so a new process tells exactly the same one."""
    async with DeskWorld.running(database) as desk:
        pilot = await desk.pilot()
        awb = desk.new_parcel(PILOT_KEY, phone="9000000051", language="en")
        started = await desk.services.agent.start(pilot, awb)
        customer = await linked(desk, started.conversation_id)
        await customer.say("tomorrow evening")
        await customer.say("no, day after tomorrow in the morning")
        desk.tms.faults.next("write", LOST, Fault.DROP_AFTER)
        assert await customer.say("yes")
        async with desk.engine.connect() as connection:
            case_id: UUID = (await connection.execute(select(Case.id))).scalar_one()

        async def story() -> dict[str, Any]:
            staff = await desk.staff()
            reply = await staff.get(f"/api/desk/cases/{case_id}")
            assert reply.status == 200, reply.body
            return {name: value for name, value in reply.body.items() if name != "cursor"}

        before, calls = await story(), len(desk.tms.calls_log)
        for _ in range(2):
            await desk.restart()
            assert await story() == before
        assert len(desk.tms.calls_log) == calls, "a look at the history asks nobody"
        tries = [entry for entry in before["timeline"] if entry["kind"] == "tms_attempt"]
        posts = [name for name in desk.traffic(awb) if name == "reattempt"]
        assert len(tries) >= len(posts) == 2, "each request to the TMS is in the story"
        assert [entry["kind"] for entry in before["timeline"]].count("proposal") == 2
        assert desk.booked(awb, PILOT_KEY) == ("2026-12-23", "morning")

        await desk.tms.fail_again(awb, at=desk.clock.now() + timedelta(days=2))
        desk.clock.advance(timedelta(days=2, hours=1).total_seconds())
        await desk.services.hints.read_parcel(pilot.id, awb, lane=Lane.START, by="direct")
        await desk.restart()
        again = await story()
        old = [entry for entry in before["timeline"] if entry["kind"] == "tms_attempt"]
        assert [entry for entry in again["timeline"] if entry["kind"] == "tms_attempt"] == old
