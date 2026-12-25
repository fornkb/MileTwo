"""How often we may ask a free provider. Our own caps, its cooldown, and a circuit breaker.

Everything is in memory: there is one process, and `seed` restores the daily count after a
restart. The windows roll. A rolling day is never looser than a provider's calendar day.
"""

import asyncio
from collections import deque
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Final

from app.ai.provider import Outcome
from app.clock import Clock

MINUTE: Final = 60.0
DAY: Final = 86_400.0
FAILURES_TO_OPEN: Final = 5
FAILURE_WINDOW: Final = 60.0
OPEN_SECONDS: Final = 60.0

# A quota has its own cooldown, and a refusal is about one message, not about the provider.
_FAILURES: Final = frozenset(
    {Outcome.TIMEOUT, Outcome.UNAVAILABLE, Outcome.REJECTED, Outcome.BAD_REPLY}
)


@dataclass(frozen=True, slots=True)
class Caps:
    per_minute: int
    per_day: int


@dataclass(frozen=True, slots=True)
class Ticket:
    """One call that was let in. Only a probe can close an open circuit again."""

    probe: bool


class Gate:
    """The door to one provider. `enter` counts the call, `leave` reports how it ended."""

    def __init__(self, clock: Clock, caps: Caps) -> None:
        self._clock = clock
        self._caps = caps
        self._calls: deque[float] = deque()
        self._failures: deque[float] = deque()
        self._cool_until = 0.0
        self._open_until: float | None = None  # None: closed
        self._probing = False

    def blocked(self) -> Outcome | None:
        """Why no call may start now, or None."""
        now = self._clock.monotonic()
        while self._calls and self._calls[0] <= now - DAY:
            self._calls.popleft()
        if now < self._cool_until:
            return Outcome.COOLING_DOWN
        if self._open_until is not None and (now < self._open_until or self._probing):
            return Outcome.CIRCUIT_OPEN
        last_minute = sum(at > now - MINUTE for at in self._calls)
        if last_minute >= self._caps.per_minute or len(self._calls) >= self._caps.per_day:
            return Outcome.OWN_CAP
        return None

    def enter(self) -> Ticket | Outcome:
        """Take one call. After an open circuit, only one probe gets in at a time."""
        reason = self.blocked()
        if reason is not None:
            return reason
        self._calls.append(self._clock.monotonic())
        self._probing = self._open_until is not None
        return Ticket(self._probing)

    def leave(
        self, ticket: Ticket, outcome: Outcome | None, retry_after: float | None = None
    ) -> None:
        """Must follow every `enter`. None means that we gave up, which proves nothing."""
        now = self._clock.monotonic()
        if ticket.probe:
            self._probing = False
        if outcome is None:
            return
        if outcome is Outcome.QUOTA:
            self._cool_until = max(self._cool_until, now + (retry_after or MINUTE))
        elif outcome in _FAILURES:
            self._failures.append(now)
            while self._failures[0] <= now - FAILURE_WINDOW:
                self._failures.popleft()
            if ticket.probe or len(self._failures) >= FAILURES_TO_OPEN:
                self._open_until = now + OPEN_SECONDS
        elif ticket.probe:
            self._open_until = None
            self._failures.clear()

    def seed(self, used_today: int) -> None:
        """Calls made before a restart. They fill the day, not the current minute."""
        earlier = self._clock.monotonic() - MINUTE
        self._calls.extendleft([earlier] * used_today)


class Limits:
    def __init__(self, clock: Clock, caps: Mapping[str, Caps], *, max_concurrent: int) -> None:
        self._gates = {provider: Gate(clock, cap) for provider, cap in caps.items()}
        self.slots = asyncio.Semaphore(max_concurrent)

    def gate(self, provider: str) -> Gate:
        return self._gates[provider]

    def seed(self, provider: str, used_today: int) -> None:
        """Call once per provider at start, before the first message."""
        self._gates[provider].seed(used_today)
