"""Customers who write too fast, change their mind while we work, or keep asking."""

import asyncio
from collections.abc import AsyncIterator
from copy import deepcopy
from typing import Any

import pytest
from sqlalchemy import select
from sqlalchemy.engine import URL

from app.agent.records import speak
from app.db.models import Message, Outbox, Tenant, TmsCredential
from fake_tms.faults import Fault
from tests.eval_world import JudgeWorld, names

LOST = Fault.ERROR_BEFORE


@pytest.fixture
async def world(database: URL) -> AsyncIterator[JudgeWorld]:
    """Monday 21 Dec 2026, 10:00 IST, simulated time."""
    async with JudgeWorld.running(database) as running:
        yield running


async def in_order(world: JudgeWorld, conversation_id: str, *texts: str) -> list[list[str]]:
    """All sent before the first one is answered, as an impatient customer does."""
    turns = []
    for words in texts:
        turns.append(asyncio.create_task(world.judge.say(conversation_id, words)))
        await asyncio.sleep(0.01)
    return [reply.texts for reply in await asyncio.gather(*turns)]


@pytest.mark.parametrize("request_", ["kal shaam", "nahi, parso subah"])
async def test_a_yes_sent_before_the_offer_was_shown_books_nothing(
    database: URL, request_: str
) -> None:
    async with JudgeWorld.running(database, live=True) as world:
        awb = world.new_parcel()
        conversation_id = (await world.judge.start(awb)).conversation_id
        if request_.startswith("nahi"):
            await world.judge.say(conversation_id, "kal shaam")
        offer, early = await in_order(world, conversation_id, request_, "haan")
        assert world.booked(awb) is None
        assert early, "the offer is shown again"
        assert await world.count(Outbox) == 0
        assert (await world.judge.say(conversation_id, "haan")).texts
        day, slot = (22, "evening") if request_ == "kal shaam" else (23, "morning")
        assert names(offer[0], day, slot)
        assert names(early[0], day, slot)
        assert world.booked(awb) == (f"2026-12-{day}", slot)


async def test_a_double_yes_does_not_confirm_the_replacement_of_an_old_offer(
    database: URL,
) -> None:
    async with JudgeWorld.running(database, live=True) as world:
        awb = world.new_parcel()
        conversation_id = await world.offered(awb, "aaj shaam")
        world.clock.advance(10.5 * 3600)  # 20:30, too late for tonight
        await in_order(world, conversation_id, "haan", "haan")
        assert world.booked(awb) is None
        await world.judge.say(conversation_id, "haan")
        assert world.booked(awb) == ("2026-12-22", "evening")


@pytest.mark.parametrize(
    ("words", "then", "booked"),
    [
        ("nahi", "subah", ("2026-12-22", "morning")),
        ("nahi, parso subah", None, ("2026-12-23", "morning")),
        ("haan lekin subah", None, ("2026-12-22", "morning")),
        ("haan kal shaam 7 baje ke baad", None, ("2026-12-22", "evening")),
        ("haan kal shaam, call kar lena", None, ("2026-12-22", "evening")),
        ("nahi mat aana, thanks", "parso subah", ("2026-12-23", "morning")),
        ("don't cancel", None, ("2026-12-22", "evening")),
        ("no reply?", None, ("2026-12-22", "evening")),
    ],
)
async def test_a_change_takes_back_a_booking_that_was_never_sent(
    world: JudgeWorld, words: str, then: str | None, booked: tuple[str, str]
) -> None:
    awb = world.new_parcel()
    conversation_id = await world.offered(awb)
    world.tms.faults.retry_after = 60
    world.tms.faults.next("read", Fault.RATE_LIMIT)
    assert (await world.judge.say(conversation_id, "haan")).status == 503
    assert await world.state(conversation_id) == "WRITING"

    assert len((await world.judge.say(conversation_id, words)).texts) == 1
    assert await world.count(Message, Message.kind == "outcome") == 0, "no news of a dead write"
    world.clock.advance(300)
    await world.work()
    assert world.keys(awb) == [], "neither we nor the worker may send it now"
    if then is not None:
        assert (await world.judge.say(conversation_id, then)).texts
    assert (await world.say_until_known(conversation_id, "haan")).texts
    assert world.booked(awb) == booked
    assert world.bookings(awb) == 1


