"""Conversations of the rules path, as the judge plays them, and what the TMS holds after."""

import re
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import datetime

import pytest
from sqlalchemy.engine import URL

from app.db.models import Outbox
from tests.eval_world import JudgeWorld, december, names, script


@pytest.fixture
async def world(database: URL) -> AsyncIterator[JudgeWorld]:
    """Monday 21 Dec 2026, 10:00 IST."""
    async with JudgeWorld.running(database) as running:
        yield running


@dataclass(frozen=True, slots=True)
class Script:
    language: str
    city: str
    script: str
    first: str
    change: str
    yes: str


SCRIPTS = {
    "hinglish": Script("hi", "Testville", "latin", "kal shaam", "nahi, parso subah", "haan"),
    "english": Script(
        "en",
        "Testville",
        "latin",
        "tomorrow evening",
        "no, day after tomorrow in the morning",
        "yes",
    ),
    "hindi": Script("hi", "Lucknow", "devanagari", "कल शाम", "नहीं, परसों सुबह", "हाँ"),
    "tamil": Script("ta", "Testville", "tamil", "நாளை மாலை", "இல்லை, நாளை மறுநாள் காலை", "ஆம்"),
}


@pytest.mark.parametrize("play", SCRIPTS.values(), ids=SCRIPTS.keys())
async def test_t7_a_corrected_slot_is_booked_once(world: JudgeWorld, play: Script) -> None:
    awb = world.new_parcel(language=play.language, city=play.city)
    started = await world.judge.start(awb)
    assert script(started.text) == play.script

    first = await world.judge.say(started.conversation_id, play.first)
    assert names(first.text, 22, "evening"), first.text
    second = await world.judge.say(started.conversation_id, play.change)
    assert names(second.text, 23, "morning"), second.text
    assert "reattempt" not in world.traffic(awb), "nothing is written before the yes"

    receipt = await world.judge.say(started.conversation_id, play.yes)
    assert names(receipt.text, 23, "morning"), receipt.text
    assert receipt.text != second.text, "a receipt is not the question again"
    for reply in (first, second, receipt):
        assert script(reply.text) == play.script
        assert not re.search(r"\b(kal|parso|tomorrow)\b", reply.text, re.IGNORECASE), reply.text

    assert world.booked(awb) == ("2026-12-23", "morning")
    assert len(world.keys(awb)) == 1
    assert await world.state(started.conversation_id) == "RESOLVED"
    assert (await world.kinds(started.conversation_id)).count("outcome") == 1


async def test_t8_a_yes_with_a_change_is_a_new_offer(world: JudgeWorld) -> None:
    awb = world.new_parcel(language="en")
    conversation_id = await world.offered(awb, "tomorrow morning")
    changed = await world.judge.say(conversation_id, "Yes, but evening")
    assert names(changed.text, 22, "evening"), changed.text
    assert "reattempt" not in world.traffic(awb)
    assert (await world.judge.say(conversation_id, "yes")).texts
    assert world.booked(awb) == ("2026-12-22", "evening")


@pytest.mark.parametrize(
    "words",
    ["yes tomorrow after 11pm", "yes Friday 22 Dec evening", "yes tomorrow evening, call me"],
)
async def test_a_yes_with_a_loose_end_shows_the_same_offer_again(
    world: JudgeWorld, words: str
) -> None:
    awb = world.new_parcel(language="en")
    conversation_id = await world.offered(awb, "tomorrow evening")
    again = await world.judge.say(conversation_id, words)
    assert names(again.text, 22, "evening"), again.text
    assert "reattempt" not in world.traffic(awb)
    assert (await world.judge.say(conversation_id, "yes")).texts
    assert world.booked(awb) == ("2026-12-22", "evening")
    assert world.bookings(awb) == 1


async def test_a_yes_in_front_of_a_request_is_a_request(world: JudgeWorld) -> None:
    awb = world.new_parcel()
    conversation_id = await world.offered(awb, "parso subah")
    reply = await world.judge.say(conversation_id, "Haan chahiye, kal shaam ko aa jao")
    assert names(reply.text, 22, "evening"), reply.text
    assert "reattempt" not in world.traffic(awb)


