"""One source of time.

Everything stores and compares UTC. Business rules (dates, slots, Sundays) use IST.
Tests inject their own clock instead of patching the standard library.
"""

import time
from datetime import UTC, date, datetime
from typing import Protocol
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")


class Clock(Protocol):
    def now(self) -> datetime:
        """Current time as an aware UTC datetime."""
        ...

    def monotonic(self) -> float:
        """Seconds that never go backwards, for deadlines and durations."""
        ...


class SystemClock:
    def now(self) -> datetime:
        return datetime.now(UTC)

    def monotonic(self) -> float:
        return time.monotonic()


def to_ist(moment: datetime) -> datetime:
    if moment.tzinfo is None:
        raise ValueError("naive datetime: every timestamp must carry a UTC offset")
    return moment.astimezone(IST)


def ist_date(moment: datetime) -> date:
    return to_ist(moment).date()
