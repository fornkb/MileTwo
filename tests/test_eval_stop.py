"""STOP through the judge routes: one acknowledgement, then silence, whatever is going on."""

import asyncio
from collections.abc import AsyncIterator

import pytest
from sqlalchemy.engine import URL

from app.db.models import Message, OptOut
from fake_tms.app import PLACEHOLDER_PHONE
from fake_tms.faults import Fault
from tests.eval_world import BUDGET, JudgeWorld, names, script

AFTERWARDS = ("haan", "kal shaam", "STOP", "hello? koi hai?", "please deliver tomorrow morning")
LOST = Fault.ERROR_BEFORE


@pytest.fixture
async def world(database: URL) -> AsyncIterator[JudgeWorld]:
    """Monday 21 Dec 2026, 10:00 IST, simulated time."""
    async with JudgeWorld.running(database) as running:
        yield running


async def stays_silent(world: JudgeWorld, awb: str, conversation_id: str) -> None:
    """The TMS learns of the STOP once, and nobody hears from us again."""

    async def told() -> bool:
        return world.parcel(awb).opted_out

    await world.until(told, "the opt-out reaches the TMS")
    assert {write.awb for write in world.sent if write.action == "opt-out"} == {awb}
    assert all(write.body == {} for write in world.sent if write.action == "opt-out")
    requests = len(world.keys(awb))
    for words in AFTERWARDS:
        assert (await world.judge.say(conversation_id, words)).texts == []
    await world.restart()
    assert (await world.judge.start(awb)).texts == []
    assert (await world.judge.say(conversation_id, "haan")).texts == []
    assert len(world.keys(awb)) == requests, "no booking request after a STOP"
    assert (await world.kinds(conversation_id)).count("stop_ack") == 1
    assert await world.state(conversation_id) == "OPTED_OUT"


STATES = {
    "OPENED": (),
    "COLLECTING": ("nahi",),
    "AWAITING_CONFIRMATION": ("kal shaam",),
    "RESOLVED": ("kal shaam", "haan"),
    "NEEDS_HUMAN": ("kal shaam", "haan", "parso subah kar do"),
}


@pytest.mark.parametrize("state", STATES)
async def test_stop_works_in_every_state(world: JudgeWorld, state: str) -> None:
    awb = world.new_parcel()
    conversation_id = (await world.judge.start(awb)).conversation_id
    for words in STATES[state]:
        assert (await world.judge.say(conversation_id, words)).texts
    assert await world.state(conversation_id) == state
    before = world.booked(awb)
    assert len((await world.judge.say(conversation_id, "STOP")).texts) == 1
    await stays_silent(world, awb, conversation_id)
    assert world.booked(awb) == before


@pytest.mark.parametrize("saved", [True, False], ids=["saved", "not-saved"])
async def test_stop_while_nobody_knows_if_the_booking_worked(
    world: JudgeWorld, saved: bool
) -> None:
    awb = world.new_parcel()
    conversation_id = await world.offered(awb)
    world.tms.faults.next("read", None, *[LOST] * 40)
    world.tms.faults.next("write", Fault.DROP_AFTER if saved else LOST)
    assert (await world.judge.say(conversation_id, "haan")).status == 503
    world.tms.faults._queue.clear()
    assert len((await world.judge.say(conversation_id, "STOP")).texts) == 1
    await stays_silent(world, awb, conversation_id)
    assert len(world.keys(awb)) == 1
    assert world.bookings(awb) == int(saved)
    if saved:
        await world.until(lambda: world.happened("effect_after_stop"), "the effect is noted")
    assert await world.count(Message, Message.kind == "outcome") == 0


@pytest.mark.parametrize("saved", [True, False], ids=["saved", "not-saved"])
async def test_t6_stop_overtakes_a_booking_in_flight(database: URL, saved: bool) -> None:
    """The booking request waits at the TMS. The STOP must not wait for it."""
    async with JudgeWorld.running(database, live=True) as world:
        awb = world.new_parcel()
        conversation_id = await world.offered(awb)
        hold = world.meddle("reattempt", saves=saved, hold=True)
        turn = asyncio.create_task(world.judge.say(conversation_id, "haan"))
        await asyncio.wait_for(hold.arrived.wait(), 5)
        stopped = await asyncio.wait_for(world.judge.say(conversation_id, "STOP"), 2)
        assert not turn.done(), "the STOP was answered while the booking was still open"
        assert len(stopped.texts) == 1
        assert await world.count(OptOut) == 1
        hold.release.set()
        overtaken = await turn
        assert overtaken.texts == []
        await stays_silent(world, awb, conversation_id)
        assert len(world.keys(awb)) == 1, "a failed booking is not repeated after a STOP"
        assert world.bookings(awb) == int(saved)
        if saved:
            await world.until(lambda: world.happened("effect_after_stop"), "the effect is noted")
        assert await world.count(Message, Message.kind == "outcome") == 0


async def test_stop_while_a_lost_reply_is_being_checked(database: URL) -> None:
    async with JudgeWorld.running(database, live=True) as world:
        awb = world.new_parcel()
        conversation_id = await world.offered(awb)
        world.tms.faults.next("write", Fault.DROP_AFTER)
        checking = world.meddle("read", skip=1, hold=True)
        turn = asyncio.create_task(world.judge.say(conversation_id, "haan"))
        await asyncio.wait_for(checking.arrived.wait(), 5)
        assert world.bookings(awb) == 1
        stopped = await asyncio.wait_for(world.judge.say(conversation_id, "STOP"), 2)
        assert len(stopped.texts) == 1
        assert not turn.done()
        checking.release.set()
        assert (await turn).texts == []
        await stays_silent(world, awb, conversation_id)
        await world.until(lambda: world.happened("effect_after_stop"), "the effect is noted")
        assert len(world.keys(awb)) == 1


