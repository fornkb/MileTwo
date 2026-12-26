"""From the day a customer named to a day and slot that we can really offer. All in IST."""

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from enum import StrEnum

from app.clock import ist_date
from app.core.rules import MAX_DAYS_AHEAD, Reattempt, Slot, why_not_now
from app.language.types import DayWords

_SUNDAY = 6
_ONE_DAY = timedelta(days=1)
_JUST_PASSED = timedelta(days=7)
_LEAP_CYCLE_DAYS = 366 * 8  # 29 February can be eight years away


class Fit(StrEnum):
    """How the offer relates to the wish, so that the reply can say why it differs."""

    AS_ASKED = "as_asked"
    SUNDAY = "sunday"
    TOO_FAR = "too_far"
    SLOT_OVER = "slot_over"
    PAST = "past"


@dataclass(frozen=True, slots=True)
class Offer:
    date: date
    slot: Slot
    fit: Fit


def resolve_day(words: DayWords, received_at: datetime) -> date | None:
    """The calendar day, counted from when the message arrived and not from when we read it."""
    today = ist_date(received_at)
    if words.beyond:
        return None
    if words.month_end:
        return (today.replace(day=1) + timedelta(days=32)).replace(day=1) - _ONE_DAY
    if words.offset is not None:
        return today + timedelta(days=words.offset)
    if words.weekday is not None:
        return today + timedelta(days=(words.weekday - today.weekday()) % 7)
    if words.day is None:
        return None
    if words.year is not None and words.month is not None:
        try:
            return date(words.year, words.month, words.day)
        except ValueError:
            return None
    # "20 Dec" said on 21 Dec is a slip about yesterday, not a wish for next year.
    first = today if words.month is None else today - _JUST_PASSED
    for ahead in range(_LEAP_CYCLE_DAYS):
        day = first + timedelta(days=ahead)
        if day.day == words.day and words.month in (None, day.month):
            return day
    return None  # no such date, for example 31 February


def names_day(words: DayWords, day: date, received_at: datetime) -> bool:
    """Whether these words can stand beside this date. A Friday can be any Friday."""
    if words.weekday is not None:
        return words.weekday == day.weekday()
    if words.day is not None and words.month is None:
        return words.day == day.day
    return resolve_day(words, received_at) == day


def make_offer(
    day: date | None, slot: Slot | None, now: datetime, *, beyond: bool = False
) -> Offer:
    """The closest valid day and slot. The result can always be booked at `now`."""
    today = ist_date(now)
    last = today + timedelta(days=MAX_DAYS_AHEAD)
    wanted = slot or Slot.EVENING
    if beyond or (day is not None and day > last):
        return Offer(last - _ONE_DAY if last.weekday() == _SUNDAY else last, wanted, Fit.TOO_FAR)
    if day is None:
        start = today if slot else today + _ONE_DAY
        return Offer(_first_day(wanted, start, now), wanted, Fit.AS_ASKED)
    if day < today:
        return Offer(_first_day(wanted, today + _ONE_DAY, now), wanted, Fit.PAST)
    if day.weekday() == _SUNDAY:
        monday = day + _ONE_DAY
        return Offer(monday if monday <= last else day - _ONE_DAY, wanted, Fit.SUNDAY)
    if _valid(day, wanted, now):
        return Offer(day, wanted, Fit.AS_ASKED)
    for later in Slot:  # defined in the order of the day, so the first valid one is the next
        if _valid(day, later, now):
            return Offer(day, later, Fit.SLOT_OVER)
    return Offer(_first_day(wanted, today + _ONE_DAY, now), wanted, Fit.SLOT_OVER)


def _valid(day: date, slot: Slot, now: datetime) -> bool:
    return why_not_now(Reattempt(date=day, slot=slot), now) is None


def _first_day(slot: Slot, start: date, now: datetime) -> date:
    while not _valid(start, slot, now):  # at most today and one Sunday are skipped
        start += _ONE_DAY
    return start
