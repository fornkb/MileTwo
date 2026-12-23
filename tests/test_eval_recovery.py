"""A confirmed booking when the TMS, the network, the database or our process fails."""

import asyncio
import contextlib
import itertools
from collections.abc import AsyncIterator
from dataclasses import dataclass

import pytest
from sqlalchemy import select
from sqlalchemy.engine import URL

from app.db.models import Message, Outbox
from fake_tms.faults import Fault
from tests.eval_world import BUDGET, JudgeWorld, names
from tests.flaky_proxy import FlakyProxy

LOST = Fault.ERROR_BEFORE


@pytest.fixture
async def world(database: URL) -> AsyncIterator[JudgeWorld]:
    """Monday 21 Dec 2026, 10:00 IST, simulated time."""
    async with JudgeWorld.running(database) as running:
        yield running


@dataclass(frozen=True, slots=True)
class Trouble:
    writes: tuple[Fault | None, ...] = ()
    reads: tuple[Fault | None, ...] = ()
    calls: tuple[str, ...] | None = None  # the exact order, where the contract fixes it
    posts: int = 1


SENT, READ = "reattempt", "read"
SAVED_ONCE = (READ, SENT, READ)
TROUBLES = {
    "none": Trouble(calls=(READ, SENT)),
    "drop_after": Trouble((Fault.DROP_AFTER,), calls=SAVED_ONCE),
    "error_after": Trouble((Fault.ERROR_AFTER,), calls=SAVED_ONCE),
    "slow": Trouble((Fault.SLOW,), calls=SAVED_ONCE),
    "drop_after_and_reads_fail": Trouble(
        (Fault.DROP_AFTER,), (None, LOST, LOST), (READ, SENT, READ, READ, READ)
    ),
    "first_read_fails": Trouble(reads=(LOST,), calls=(READ, READ, SENT)),
    "error_before": Trouble((LOST,), posts=2),
    "error_before_twice": Trouble((LOST, LOST), posts=3),
    "unreachable": Trouble((Fault.UNREACHABLE,), posts=2),
    "short_429": Trouble((Fault.RATE_LIMIT,), posts=2),
    "failed_then_saved_and_lost": Trouble((LOST, Fault.DROP_AFTER), posts=2),
}


@pytest.mark.parametrize("trouble", TROUBLES.values(), ids=TROUBLES.keys())
async def test_a_write_that_can_be_settled_in_time_is_settled_in_the_same_request(
    world: JudgeWorld, trouble: Trouble
) -> None:
    awb = world.new_parcel()
    conversation_id = await world.offered(awb)
    world.tms.faults.next("write", *trouble.writes)
    world.tms.faults.next("read", *trouble.reads)
    receipt = await world.judge.say(conversation_id, "haan")
    assert names(receipt.text, 22, "evening"), receipt.text
    assert receipt.seconds <= BUDGET

    order = world.traffic(awb)
    if trouble.calls is not None:
        assert tuple(order) == trouble.calls
    assert order.count(SENT) == trouble.posts
    assert order[0] == READ, "the state before the write is what a later read is compared with"
    if LOST in trouble.writes:
        assert (SENT, SENT) not in itertools.pairwise(order), "never a blind resend"
    assert len(set(world.keys(awb))) == 1
    assert None not in world.keys(awb)
    assert world.bookings(awb) == 1
    assert world.booked(awb) == ("2026-12-22", "evening")

    # The HTTP reply was lost on the way to the judge, who sends the same words again.
    again = await world.judge.say(conversation_id, "haan")
    assert again.texts == receipt.texts
    assert world.traffic(awb).count(SENT) == trouble.posts
    assert await world.count(Message, Message.kind == "outcome") == 1


async def test_a_success_reply_nobody_can_read_is_checked_and_not_believed(
    world: JudgeWorld,
) -> None:
    awb = world.new_parcel()
    conversation_id = await world.offered(awb)
    world.meddle("reattempt", saves=True, answer=(200, {"ok": True}))
    assert names((await world.judge.say(conversation_id, "haan")).text, 22, "evening")
    assert world.traffic(awb) == [READ, SENT, READ]


