"""Did our write really happen? Compare the shipment now with the shipment before.

A 200 is not enough: the TMS answers a reused key with its first reply (E3), and a second
booking is accepted (E4). So after any doubt we need the exact fields and exactly one new
timeline event of our kind since the snapshot taken before the first request.
"""

import unicodedata
from collections import Counter
from collections.abc import Callable
from datetime import datetime
from enum import StrEnum
from typing import Any

from app.core.rules import AddressChange, Payload, Reattempt, is_unpaid_handover
from app.crypto import canonical_json
from app.tms.types import Action, Address, ShipmentState, ShipmentView

Digest = Callable[[bytes], str]

_EVENT = {
    Action.REATTEMPT: "REATTEMPT_SCHEDULED",
    Action.RTO: "RTO_CONFIRMED",
    Action.ADDRESS: "ADDRESS_UPDATED",
    Action.PAYMENT_MODE: "PAYMENT_LINK_SENT",
}
# Someone else changed the delivery itself. Our snapshot no longer describes this parcel.
_DELIVERY_EVENTS = frozenset({"REATTEMPT_SCHEDULED", "RTO_CONFIRMED", "DELIVERY_FAILED"})
_WAITING = "NDR"


class Verdict(StrEnum):
    APPLIED = "applied"
    NOT_APPLIED = "not_applied"
    CONFLICT = "conflict"


def snapshot(view: ShipmentView, digest: Digest) -> dict[str, Any]:
    """What to remember from before the first request. The address only as a digest."""
    return {
        "status": view.status,
        "payment_mode": view.payment_mode,
        "next_attempt": _next_attempt(view),
        "opted_out": view.opted_out,
        "address": digest(canonical_json(_address(view.address))),
        "events": dict(Counter(event.event for event in view.timeline)),
    }


def why_not_eligible(action: Action, payload: Payload, view: ShipmentView) -> str | None:
    """A reason code when the TMS shows that this action does not fit the parcel any more."""
    if view.opted_out:
        return "opted_out"
    if view.status != _WAITING:
        return "not_waiting"
    if action is Action.PAYMENT_MODE and view.payment_mode != "COD":
        return "already_prepaid"
    if is_unpaid_handover(payload, view.payment_mode):
        return "not_paid"
    return None


def fields_match(action: Action, payload: Payload, state: ShipmentState) -> bool:
    """Does this reply or read show exactly the confirmed action?"""
    if action is Action.OPT_OUT:
        return state.opted_out
    if isinstance(payload, Reattempt):
        wanted = {"date": payload.date.isoformat(), "slot": payload.slot.value}
        return state.status == "REATTEMPT_SCHEDULED" and _next_attempt(state) == wanted
    if isinstance(payload, AddressChange):
        return _address(state.address) == _address(Address(**payload.model_dump()))
    if action is Action.PAYMENT_MODE:
        return state.payment_mode in ("PREPAID_PENDING", "PREPAID")
    return state.status == "RTO_CONFIRMED"


def compare(
    action: Action, payload: Payload, before: dict[str, Any], view: ShipmentView, digest: Digest
) -> Verdict:
    if action is Action.OPT_OUT:
        return Verdict.APPLIED if view.opted_out else Verdict.NOT_APPLIED
    after = snapshot(view, digest)
    added = Counter(after["events"])
    added.subtract(before["events"])
    ours = _EVENT[action]
    if fields_match(action, payload, view) and added[ours] == 1:
        return Verdict.APPLIED
    others = _DELIVERY_EVENTS - {ours}
    fields = ["status", "payment_mode", "next_attempt"]
    if action is Action.ADDRESS:
        fields.append("address")  # somebody else's correction, which ours would overwrite
    untouched = all(before[name] == after[name] for name in fields)
    if added[ours] == 0 and not any(added[name] for name in others) and untouched:
        return Verdict.NOT_APPLIED
    return Verdict.CONFLICT


OTHER, SAME_AS_BEFORE = "different", "unchanged"


def seen_instead(action: Action, state: ShipmentState, found: str, now: datetime) -> dict[str, Any]:
    """What a read showed that did not prove our write. For the person who has to look at it."""
    return {**receipt(action, state, "read"), "finding": found, "read_at": now.isoformat()}


def receipt(action: Action, state: ShipmentState, via: str) -> dict[str, Any]:
    """Masked proof to keep. No address and no payment link."""
    return {
        "action": action.value,
        "status": state.status,
        "payment_mode": state.payment_mode,
        "next_attempt": _next_attempt(state),
        "opted_out": state.opted_out,
        "via": via,
    }


def _next_attempt(state: ShipmentState) -> dict[str, str] | None:
    if state.next_attempt is None:
        return None
    return {"date": state.next_attempt.date.isoformat(), "slot": state.next_attempt.slot}


def _address(address: Address) -> dict[str, str]:
    return {
        name: unicodedata.normalize("NFC", value or "").strip()
        for name, value in address.model_dump().items()
    }
