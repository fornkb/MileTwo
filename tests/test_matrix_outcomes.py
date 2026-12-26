"""What the customer hears after a refusal, after a doubt and after a correction.

Every row is played through the judge routes and judged by the calls and the timeline of the
fake TMS, and by the words of the reply.
"""

import re
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass
from typing import Any

import pytest
from sqlalchemy.engine import URL

from fake_tms.faults import Fault
from tests.eval_world import BUDGET, JudgeWorld, december, names, script
from tests.phrases import PHRASES
from tests.test_matrix_storm import CORRECTIONS, DONE, YES_BUT

type Record = Callable[[str, object], None]
SENT, READ = "reattempt", "read"
LOST = Fault.ERROR_BEFORE


@pytest.fixture
async def world(database: URL) -> AsyncIterator[JudgeWorld]:
    """Monday 21 Dec 2026, 10:00 IST."""
    async with JudgeWorld.running(database) as running:
        yield running


# --- Refused, unknown, done: three different answers


REFUSALS = {
    "slot": (422, "BAD_SLOT"),
    "date": (422, "BAD_DATE"),
    "sunday": (422, "SUNDAY"),
    "plain-400": (400, "BAD_REQUEST"),
}


@pytest.mark.parametrize("refusal", REFUSALS.values(), ids=REFUSALS.keys())
async def test_a_certain_refusal_is_said_at_once_and_the_next_time_books(
    world: JudgeWorld, refusal: tuple[int, str]
) -> None:
    awb = world.new_parcel(language="en")
    chat = await world.offered(awb, "tomorrow evening")
    code, name = refusal
    world.meddle(SENT, saves=False, answer=(code, {"error": {"code": name, "message": "no"}}))
    refused = await world.judge.say(chat, "yes")
    assert refused.status == 200, "a refusal is an answer and not a doubt"
    assert not any(DONE.search(text) for text in refused.texts), refused.texts
    assert world.bookings(awb) == 0
    assert len(world.keys(awb)) == 1, "a refused request is not sent again"
    again = await world.judge.say(chat, "day after tomorrow morning")
    if await world.state(chat) == "NEEDS_HUMAN":
        assert name == "BAD_REQUEST", "only a refusal that no other time can cure"
        return
    assert names(again.texts[-1], 23, "morning"), again.texts
    assert DONE.search((await world.judge.say(chat, "yes")).texts[0])
    assert world.booked(awb) == ("2026-12-23", "morning")
    keys = world.keys(awb)
    assert len(keys) == len(set(keys)) == 2


@pytest.mark.parametrize("saved", [True, False], ids=["saved", "not-saved"])
async def test_an_unknown_effect_is_neither_done_nor_refused(
    world: JudgeWorld, saved: bool, record_property: Record
) -> None:
    awb = world.new_parcel(language="en")
    chat = await world.offered(awb, "tomorrow evening")
    faults = world.tms.faults
    faults.next("read", None, *[LOST] * 60)
    faults.next("write", Fault.DROP_AFTER if saved else LOST, *[LOST] * 60)
    longest = 0.0
    for words in ("yes", "is it booked?", "yes", "morning is better"):
        reply = await world.judge.say(chat, words)
        longest = max(longest, reply.seconds)
        assert reply.status == 503, (words, reply.body)
        assert not DONE.search(str(reply.body))
    assert len(world.keys(awb)) == 1, "nothing is sent again without a look first"
    faults._queue.clear()
    settled = await world.say_until_known(chat, "yes")
    record_property("longest_answer_seconds", round(longest, 1))
    record_property("duplicate_bookings", max(0, world.bookings(awb) - 1))
    assert settled.texts
    assert longest <= BUDGET
    assert world.bookings(awb) <= 1
    assert len(set(world.keys(awb))) == 1
    if any(DONE.search(text) for text in settled.texts):
        assert world.booked(awb) == ("2026-12-22", "evening")


@pytest.mark.parametrize("fault", [Fault.DROP_AFTER, Fault.ERROR_AFTER, Fault.SLOW, LOST])
@pytest.mark.parametrize(
    ("words", "action", "event"),
    [
        ("tomorrow evening", "reattempt", "REATTEMPT_SCHEDULED"),
        ("Flat 12B near Clock Tower 999001", "address", "ADDRESS_UPDATED"),
        ("I want to pay online", "payment-mode", "PAYMENT_LINK_SENT"),
        ("please return it", "rto", "RTO_CONFIRMED"),
    ],
    ids=["booking", "address", "payment", "return"],
)
async def test_after_a_lost_answer_the_next_call_is_a_read(
    world: JudgeWorld, words: str, action: str, event: str, fault: Fault
) -> None:
    """For every kind of change, and whatever is said about it afterwards."""
    awb = world.new_parcel(language="en")
    chat = (await world.judge.start(awb)).conversation_id
    assert (await world.judge.say(chat, words)).texts
    world.tms.calls_log.clear()
    world.tms.faults.next("write", fault)
    done = await world.say_until_known(chat, "yes")
    calls = [c for c in world.tms.calls_log if "/shipments/" in c.path]
    first = next(i for i, c in enumerate(calls) if c.method == "POST")
    assert calls[first].fault is fault
    assert calls[first + 1].method == "GET", "look before anything else"
    posts = [c for c in calls if c.method == "POST"]
    assert len(posts) == (2 if fault is LOST else 1)
    assert len({c.key for c in posts}) == 1
    assert {c.path.rsplit("/", 1)[1] for c in posts} == {action}
    assert world.events(awb) == [event]
    assert done.seconds <= BUDGET


