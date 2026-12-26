"""Named days become calendar days in IST, and every offer can really be booked."""

from datetime import UTC, date, datetime, timedelta
from itertools import product

import pytest

from app.clock import IST
from app.core.rules import Reattempt, Slot, why_not_now
from app.language.dates import Fit, Offer, make_offer, names_day, resolve_day
from app.language.types import DayWords

MORNING, AFTERNOON, EVENING = Slot.MORNING, Slot.AFTERNOON, Slot.EVENING
WEDNESDAY = date(2026, 12, 23)


def at(day: date, hour: int = 10, minute: int = 0) -> datetime:
    return datetime(day.year, day.month, day.day, hour, minute, tzinfo=IST).astimezone(UTC)


@pytest.mark.parametrize(
    ("words", "today", "expected"),
    [
        (DayWords(offset=0), WEDNESDAY, WEDNESDAY),
        (DayWords(offset=2), date(2026, 12, 30), date(2027, 1, 1)),
        (DayWords(offset=1), date(2027, 2, 28), date(2027, 3, 1)),
        (DayWords(offset=1), date(2028, 2, 28), date(2028, 2, 29)),
        (DayWords(weekday=2), WEDNESDAY, WEDNESDAY),
        (DayWords(weekday=3), WEDNESDAY, date(2026, 12, 24)),
        (DayWords(weekday=1), WEDNESDAY, date(2026, 12, 29)),
        (DayWords(day=23), WEDNESDAY, WEDNESDAY),
        (DayWords(day=22), WEDNESDAY, date(2027, 1, 22)),
        (DayWords(day=31), date(2027, 2, 1), date(2027, 3, 31)),
        (DayWords(day=24, month=12), WEDNESDAY, date(2026, 12, 24)),
        (DayWords(day=20, month=12), date(2026, 12, 21), date(2026, 12, 20)),
        (DayWords(day=1, month=12), WEDNESDAY, date(2027, 12, 1)),
        (DayWords(day=2, month=1), date(2026, 12, 30), date(2027, 1, 2)),
        (DayWords(day=30, month=12), date(2027, 1, 2), date(2026, 12, 30)),
        (DayWords(day=29, month=2), WEDNESDAY, date(2028, 2, 29)),
        (DayWords(day=31, month=2), WEDNESDAY, None),
        (DayWords(beyond=True), WEDNESDAY, None),
    ],
)
def test_resolve_day(words: DayWords, today: date, expected: date | None) -> None:
    assert resolve_day(words, at(today)) == expected


def test_today_is_the_indian_day() -> None:
    late_utc = datetime(2026, 12, 22, 18, 30, tzinfo=UTC)  # midnight in India
    assert resolve_day(DayWords(offset=0), late_utc) == WEDNESDAY
    assert resolve_day(DayWords(offset=0), late_utc - timedelta(seconds=1)) == date(2026, 12, 22)


THURSDAY, FRIDAY, SATURDAY = (WEDNESDAY + timedelta(days=n) for n in (1, 2, 3))
SUNDAY, MONDAY, TUESDAY = (WEDNESDAY + timedelta(days=n) for n in (4, 5, 6))