@pytest.mark.parametrize(
    "words", ["haan", "haan kal shaam", "kal shaam", "hello?", "kal shaam hi, subah nahi"]
)
async def test_a_message_that_changes_nothing_joins_the_unsent_booking(
    world: JudgeWorld, words: str
) -> None:
    awb = world.new_parcel()
    conversation_id = await world.offered(awb)
    world.tms.faults.next("read", *[LOST] * 40)
    assert (await world.judge.say(conversation_id, "haan")).status == 503
    world.tms.faults._queue.clear()
    receipt = await world.say_until_known(conversation_id, words)
    assert names(receipt.text, 22, "evening"), "one receipt, not two"
    assert world.bookings(awb) == 1


@pytest.mark.parametrize("words", ["nahi mat aana", "nahi, parso subah"])
async def test_the_worker_cannot_send_again_between_a_no_and_our_answer(
    world: JudgeWorld, monkeypatch: pytest.MonkeyPatch, words: str
) -> None:
    """The refusal is stored, the answer is not worked out yet, and the worker's turn comes."""
    awb = world.new_parcel()
    conversation_id = await world.offered(awb)
    world.tms.faults.next("read", None, *[LOST] * 40)
    world.tms.faults.next("write", LOST)
    assert (await world.judge.say(conversation_id, "haan")).status == 503
    world.tms.faults._queue.clear()

    store, passes = world.app.state.services.agent._store, 0
    look = store.look

    async def after_the_worker(turn: Any) -> Any:
        nonlocal passes
        while passes < 3:
            passes += 1
            await world.work()
        return await look(turn)

    monkeypatch.setattr(store, "look", after_the_worker)
    reply = await world.say_until_known(conversation_id, words)
    assert passes == 3
    assert len(world.keys(awb)) == 1, "only the request that got lost"
    assert world.bookings(awb) == 0
    assert len(reply.texts) == 2, "that we could not confirm it, and that a person has the rest"
    assert await world.state(conversation_id) == "NEEDS_HUMAN"


async def test_a_no_cannot_take_back_a_booking_that_may_have_landed(world: JudgeWorld) -> None:
    awb = world.new_parcel()
    conversation_id = await world.offered(awb)
    world.tms.faults.next("read", None, *[LOST] * 40)
    world.tms.faults.next("write", Fault.DROP_AFTER)
    assert (await world.judge.say(conversation_id, "haan")).status == 503
    assert (await world.judge.say(conversation_id, "nahi, parso subah")).status == 503
    world.tms.faults._queue.clear()
    reply = await world.say_until_known(conversation_id, "nahi, parso subah")
    assert len(reply.texts) == 2, "what is booked, and that the desk has the change"
    assert names(reply.texts[0], 22, "evening")
    assert await world.state(conversation_id) == "NEEDS_HUMAN"
    assert world.bookings(awb) == 1
    assert len(world.keys(awb)) == 1


async def results_told(world: JudgeWorld) -> list[str]:
    async with world.engine.connect() as connection:
        query = select(Message.template).where(
            Message.kind == "outcome", Message.delivery_state == "delivered"
        )
        return [str(template) for template in (await connection.execute(query)).scalars()]


@pytest.mark.parametrize("words", ["nahi mat aana", "nahi, parso subah"])
async def test_a_refused_booking_that_got_lost_goes_to_a_person(
    world: JudgeWorld, words: str
) -> None:
    """It did not land here, but no read can prove that. So nothing else is booked either."""
    awb = world.new_parcel()
    conversation_id = await world.offered(awb)
    world.tms.faults.next("read", None, *[LOST] * 40)
    world.tms.faults.next("write", LOST)
    assert (await world.judge.say(conversation_id, "haan")).status == 503
    world.tms.faults._queue.clear()
    reply = await world.say_until_known(conversation_id, words)
    assert reply.texts
    assert await results_told(world) == ["needs_human"]
    for more in ("parso subah", "haan"):
        assert (await world.judge.say(conversation_id, more)).texts
    assert await world.state(conversation_id) == "NEEDS_HUMAN"
    assert len(world.keys(awb)) == 1, "only the request that got lost"
    assert world.booked(awb) is None


