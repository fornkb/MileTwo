"""Small in-memory limits: how often somebody may ask. One process serves all traffic."""

from collections import OrderedDict, deque

from app.clock import Clock

_MAX_KEYS = 5000


class RecentCalls:
    """At most `limit` calls per key within `seconds`."""

    def __init__(self, clock: Clock, limit: int, seconds: float) -> None:
        self._clock = clock
        self._limit = limit
        self._seconds = seconds
        self._calls: OrderedDict[str, deque[float]] = OrderedDict()

    def wait_for(self, key: str) -> float | None:
        """Counts the call and returns None, or the seconds to wait if there were too many."""
        now = self._clock.monotonic()
        calls = self._calls.setdefault(key, deque())
        self._calls.move_to_end(key)
        while len(self._calls) > _MAX_KEYS:
            self._calls.popitem(last=False)
        while calls and calls[0] <= now - self._seconds:
            calls.popleft()
        if len(calls) >= self._limit:
            return calls[0] + self._seconds - now
        calls.append(now)
        return None