async def test_a_read_from_before_the_booking_books_no_second_time(world: JudgeWorld) -> None:
    """The answer to the booking is lost and the TMS still shows the parcel as it was."""
    awb = world.new_parcel(language="en")
    chat = await world.offered(awb, "tomorrow evening")
    old = world.parcel(awb).detail()
    old["timeline"] = list(old["timeline"])
    world.tms.faults.next("write", Fault.DROP_AFTER)
    for skip in (1, 1, 1):
        world.meddle(READ, skip=skip, answer=(200, old))
    settled = await world.say_until_known(chat, "yes")
    assert names(settled.texts[0], 22, "evening"), settled.texts
    assert world.bookings(awb) == 1
    assert len(set(world.keys(awb))) == 1


async def test_a_reply_about_something_else_is_not_believed(world: JudgeWorld) -> None:
    """Status 200, but the body tells another slot, another parcel or another state."""
    changes: list[dict[str, Any]] = [
        {"next_attempt": {"date": "2026-12-24", "slot": "morning"}},
        {"awb": "FAKE-OTHER-000001"},
        {"status": "NDR", "next_attempt": None},
    ]
    for number, change in enumerate(changes):
        key = f"CONFLICT_KEY_{number}"
        awb = world.new_parcel(key, language="en")
        chat = await world.offered(awb, "tomorrow evening", key)
        wrong: dict[str, Any] = world.parcel(awb, key).result() | {"status": "REATTEMPT_SCHEDULED"}
        world.meddle(SENT, saves=True, answer=(200, wrong | change))
        reply = await world.say_until_known(chat, "yes")
        assert world.traffic(awb)[:3] == [READ, SENT, READ], "the parcel itself is asked"
        assert names(reply.texts[0], 22, "evening"), reply.texts
        assert world.bookings(awb, key) == 1


# --- Corrections in four languages


@dataclass(frozen=True, slots=True)
class Speaker:
    language: str
    city: str


SPEAKERS = {
    "en": Speaker("en", "Testville"),
    "hi-Latn": Speaker("hi", "Testville"),
    "hi": Speaker("hi", "Lucknow"),
    "ta": Speaker("ta", "Testville"),
}


@pytest.mark.parametrize("language", PHRASES)
async def test_t8_a_yes_with_a_change_in_every_language(world: JudgeWorld, language: str) -> None:
    say, speaker = PHRASES[language], SPEAKERS[language]
    awb = world.new_parcel(language=speaker.language, city=speaker.city)
    chat = await world.offered(awb, say.time)
    changed = await world.judge.say(chat, YES_BUT[language])
    assert names(changed.texts[0], 22, "morning"), changed.texts
    assert not DONE.search(changed.texts[0])
    assert script(changed.texts[0]) == say.script
    assert world.sent == [], "it asks again and writes nothing"
    assert (await world.judge.say(chat, say.yes)).texts
    assert world.booked(awb) == ("2026-12-22", "morning")
    assert len(world.keys(awb)) == 1


@pytest.mark.parametrize("language", PHRASES)
async def test_t7_changed_twice_in_every_language(world: JudgeWorld, language: str) -> None:
    say, speaker = PHRASES[language], SPEAKERS[language]
    awb = world.new_parcel(language=speaker.language, city=speaker.city)
    chat = await world.offered(awb, say.time)
    assert names((await world.judge.say(chat, CORRECTIONS[language])).texts[0], 23, "morning")
    assert names((await world.judge.say(chat, say.time)).texts[0], 22, "evening")
    assert names((await world.judge.say(chat, CORRECTIONS[language])).texts[0], 23, "morning")
    assert world.sent == []
    assert (await world.judge.say(chat, say.yes)).texts
    assert [(w.body["date"], w.body["slot"]) for w in world.sent] == [("2026-12-23", "morning")]


SUNDAY = {
    "en": "Sunday evening",
    "hi-Latn": "Sunday shaam ko",
    "hi": "रविवार शाम",
    "ta": "ஞாயிறு மாலை",
}


@pytest.mark.parametrize("language", PHRASES)
@pytest.mark.parametrize(("today", "expected"), [(24, 26), (25, 28), (26, 28)])
async def test_t14_sunday_in_every_language(
    database: URL, language: str, today: int, expected: int
) -> None:
    say, speaker = PHRASES[language], SPEAKERS[language]
    async with JudgeWorld.running(database, at=december(today)) as world:
        awb = world.new_parcel(language=speaker.language, city=speaker.city)
        chat = (await world.judge.start(awb)).conversation_id
        offer = await world.judge.say(chat, SUNDAY[language])
        assert names(offer.texts[0], expected, "evening"), offer.texts
        assert not re.search(r"(?<!\d)27(?!\d)", offer.texts[0])
        assert world.sent == []
        assert (await world.judge.say(chat, say.yes)).texts
        assert world.booked(awb) == (f"2026-12-{expected}", "evening")


@pytest.mark.parametrize("language", PHRASES)
async def test_t9_midnight_between_the_offer_and_the_yes(database: URL, language: str) -> None:
    """Friday night. After midnight "tomorrow" would be the Sunday."""
    say, speaker = PHRASES[language], SPEAKERS[language]
    async with JudgeWorld.running(database, at=december(25, 23, 55)) as world:
        awb = world.new_parcel(language=speaker.language, city=speaker.city)
        chat = (await world.judge.start(awb)).conversation_id
        offer = await world.judge.say(chat, say.time)
        assert names(offer.texts[0], 26, "evening"), offer.texts
        world.clock.advance(10 * 60)
        told = await world.judge.say(chat, say.yes)
        assert names(told.texts[0], 26, "evening"), told.texts
        assert world.booked(awb) == ("2026-12-26", "evening")