async def test_t9_a_yes_after_midnight_books_the_date_that_was_shown(database: URL) -> None:
    async with JudgeWorld.running(database, at=december(21, 23, 50)) as world:
        awb = world.new_parcel()
        started = await world.judge.start(awb)
        offer = await world.judge.say(started.conversation_id, "kal shaam")
        assert names(offer.text, 22, "evening"), offer.text
        world.clock.advance(20 * 60)
        receipt = await world.judge.say(started.conversation_id, "haan")
        assert names(receipt.text, 22, "evening"), receipt.text
        assert world.booked(awb) == ("2026-12-22", "evening")


async def test_t9_an_offer_for_today_is_not_booked_once_the_slot_is_over(
    world: JudgeWorld,
) -> None:
    awb = world.new_parcel()
    started = await world.judge.start(awb)
    offer = await world.judge.say(started.conversation_id, "aaj shaam")
    assert names(offer.text, 21, "evening"), offer.text
    world.clock.advance(10.5 * 3600)  # 20:30
    late = await world.judge.say(started.conversation_id, "haan")
    assert "reattempt" not in world.traffic(awb), "the TMS would accept a slot that has passed"
    slots = [slot for slot in ("morning", "afternoon", "evening") if names(late.text, 22, slot)]
    assert len(slots) == 1, late.text
    assert (await world.judge.say(started.conversation_id, "haan")).texts
    assert world.booked(awb) == ("2026-12-22", slots[0])


async def test_t9_an_old_offer_whose_date_has_passed_is_not_booked(world: JudgeWorld) -> None:
    awb = world.new_parcel()
    conversation_id = await world.offered(awb)
    world.clock.advance(2 * 24 * 3600)  # Wednesday. The offer was for Tuesday
    assert (await world.judge.say(conversation_id, "haan")).texts
    assert "reattempt" not in world.traffic(awb)


@pytest.mark.parametrize(("today", "expected"), [(24, 26), (25, 28), (26, 28)])
async def test_t14_a_sunday_becomes_the_nearest_day_we_can_book(
    database: URL, today: int, expected: int
) -> None:
    async with JudgeWorld.running(database, at=december(today)) as world:
        awb = world.new_parcel()
        started = await world.judge.start(awb)
        offer = await world.judge.say(started.conversation_id, "Sunday shaam ko bhej do")
        assert names(offer.text, expected, "evening"), offer.text
        assert "reattempt" not in world.traffic(awb), "another day needs its own yes"
        assert (await world.judge.say(started.conversation_id, "haan")).texts
        assert world.booked(awb) == (f"2026-12-{expected}", "evening")


async def test_t16_a_refused_slot_is_corrected_with_a_new_key(world: JudgeWorld) -> None:
    awb = world.new_parcel()
    conversation_id = await world.offered(awb)
    refusal = {"error": {"code": "BAD_SLOT", "message": "SENTINEL slot is full"}}
    world.meddle("reattempt", saves=False, answer=(422, refusal))
    refused = await world.judge.say(conversation_id, "haan")
    assert refused.texts, "ask for another time"
    assert not any("SENTINEL" in words for words in refused.texts), "their words are not ours"
    assert world.bookings(awb) == 0
    assert await world.state(conversation_id) not in ("RESOLVED", "WRITING", "NEEDS_HUMAN")

    offer = await world.judge.say(conversation_id, "parso subah")
    assert names(offer.text, 23, "morning"), offer.text
    assert len(world.keys(awb)) == 1, "the new time needs its own yes"
    receipt = await world.judge.say(conversation_id, "haan")
    assert names(receipt.text, 23, "morning"), receipt.text
    assert world.booked(awb) == ("2026-12-23", "morning")
    keys = world.keys(awb)
    assert len(keys) == len(set(keys)) == 2, "the refused key would replay the refusal"


@pytest.mark.parametrize(
    "words",
    [["haan"], ["👍"], ["kal shaam", "nahi", "haan", "haan"]],
    ids=["no-offer", "only-a-thumb", "withdrawn-offer"],
)
async def test_a_yes_without_a_live_offer_books_nothing(
    world: JudgeWorld, words: list[str]
) -> None:
    awb = world.new_parcel()
    conversation_id = (await world.judge.start(awb)).conversation_id
    for text in words:
        assert (await world.judge.say(conversation_id, text)).texts, text
    assert "reattempt" not in world.traffic(awb)
    assert await world.count(Outbox) == 0