@pytest.mark.parametrize("behind", [False, True], ids=["fresh-reads", "old-reads"])
@pytest.mark.parametrize("wait", [5, 40, 600])
async def test_a_booking_that_no_read_shows_yet_is_never_doubled(
    world: JudgeWorld, wait: int, behind: bool
) -> None:
    """Saved, but answered with a 500. Later reads can still show the parcel as it was."""
    awb = world.new_parcel(language="en")
    conversation_id = await world.offered(awb, "tomorrow evening")
    before = deepcopy(world.parcel(awb).detail())
    world.meddle("reattempt", saves=True, answer=(500, {}))
    world.meddle("read", skip=1, saves=False, answer=(500, {}))
    for _ in range(16):
        world.meddle("read", saves=False, answer=(500, {}))
    assert (await world.judge.say(conversation_id, "yes")).status == 503
    assert world.bookings(awb) == 1
    world._rules.clear()
    world.clock.advance(wait)
    for _ in range(40 if behind else 0):
        world.meddle("read", saves=False, answer=(200, before))
    for words in ("no", "day after tomorrow morning", "yes", "yes"):
        reply = await world.say_until_known(conversation_id, words)
        assert "23 Dec" not in " ".join(reply.texts), "nothing new is offered"
    assert await world.state(conversation_id) == "NEEDS_HUMAN"
    assert (world.bookings(awb), len(set(world.keys(awb)))) == (1, 1)


@pytest.mark.parametrize("saved", [True, False], ids=["saved", "not-saved"])
async def test_the_worker_respects_a_refusal_too(world: JudgeWorld, saved: bool) -> None:
    awb = world.new_parcel()
    conversation_id = await world.offered(awb)
    world.tms.faults.next("read", None, *[LOST] * 40)
    world.tms.faults.next("write", Fault.DROP_AFTER if saved else LOST)
    assert (await world.judge.say(conversation_id, "haan")).status == 503
    assert (await world.judge.say(conversation_id, "nahi")).status == 503
    world.tms.faults._queue.clear()

    async def settled() -> bool:
        return await world.state(conversation_id) != "WRITING"

    await world.until(settled, "the worker finds out what happened")
    assert len(world.keys(awb)) == 1
    assert await world.state(conversation_id) == "NEEDS_HUMAN"
    after = await world.judge.say(conversation_id, "nahi")
    assert len(after.texts) == 2, "what we know, and that a person has the rest"
    assert await results_told(world) == ["booked" if saved else "needs_human"]
    assert world.bookings(awb) == int(saved)


async def test_a_write_that_could_never_be_sent_blocks_nothing(world: JudgeWorld) -> None:
    awb = world.new_parcel()
    conversation_id = await world.offered(awb)
    world.tms.faults.retry_after = 3600
    world.tms.faults.next("read", Fault.RATE_LIMIT)
    assert (await world.judge.say(conversation_id, "haan")).status == 503
    world.clock.advance(1900)
    told = await world.judge.say(conversation_id, "haan")
    assert (told.status, len(told.texts)) == (200, 1)
    assert await world.state(conversation_id) == "COLLECTING"
    world.clock.advance(1800)
    await world.judge.say(conversation_id, "kal shaam")
    assert (await world.say_until_known(conversation_id, "haan")).texts
    assert world.booked(awb) == ("2026-12-22", "evening")
    assert world.bookings(awb) == 1


@pytest.mark.parametrize("saved", [True, False], ids=["saved", "not-saved"])
async def test_asking_often_does_not_use_up_the_tries(world: JudgeWorld, saved: bool) -> None:
    awb = world.new_parcel()
    conversation_id = await world.offered(awb)
    world.tms.faults.next("read", None, *[LOST] * 1000)
    world.tms.faults.next("write", Fault.DROP_AFTER if saved else LOST)
    for _ in range(15):
        reply = await world.judge.say(conversation_id, "haan")
        assert reply.status == 503
        assert reply.retry_after is not None
        world.clock.advance(reply.retry_after)
    world.tms.faults._queue.clear()
    receipt = await world.say_until_known(conversation_id, "haan")
    assert names(receipt.text, 22, "evening"), receipt.text
    assert world.bookings(awb) == 1