@pytest.mark.parametrize(
    ("day", "slot", "now", "offer"),
    [
        (THURSDAY, MORNING, at(WEDNESDAY), Offer(THURSDAY, MORNING, Fit.AS_ASKED)),
        (THURSDAY, None, at(WEDNESDAY), Offer(THURSDAY, EVENING, Fit.AS_ASKED)),
        (WEDNESDAY, None, at(WEDNESDAY, 20), Offer(THURSDAY, EVENING, Fit.SLOT_OVER)),
        (None, MORNING, at(WEDNESDAY, 9), Offer(WEDNESDAY, MORNING, Fit.AS_ASKED)),
        (None, MORNING, at(WEDNESDAY, 12), Offer(THURSDAY, MORNING, Fit.AS_ASKED)),
        (None, MORNING, at(SATURDAY, 13), Offer(MONDAY, MORNING, Fit.AS_ASKED)),
        (None, None, at(WEDNESDAY), Offer(THURSDAY, EVENING, Fit.AS_ASKED)),
        (None, None, at(SATURDAY), Offer(MONDAY, EVENING, Fit.AS_ASKED)),
        (SUNDAY, MORNING, at(THURSDAY), Offer(SATURDAY, MORNING, Fit.SUNDAY)),
        (SUNDAY, None, at(FRIDAY), Offer(MONDAY, EVENING, Fit.SUNDAY)),
        (SUNDAY, None, at(SATURDAY), Offer(MONDAY, EVENING, Fit.SUNDAY)),
        (SUNDAY, EVENING, at(SUNDAY), Offer(MONDAY, EVENING, Fit.SUNDAY)),
        (SUNDAY, None, at(WEDNESDAY), Offer(SATURDAY, EVENING, Fit.TOO_FAR)),
        (MONDAY, MORNING, at(THURSDAY), Offer(SATURDAY, MORNING, Fit.TOO_FAR)),
        (TUESDAY, None, at(FRIDAY), Offer(MONDAY, EVENING, Fit.TOO_FAR)),
        (WEDNESDAY, MORNING, at(WEDNESDAY, 12), Offer(WEDNESDAY, AFTERNOON, Fit.SLOT_OVER)),
        (WEDNESDAY, MORNING, at(WEDNESDAY, 16), Offer(WEDNESDAY, EVENING, Fit.SLOT_OVER)),
        (WEDNESDAY, MORNING, at(WEDNESDAY, 20), Offer(THURSDAY, MORNING, Fit.SLOT_OVER)),
        (WEDNESDAY, EVENING, at(WEDNESDAY, 19, 59), Offer(WEDNESDAY, EVENING, Fit.AS_ASKED)),
        (WEDNESDAY, MORNING, at(THURSDAY), Offer(FRIDAY, MORNING, Fit.PAST)),
        (WEDNESDAY, None, at(SATURDAY), Offer(MONDAY, EVENING, Fit.PAST)),
    ],
)
def test_make_offer(day: date | None, slot: Slot | None, now: datetime, offer: Offer) -> None:
    assert make_offer(day, slot, now) == offer


def test_beyond_offers_the_last_day() -> None:
    assert make_offer(None, None, at(WEDNESDAY), beyond=True) == Offer(
        SATURDAY, EVENING, Fit.TOO_FAR
    )
    assert make_offer(None, MORNING, at(THURSDAY), beyond=True) == Offer(
        SATURDAY, MORNING, Fit.TOO_FAR
    )


def test_every_offer_can_be_booked() -> None:
    hours = ((0, 0), (11, 59), (12, 0), (15, 59), (16, 0), (19, 59), (20, 0), (23, 59))
    for ahead, (hour, minute) in product(range(9), hours):
        today = date(2026, 12, 26) + timedelta(days=ahead)
        now = at(today, hour, minute)
        days = [None, *(today + timedelta(days=n) for n in range(-3, 9))]
        for day, slot, beyond in product(days, (None, *Slot), (False, True)):
            offer = make_offer(day, slot, now, beyond=beyond)
            refused = why_not_now(Reattempt(date=offer.date, slot=offer.slot), now)
            assert refused is None, (now, day, slot, beyond, offer)


@pytest.mark.parametrize(
    ("words", "fits"),
    [
        (DayWords(weekday=1), True),
        (DayWords(weekday=4), False),
        (DayWords(offset=1), True),
        (DayWords(offset=2), False),
        (DayWords(day=22), True),
        (DayWords(day=22, month=12), True),
        (DayWords(day=22, month=12, year=2026), True),
        (DayWords(day=22, month=12, year=2027), False),
        (DayWords(beyond=True), False),
    ],
)
def test_two_names_for_one_day_must_agree(words: DayWords, fits: bool) -> None:
    tuesday = date(2026, 12, 22)
    assert names_day(words, tuesday, datetime(2026, 12, 21, 10, 0, tzinfo=IST)) is fits


def test_a_named_year_counts() -> None:
    now = datetime(2026, 12, 21, 10, 0, tzinfo=IST)
    assert resolve_day(DayWords(day=22, month=12, year=2027), now) == date(2027, 12, 22)
    assert resolve_day(DayWords(day=31, month=2, year=2027), now) is None


@pytest.mark.parametrize(
    ("today", "last"),
    [("2026-11-19", "2026-11-30"), ("2026-12-31", "2026-12-31"), ("2028-02-01", "2028-02-29")],
)
def test_the_end_of_the_month(today: str, last: str) -> None:
    received = datetime.fromisoformat(f"{today}T10:00:00+05:30")
    assert resolve_day(DayWords(month_end=True), received) == date.fromisoformat(last)