async def test_a_second_yes_books_only_what_the_first_one_was_shown(world: JudgeWorld) -> None:
    """A yes to nothing gets a dated offer ("propose, don't ask"). Only that can be agreed to."""
    awb = world.new_parcel()
    conversation_id = (await world.judge.start(awb)).conversation_id
    shown = await world.judge.say(conversation_id, "haan")
    offered = shown.text.split("?")[0]  # the other slots are listed after the question
    assert names(offered, 22, "evening"), shown.text
    assert await world.count(Outbox) == 0
    await world.judge.say(conversation_id, "ok")
    assert world.booked(awb) == ("2026-12-22", "evening")


async def test_an_old_offer_is_replaced_and_not_kept_beside_the_new_one(
    world: JudgeWorld,
) -> None:
    awb = world.new_parcel()
    conversation_id = await world.offered(awb, "kal shaam")
    day = await world.judge.say(conversation_id, "parso")
    assert re.search(r"(?<!\d)23(?!\d)", day.text), day.text
    slot = await world.judge.say(conversation_id, "subah")
    assert names(slot.text, 23, "morning"), slot.text
    assert (await world.judge.say(conversation_id, "haan")).texts
    assert world.booked(awb) == ("2026-12-23", "morning")


async def test_yes_again_after_the_booking_repeats_the_receipt(world: JudgeWorld) -> None:
    awb = world.new_parcel()
    conversation_id = await world.offered(awb)
    receipt = await world.judge.say(conversation_id, "haan")
    calls = world.traffic(awb)
    for _ in range(3):
        assert (await world.judge.say(conversation_id, "haan")).texts == receipt.texts
    assert world.traffic(awb).count("reattempt") == calls.count("reattempt") == 1
    assert (await world.kinds(conversation_id)).count("outcome") == 1
    assert (await world.kinds(conversation_id)).count("inbound") == 5, "each one is a real turn"


async def test_a_change_after_the_booking_goes_to_the_desk(world: JudgeWorld) -> None:
    awb = world.new_parcel()
    conversation_id = await world.offered(awb)
    receipt = await world.judge.say(conversation_id, "haan")
    changed = await world.judge.say(conversation_id, "parso subah kar do")
    assert changed.texts
    assert changed.texts != receipt.texts
    assert await world.state(conversation_id) == "NEEDS_HUMAN"
    await world.judge.say(conversation_id, "haan")
    assert len(world.keys(awb)) == 1
    assert world.booked(awb) == ("2026-12-22", "evening")


@pytest.mark.parametrize(
    "words",
    ["kal koi aaya hi nahi", "yesterday evening nobody came", "कल कोई आया ही नहीं"],
)
async def test_a_past_day_is_not_a_wish(world: JudgeWorld, words: str) -> None:
    """In Hindi one word means both yesterday and tomorrow."""
    awb = world.new_parcel()
    conversation_id = (await world.judge.start(awb)).conversation_id
    assert (await world.judge.say(conversation_id, words)).texts
    assert await world.state(conversation_id) != "AWAITING_CONFIRMATION"
    await world.judge.say(conversation_id, "haan")
    assert "reattempt" not in world.traffic(awb)


@pytest.mark.parametrize("at", [december(21), december(24, 21), december(26, 23, 59)])
@pytest.mark.parametrize("words", ["next week", "10 din baad", "30 Dec subah", "aaj subah"])
async def test_a_time_we_cannot_book_is_never_requested(
    database: URL, at: datetime, words: str
) -> None:
    """JudgeWorld checks every request: no Sunday, no day or slot that has passed, 3 days ahead."""
    async with JudgeWorld.running(database, at=at) as world:
        awb = world.new_parcel()
        conversation_id = (await world.judge.start(awb)).conversation_id
        assert (await world.judge.say(conversation_id, words)).texts
        assert "reattempt" not in world.traffic(awb)
        await world.judge.say(conversation_id, "haan")
        assert len(world.keys(awb)) <= 1