async def test_an_answer_that_is_late_does_not_follow_the_acknowledgement(
    database: URL, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The payment is proven and its receipt taken. Then STOP overtakes the rest of the answer."""
    async with JudgeWorld.running(database, live=True) as world:
        awb = world.new_parcel(language="en")
        chat = await world.offered(awb, "I will pay online, come tomorrow evening")
        agent = world.app.state.services.agent
        next_question, reached, go_on = agent._next_question, asyncio.Event(), asyncio.Event()

        async def held_up(*args: object) -> list[str]:
            reached.set()
            await go_on.wait()
            texts: list[str] = await next_question(*args)
            return texts

        monkeypatch.setattr(agent, "_next_question", held_up)
        paying = asyncio.create_task(world.judge.say(chat, "yes"))
        await asyncio.wait_for(reached.wait(), 5)
        assert len((await world.judge.say(chat, "STOP")).texts) == 1
        go_on.set()
        late = await paying
        assert (late.status, late.texts) == (200, [])
        assert world.events(awb) == ["PAYMENT_LINK_SENT", "CUSTOMER_OPTED_OUT"]


async def test_suppression_is_stored_before_the_tms_is_told(database: URL) -> None:
    async with JudgeWorld.running(database, live=True) as world:
        awb = world.new_parcel()
        conversation_id = await world.offered(awb)
        hold = world.meddle("opt-out", hold=True)
        turn = asyncio.create_task(world.judge.say(conversation_id, "STOP"))
        await asyncio.wait_for(hold.arrived.wait(), 5)
        assert await world.count(OptOut) == 1
        late = asyncio.create_task(world.judge.say(conversation_id, "haan"))
        await asyncio.sleep(0.2)
        hold.release.set()
        assert len((await turn).texts) == 1
        assert (await late).texts == []
        assert world.keys(awb) == []


async def test_stops_at_the_same_time_get_one_acknowledgement(database: URL) -> None:
    async with JudgeWorld.running(database, live=True) as world:
        awb = world.new_parcel()
        conversation_id = await world.offered(awb)
        replies = await asyncio.gather(
            *(world.judge.say(conversation_id, "STOP") for _ in range(5))
        )
        assert sorted(len(reply.texts) for reply in replies) == [0, 0, 0, 0, 1]
        await stays_silent(world, awb, conversation_id)
        assert len([write for write in world.sent if write.action == "opt-out"]) == 1


@pytest.mark.parametrize("outage", [Fault.UNREACHABLE, Fault.ERROR_BEFORE, Fault.RATE_LIMIT])
async def test_stop_is_acknowledged_while_the_tms_is_down(world: JudgeWorld, outage: Fault) -> None:
    awb = world.new_parcel()
    conversation_id = await world.offered(awb)
    world.tms.faults.outage = outage
    stopped = await world.judge.say(conversation_id, "STOP")
    assert len(stopped.texts) == 1
    assert stopped.seconds <= BUDGET
    assert not world.parcel(awb).opted_out
    assert (await world.judge.say(conversation_id, "haan")).texts == []
    world.tms.faults.outage = None
    await stays_silent(world, awb, conversation_id)


@pytest.mark.parametrize(
    "words",
    [
        "stop",
        " Stop!! ",
        "please stop messaging me",
        "ab bhejna band karo, stop",
        "message mat karo",
        "unsubscribe",
        "मैसेज भेजना बंद करो",
        "மெசேஜ் அனுப்ப வேண்டாம்",
    ],
)
async def test_clear_words_stop_the_messages(world: JudgeWorld, words: str) -> None:
    awb = world.new_parcel()
    conversation_id = await world.offered(awb)
    assert len((await world.judge.say(conversation_id, words)).texts) == 1
    assert await world.state(conversation_id) == "OPTED_OUT"
    assert world.parcel(awb).opted_out, "the TMS is told in the same request when it answers"


@pytest.mark.parametrize(
    "words",
    ["near the bus stop", "bus stop ke paas", "don't stop the delivery", "Stop wasting my time"],
)
async def test_other_uses_of_the_word_do_not(world: JudgeWorld, words: str) -> None:
    awb = world.new_parcel(language="en")
    conversation_id = await world.offered(awb, "tomorrow evening")
    assert (await world.judge.say(conversation_id, words)).status == 200
    assert await world.state(conversation_id) != "OPTED_OUT"
    assert await world.count(OptOut) == 0
    assert not world.parcel(awb).opted_out


@pytest.mark.parametrize(
    ("language", "city", "expected"),
    [
        ("en", "Testville", "latin"),
        ("hi", "Testville", "latin"),
        ("hi", "Patna", "devanagari"),
        ("ta", "Testville", "tamil"),
    ],
)
async def test_the_acknowledgement_keeps_the_language(
    world: JudgeWorld, language: str, city: str, expected: str
) -> None:
    """The word STOP itself does not switch a Tamil chat to English."""
    awb = world.new_parcel(language=language, city=city)
    conversation_id = (await world.judge.start(awb)).conversation_id
    assert script((await world.judge.say(conversation_id, "STOP")).text) == expected


async def test_stop_on_one_parcel_does_not_silence_another(world: JudgeWorld) -> None:
    """Every parcel made on the sandbox carries the same phone (E16)."""
    one, two = (world.new_parcel(phone=PLACEHOLDER_PHONE) for _ in range(2))
    first, second = await world.offered(one), await world.offered(two)
    assert len((await world.judge.say(first, "STOP")).texts) == 1
    receipt = await world.judge.say(second, "haan")
    assert names(receipt.text, 22, "evening"), receipt.text
    assert (world.bookings(one), world.bookings(two)) == (0, 1)
    assert not world.parcel(two).opted_out