async def test_a_receipt_for_another_slot_is_not_a_success(world: JudgeWorld) -> None:
    """A reused key replays an old answer with status 200 (E3)."""
    awb = world.new_parcel()
    conversation_id = await world.offered(awb)
    old = world.parcel(awb).result() | {
        "status": "REATTEMPT_SCHEDULED",
        "next_attempt": {"date": "2026-12-24", "slot": "morning"},
    }
    world.meddle("reattempt", saves=False, answer=(200, old))
    reply = await world.judge.say(conversation_id, "haan")
    assert reply.status in (200, 503)
    assert await world.state(conversation_id) != "RESOLVED"
    if reply.status == 200:
        assert not any(names(words, 22, "evening") for words in reply.texts), reply.texts
        assert not any(names(words, 24, "morning") for words in reply.texts), reply.texts
    assert await world.count(Outbox, Outbox.state == "SUCCEEDED") == 0
    assert len(set(world.keys(awb))) == 1
    await world.judge.say(conversation_id, "haan")
    assert len(set(world.keys(awb))) == 1, "a second key could book a second time"


async def test_a_long_429_is_respected(world: JudgeWorld) -> None:
    awb = world.new_parcel()
    conversation_id = await world.offered(awb)
    world.tms.faults.retry_after = 120
    world.tms.faults.next("write", Fault.RATE_LIMIT)
    started = world.clock.monotonic()
    reply = await world.judge.say(conversation_id, "haan")
    assert (reply.status, reply.seconds <= BUDGET) == (503, True)
    calls = len(world.tms.calls_log)

    world.clock.advance(30)
    assert (await world.judge.say(conversation_id, "haan")).status == 503
    assert world.clock.monotonic() - started < 120
    assert len(world.tms.calls_log) == calls, "not one call during the cooldown"

    world.clock.advance(120)
    receipt = await world.say_until_known(conversation_id, "haan")
    assert names(receipt.text, 22, "evening"), receipt.text
    assert world.bookings(awb) == 1
    assert len(world.keys(awb)) == 2
    assert len(set(world.keys(awb))) == 1


@pytest.mark.parametrize("found_by", ["judge", "worker"])
@pytest.mark.parametrize("saved", [True, False], ids=["saved", "not-saved"])
async def test_an_outage_ends_in_503_and_then_in_one_booking(
    world: JudgeWorld, saved: bool, found_by: str
) -> None:
    awb = world.new_parcel()
    conversation_id = await world.offered(awb)
    faults = world.tms.faults
    faults.next("read", None, *[LOST] * 40)
    faults.next("write", Fault.DROP_AFTER if saved else LOST, *[LOST] * 40)
    for _ in range(2):
        reply = await world.judge.say(conversation_id, "haan")
        assert reply.status == 503, reply.body
        assert reply.seconds <= BUDGET
    assert await world.state(conversation_id) == "WRITING"
    assert await world.count(Message, Message.kind == "outcome") == 0
    posts = len(world.keys(awb))
    assert posts == 1, "without a read in between nothing may be sent again"

    faults._queue.clear()
    if found_by == "worker":

        async def settled() -> bool:
            return await world.state(conversation_id) == "RESOLVED"

        await world.until(settled, "the worker finishes it alone")
        posts_by_worker = len(world.keys(awb))
    receipt = await world.say_until_known(conversation_id, "haan")
    assert names(receipt.text, 22, "evening"), receipt.text
    if found_by == "worker":
        assert len(world.keys(awb)) == posts_by_worker
    assert len(world.keys(awb)) == (1 if saved else 2)
    assert len(set(world.keys(awb))) == 1
    assert await world.count(Message, Message.kind == "outcome") == 1


async def test_another_message_while_the_effect_is_unknown_joins_the_same_write(
    world: JudgeWorld,
) -> None:
    awb = world.new_parcel()
    conversation_id = await world.offered(awb)
    world.tms.faults.next("read", None, *[LOST] * 40)
    world.tms.faults.next("write", Fault.DROP_AFTER)
    assert (await world.judge.say(conversation_id, "haan")).status == 503
    world.tms.faults._queue.clear()
    receipt = await world.say_until_known(conversation_id, "ho gaya kya?")
    assert any(names(words, 22, "evening") for words in receipt.texts), receipt.texts
    assert len(world.keys(awb)) == 1


