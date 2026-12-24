"""What a confirmed action may contain, and until when it is still valid.

The TMS accepts slots that have passed, a booking after a return, and long notes that it
silently cuts (E5, E8, E14). So these rules are ours. They run when the customer confirms
and again just before the request is sent.
"""

from datetime import date, datetime, time, timedelta
from enum import StrEnum
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, ValidationError

from app.clock import to_ist
from app.crypto import canonical_json
from app.tms.types import Action

MAX_DAYS_AHEAD = 3
_SUNDAY = 6


class Slot(StrEnum):
    MORNING = "morning"
    AFTERNOON = "afternoon"
    EVENING = "evening"


# ASSUMPTION: the client gave no slot hours. Used only to decide whether today's slot has
# passed, and never shown to a customer.
SLOT_ENDS = {Slot.MORNING: time(12), Slot.AFTERNOON: time(16), Slot.EVENING: time(20)}


# Allowed only when the order is already paid, because nobody at the gate can pay cash.
SECURITY_NOTE = "LEAVE WITH SECURITY"


class PayloadRefused(ValueError):
    """The payload does not have the exact shape of its action. Carries no values."""


class Payload(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, hide_input_in_errors=True)

    def __repr__(self) -> str:
        return f"<{type(self).__name__}>"

    __str__ = __repr__


Line = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]


class Reattempt(Payload):
    date: date
    slot: Slot
    # Fixed phrases only. The note is visible in the TMS timeline.
    note: Literal["", "CALL BEFORE ARRIVAL", "HAND TO FAMILY AT HOME", "LEAVE WITH SECURITY"] = ""


class AddressChange(Payload):
    line1: Line
    landmark: Line
    city: Line
    pincode: Annotated[str, Field(pattern=r"^[1-9][0-9]{5}$")]


class PaymentChange(Payload):
    mode: Literal["prepaid"] = "prepaid"


class Return(Payload):
    reason: Annotated[str, Field(pattern=r"^[A-Z][A-Z_ ]{2,79}$")]


class OptOutRequest(Payload):
    pass


_MODELS: dict[Action, type[Payload]] = {
    Action.REATTEMPT: Reattempt,
    Action.ADDRESS: AddressChange,
    Action.PAYMENT_MODE: PaymentChange,
    Action.RTO: Return,
    Action.OPT_OUT: OptOutRequest,
}


def parse_payload(action: Action, raw: bytes) -> Payload:
    try:
        return _MODELS[action].model_validate_json(raw)
    except ValidationError:
        raise PayloadRefused(action.value) from None


def canonical_payload(payload: Payload) -> bytes:
    """The exact bytes that are shown for confirmation, digested, stored and sent."""
    return canonical_json(payload.model_dump(mode="json"))


def is_unpaid_handover(payload: Payload, payment_mode: str) -> bool:
    """A link that was sent is no payment, so only PREPAID counts (E7)."""
    leaves_it = isinstance(payload, Reattempt) and payload.note == SECURITY_NOTE
    return leaves_it and payment_mode != "PREPAID"


def why_not_now(payload: Payload, now: datetime) -> str | None:
    """A reason code when the action is no longer valid, else None."""
    if not isinstance(payload, Reattempt):
        return None
    local = to_ist(now)
    if payload.date < local.date():
        return "date_past"
    if payload.date > local.date() + timedelta(days=MAX_DAYS_AHEAD):
        return "date_too_far"
    if payload.date.weekday() == _SUNDAY:
        return "sunday"
    if payload.date == local.date() and local.time() >= SLOT_ENDS[payload.slot]:
        return "slot_over"
    return None