async def test_a_long_pause_of_the_tms_is_passed_on(world: JudgeWorld) -> None:
    """Whoever waits as long as we say needs one more request, not a hundred."""
    awb = world.new_parcel()
    conversation_id = await world.offered(awb)
    world.tms.faults.retry_after = 600
    world.tms.faults.next("write", Fault.RATE_LIMIT)
    first = await world.judge.say(conversation_id, "haan")
    world.clock.advance(100)
    later = await world.judge.say(conversation_id, "haan")
    assert first.retry_after is not None
    assert later.retry_after is not None
    assert 590 <= first.retry_after <= 600
    assert 470 <= later.retry_after <= 500
    world.clock.advance(later.retry_after)
    assert names((await world.judge.say(conversation_id, "haan")).text, 22, "evening")


async def test_a_wrong_key_used_in_parallel_is_always_401(database: URL) -> None:
    async with JudgeWorld.running(database, live=True) as world:
        for number in range(8):
            replies = await asyncio.gather(
                *(world.judge.start("AWB-1", f"wrong-key-{number}") for _ in range(6))
            )
            assert {reply.status for reply in replies} == {401}
        assert await world.count(TmsCredential) == 0
        assert await world.count(Tenant) == 0


async def test_what_cannot_be_a_key_is_401(world: JudgeWorld) -> None:
    for key in ("", " ", "two words", "\u0915\u0941\u0902\u091c\u0940", "a\nb", "\x00"):
        assert (await world.judge.start("AWB-1", key)).status == 401, repr(key)
    reply = await world.judge.http.post(
        "/api/eval/conversations",
        content=b'{"awb": "AWB-1", "tms_api_key": "\\ud800"}',
        headers={"Content-Type": "application/json"},
    )
    assert reply.status_code in (401, 422)


async def test_a_question_about_a_discount_keeps_the_offer(world: JudgeWorld) -> None:
    awb = world.new_parcel()
    conversation_id = await world.offered(awb)
    refusal = await world.judge.say(conversation_id, "discount milega?")
    assert names(refusal.text, 22, "evening"), refusal.text
    assert world.booked(awb) is None
    assert names((await world.judge.say(conversation_id, "ok theek hai")).text, 22, "evening")
    assert world.booked(awb) == ("2026-12-22", "evening")


async def test_a_yes_sent_while_the_offer_is_being_stored_books_nothing(
    database: URL, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with JudgeWorld.running(database, live=True) as world:
        awb = world.new_parcel()
        conversation_id = (await world.judge.start(awb)).conversation_id
        storing, go_on = asyncio.Event(), asyncio.Event()

        async def slow(*args: Any, **kwargs: Any) -> Any:
            storing.set()
            await go_on.wait()
            return await speak(*args, **kwargs)

        monkeypatch.setattr("app.agent.store.speak", slow)
        first = asyncio.create_task(world.judge.say(conversation_id, "kal shaam"))
        await asyncio.wait_for(storing.wait(), 20)
        early = asyncio.create_task(world.judge.say(conversation_id, "haan"))
        await world.waiting(conversation_id, 2)
        go_on.set()
        assert names((await first).text, 22, "evening")
        assert names((await early).text, 22, "evening")
        assert world.booked(awb) is None


@pytest.mark.parametrize("words", ["kal mat aana, thank you", "nahi chahiye, thanks"])
async def test_a_polite_refusal_after_a_booking_reaches_a_person(
    world: JudgeWorld, words: str
) -> None:
    conversation_id = await world.offered(world.new_parcel())
    await world.judge.say(conversation_id, "haan")
    assert (await world.judge.say(conversation_id, words)).texts
    assert await world.state(conversation_id) == "NEEDS_HUMAN"


@pytest.mark.parametrize("words", ["no thanks", "nahi bas, thank you", "வேண்டாம், நன்றி"])
async def test_no_thanks_after_a_booking_is_not_a_complaint(world: JudgeWorld, words: str) -> None:
    awb = world.new_parcel()
    conversation_id = await world.offered(awb)
    await world.judge.say(conversation_id, "haan")
    assert (await world.judge.say(conversation_id, words)).texts
    assert await world.state(conversation_id) == "RESOLVED"
