"""Rolling request budget shared by reads, writes and retries.

The TMS allows 30 calls a minute per key. We stop at 28 in any rolling window and keep a
one second margin for network jitter. This version is in memory for the probe CLI. Phase 2
persists reservations in Postgres so a restart cannot reset the window.
"""

import asyncio
from collections import deque
from collections.abc import Awaitable, Callable, Iterable

CALLS_PER_WINDOW = 28
WINDOW_SECONDS = 61.0


class RollingBudget:
    def __init__(
        self,
        *,
        now: Callable[[], float],
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        limit: int = CALLS_PER_WINDOW,
        window: float = WINDOW_SECONDS,
        history: Iterable[float] = (),
    ) -> None:
        self._now = now
        self._sleep = sleep
        self._limit = limit
        self._window = window
        current = now()
        # A future timestamp means the clock moved. Treat it as just used, never as free.
        self._used: deque[float] = deque(sorted(min(t, current) for t in history))
        self._blocked_until = 0.0
        self._lock = asyncio.Lock()

    @property
    def history(self) -> list[float]:
        return list(self._used)

    def _wait_seconds(self) -> float:
        now = self._now()
        while self._used and self._used[0] <= now - self._window:
            self._used.popleft()
        wait = max(0.0, self._blocked_until - now)
        if len(self._used) >= self._limit:
            wait = max(wait, self._used[0] + self._window - now)
        return wait

    async def acquire(self) -> None:
        """Wait for a slot and record the call. Every attempt counts, including retries."""
        async with self._lock:
            while (wait := self._wait_seconds()) > 0:
                await self._sleep(wait)
            self._used.append(self._now())

    def cool_down(self, seconds: float) -> None:
        """Honour Retry-After for every caller of this key."""
        self._blocked_until = max(self._blocked_until, self._now() + seconds)
