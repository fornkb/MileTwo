"""What a read says about a write whose answer got lost."""

from hashlib import sha256

import pytest

from app.core.rules import AddressChange, Reattempt, Slot
from app.outbox.effects import Verdict, compare, snapshot
from app.tms.types import Action, Address, ShipmentView, TimelineEvent
from tests.eval_world import december

NEW = AddressChange(line1="Flat 0", landmark="Test Temple", city="Testville", pincode="999001")
BEFORE = ShipmentView(
    awb="A",
    status="NDR",
    address=Address(line1="Old House"),
    timeline=[],
    payment_mode="COD",
    opted_out=False,
    next_attempt=None,
)


def digest(raw: bytes) -> str:
    return sha256(raw).hexdigest()


def verdict(after: ShipmentView) -> Verdict:
    return compare(Action.ADDRESS, NEW, snapshot(BEFORE, digest), after, digest)


def test_an_unchanged_parcel_shows_no_effect() -> None:
    assert verdict(BEFORE) is Verdict.NOT_APPLIED


def test_our_address_with_its_event_is_our_change() -> None:
    done = {
        "address": Address(**NEW.model_dump()),
        "timeline": [TimelineEvent(event="ADDRESS_UPDATED", at=december(21))],
    }
    assert verdict(BEFORE.model_copy(update=done)) is Verdict.APPLIED


@pytest.mark.parametrize("line1", ["Somebody Else 7", "Flat 0"])
def test_an_address_that_changed_without_an_event_is_not_overwritten(line1: str) -> None:
    after = BEFORE.model_copy(update={"address": Address(line1=line1)})
    assert verdict(after) is Verdict.CONFLICT


def test_another_address_says_nothing_about_a_booking() -> None:
    slot = Reattempt(date=december(22).date(), slot=Slot.EVENING)
    after = BEFORE.model_copy(update={"address": Address(line1="Somebody Else 7")})
    said = compare(Action.REATTEMPT, slot, snapshot(BEFORE, digest), after, digest)
    assert said is Verdict.NOT_APPLIED