@pytest.mark.parametrize("fault", [None, Fault.DROP_AFTER], ids=["healthy", "reply-lost"])
async def test_five_yes_at_the_same_time_book_once(database: URL, fault: Fault | None) -> None:
    async with JudgeWorld.running(database, live=True) as world:
        awb = world.new_parcel()
        conversation_id = await world.offered(awb)
        world.tms.faults.next("write", fault)
        replies = await asyncio.gather(
            *(world.judge.say(conversation_id, "haan") for _ in range(5))
        )
        assert {reply.status for reply in replies} == {200}
        assert len({reply.text for reply in replies}) == 1
        assert names(replies[0].text, 22, "evening"), replies[0].text
        assert len(world.keys(awb)) == 1
        assert await world.count(Outbox) == 1
        assert await world.count(Message, Message.kind == "outcome") == 1


async def test_turns_are_handled_in_the_order_they_arrive(database: URL) -> None:
    async with JudgeWorld.running(database, live=True) as world:
        awb = world.new_parcel()
        conversation_id = await world.offered(awb)
        hold = world.meddle("reattempt", hold=True)
        turns = []
        for words in ("haan", "ok", "parso subah kar do"):
            turns.append(asyncio.create_task(world.judge.say(conversation_id, words)))
            await asyncio.wait_for(hold.arrived.wait(), 5)
            await asyncio.sleep(0.1)  # this one is in the queue before the next one is sent
        assert not any(turn.done() for turn in turns), "later turns wait for the first"
        hold.release.set()
        receipt, again, change = await asyncio.gather(*turns)
        assert names(receipt.text, 22, "evening"), receipt.text
        assert again.texts == receipt.texts
        assert change.texts
        assert change.texts != receipt.texts
        assert await world.state(conversation_id) == "NEEDS_HUMAN"
        assert len(world.keys(awb)) == 1
        async with world.engine.connect() as connection:
            rows = await connection.execute(
                select(Message.display_text).where(Message.kind == "inbound").order_by(Message.seq)
            )
            assert list(rows.scalars()) == ["kal shaam", "haan", "ok", "parso subah kar do"]


@pytest.mark.parametrize("saved", [True, False], ids=["saved", "not-saved"])
async def test_a_restart_between_the_request_and_the_receipt(
    world: JudgeWorld, saved: bool
) -> None:
    awb = world.new_parcel()
    conversation_id = await world.offered(awb)
    hold = world.meddle("reattempt", saves=saved, hold=True)
    turn = asyncio.create_task(world.judge.say(conversation_id, "haan"))
    await asyncio.wait_for(hold.arrived.wait(), 5)
    turn.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await turn
    assert world.bookings(awb) == int(saved)
    await world.restart()
    hold.release.set()

    receipt = await world.say_until_known(conversation_id, "haan")
    assert names(receipt.text, 22, "evening"), receipt.text
    assert world.bookings(awb) == 1
    assert len(world.keys(awb)) == (1 if saved else 2)
    assert len(set(world.keys(awb))) == 1
    assert (await world.judge.start(awb)).texts == receipt.texts


async def test_a_new_process_without_ai_continues_the_chat(database: URL) -> None:
    async with JudgeWorld.running(database, ai_enabled=False) as world:
        awb = world.new_parcel()
        started = await world.judge.start(awb)
        await world.restart()
        assert (await world.judge.start(awb)).body == started.body
        offer = await world.judge.say(started.conversation_id, "kal shaam")
        assert names(offer.text, 22, "evening"), offer.text
        await world.restart()
        receipt = await world.judge.say(started.conversation_id, "haan")
        assert names(receipt.text, 22, "evening"), receipt.text
        assert world.traffic(awb).count(SENT) == 1


async def test_dead_database_connections_do_not_cost_a_turn(
    database: URL, proxy: FlakyProxy
) -> None:
    async with JudgeWorld.running(database, app_database=proxy.url) as world:
        awb = world.new_parcel()
        conversation_id = await world.offered(awb)
        proxy.cut()
        proxy.restore()
        receipt = await world.judge.say(conversation_id, "haan")
        assert names(receipt.text, 22, "evening"), receipt.text
        proxy.cut()
        proxy.restore()
        assert (await world.judge.start(awb)).texts == receipt.texts
        assert len(world.keys(awb)) == 1
