"""Which call goes wrong, and how.

A plan only decides. The transport applies the decision, in simulated time or on a real socket.
"""

import random
from collections import Counter
from enum import StrEnum
from typing import Any, Literal

Kind = Literal["read", "write", "webhook", "setup"]
ACTIONS: dict[Kind, frozenset[str]] = {
    "read": frozenset({"ndr", "shipment", "pincode"}),
    "write": frozenset({"reattempt", "address", "payment-mode", "rto", "opt-out"}),
}


class Fault(StrEnum):
    ERROR_BEFORE = "error_before"  # 500, nothing saved
    ERROR_AFTER = "error_after"  # saved, then 500
    DROP_AFTER = "drop_after"  # saved, then the connection drops
    SLOW = "slow"  # saved, but the reply takes 10 seconds
    RATE_LIMIT = "rate_limit"  # 429, nothing saved
    UNREACHABLE = "unreachable"  # no connection, nothing saved
    WEBHOOK_DUP = "webhook_dup"
    WEBHOOK_DROP = "webhook_drop"


NOT_HANDLED = frozenset({Fault.ERROR_BEFORE, Fault.RATE_LIMIT, Fault.UNREACHABLE})
WEBHOOK_FAULTS = (Fault.WEBHOOK_DUP, Fault.WEBHOOK_DROP)
RANDOM_CALL_FAULTS = (
    Fault.ERROR_BEFORE,
    Fault.ERROR_AFTER,
    Fault.DROP_AFTER,
    Fault.SLOW,
    Fault.RATE_LIMIT,
)


class FaultPlan:
    """An outage beats the queue, and the queue beats random faults."""

    def __init__(self) -> None:
        self.outage: Fault | None = None  # hits every call until a test sets it back to None
        self.retry_after: int | str = 1  # seconds or an HTTP date, sent as given
        self.slow_seconds = 10.0
        self.duplicates = 5
        self._queue: list[tuple[Kind, str | None, Fault | None]] = []
        self._random: tuple[int, float, int] | None = None
        self._seen: Counter[str | None] = Counter()
        self._hit: Counter[str | None] = Counter()

    def next(self, kind: Kind, *faults: Fault | None, action: str | None = None) -> None:
        """Queue faults for the coming calls of this kind. None lets one call through."""
        if action is not None and action not in ACTIONS.get(kind, ()):
            raise ValueError(f"unknown {kind} action: {action}")
        for fault in faults:
            if fault is not None and (fault in WEBHOOK_FAULTS) != (kind == "webhook"):
                raise ValueError(f"{fault} cannot happen to a {kind}")
            self._queue.append((kind, action, fault))

    def randomize(self, seed: int, probability: float, *, per_shipment: int = 2) -> None:
        """Fail calls at random, at most `per_shipment` times each, so everything can recover.

        Calls that name no shipment, such as NDR pages, share one allowance.
        """
        self._random = (seed, probability, per_shipment)

    def choose(self, kind: Kind, action: str | None, awb: str | None) -> Fault | None:
        if self.outage is not None and kind != "webhook":
            return self.outage
        for index, (queued_kind, queued_action, fault) in enumerate(self._queue):
            if queued_kind == kind and queued_action in (None, action):
                del self._queue[index]
                return fault
        if self._random is None or kind == "setup":
            return None
        seed, probability, limit = self._random
        self._seen[awb] += 1
        if self._hit[awb] >= limit:
            return None
        # Seeded per shipment and call, so the order of concurrent tasks changes nothing.
        draw = random.Random(f"{seed}:{awb}:{self._seen[awb]}")  # noqa: S311
        if draw.random() >= probability:
            return None
        self._hit[awb] += 1
        return draw.choice(WEBHOOK_FAULTS if kind == "webhook" else RANDOM_CALL_FAULTS)

    def reply(self, fault: Fault) -> tuple[int, dict[str, Any], dict[str, str]] | None:
        """The status, body and headers that replace the real answer. Provisional shapes."""
        if fault is Fault.RATE_LIMIT:
            error = {"code": "RATE_LIMITED", "message": "Injected"}
            return 429, {"error": error}, {"Retry-After": str(self.retry_after)}
        if fault in (Fault.ERROR_BEFORE, Fault.ERROR_AFTER):
            return 500, {"error": {"code": "INTERNAL", "message": "Injected"}}, {}
        return None
