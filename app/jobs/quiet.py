"""Hours in which we do not write first. Answers to a customer never wait for them."""

from dataclasses import dataclass
from datetime import datetime, time, timedelta

from app.clock import to_ist


@dataclass(frozen=True, slots=True)
class QuietHours:
    """India time. "21:00-09:00" runs over midnight. The end itself is no longer quiet."""

    start: time
    end: time

    @classmethod
    def parse(cls, value: str) -> "QuietHours | None":
        """`value` was checked by the settings. "off" means that no hour is quiet."""
        if value == "off":
            return None
        start, end = (time.fromisoformat(part) for part in value.split("-"))
        return cls(start, end)

    def ends_after(self, now: datetime) -> datetime | None:
        """When the quiet hours around `now` are over, or None when it is not quiet."""
        local = to_ist(now)
        clock = local.time()
        over_midnight = self.start > self.end
        if over_midnight:
            quiet = clock >= self.start or clock < self.end
        else:
            quiet = self.start <= clock < self.end
        if not quiet:
            return None
        day = local.date()
        if over_midnight and clock >= self.start:
            day += timedelta(days=1)
        return datetime.combine(day, self.end, tzinfo=local.tzinfo)
