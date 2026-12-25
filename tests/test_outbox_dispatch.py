"""One confirmed write against a TMS that fails in every way we know."""

import asyncio
from collections.abc import Callable
from datetime import timedelta
from typing import Any

import pytest
from sqlalchemy import select, update

from app.core.rules import AddressChange, PaymentChange, Return, Slot
from app.db.models import Case, Conversation, Message, Outbox, TmsCall
from app.outbox.enqueue import Enqueued, Refused
from app.tms.types import Action, Lane
from fake_tms.app import Shipment as FakeShipment
from fake_tms.app import TmsError
from fake_tms.faults import Fault
from tests.conftest import FakeClock
from tests.world import World

BUDGET = 15.0


def reject(world: World, code: str, when: Callable[[dict[str, Any]], bool]) -> None:
    """Make the TMS refuse some re-attempts for its own reasons."""
    real = world.tms._reattempt

    def picky(shipment: FakeShipment, body: dict[str, Any]) -> tuple[str, str]:
        if when(body):
            raise TmsError(422, code, "refused by the test")
        return real(shipment, body)

    world.tms._reattempt = picky  # type: ignore[method-assign]


async def test_a_confirmed_slot_is_booked_once_and_told_once(world: World) -> None:
    chat = await world.open_chat(await world.tenant())
    write = await world.enqueue(chat, world.slot(1))
    assert world.traffic(chat.awb) == [], "nothing may be sent before the write is stored"

    done = await world.dispatch(write)

    assert done.state == "SUCCEEDED"
    assert world.traffic(chat.awb) == ["read", "reattempt"]
    assert world.tms.bookings(chat.awb) == 1
    row = await world.write_row(write)
    assert (row.ever_uncertain, row.dispatches, row.receipt["via"]) == (False, 1, "reply")
    assert row.receipt["next_attempt"] == {"date": "2026-12-23", "slot": "evening"}
    assert (await world.chat_row(chat)).state == "RESOLVED"
    told = await world.outcome(write)
    assert told == "Done. Your delivery is scheduled for Wed 23 Dec, evening."
    assert await world.outcome(write) == told, "a lost response can be collected again"
    assert (await world.dispatch(write)).state == "SUCCEEDED"
    assert await world.count(Message, Message.kind == "outcome") == 1
    assert len(world.traffic(chat.awb)) == 2, "a finished write causes no more calls"


@pytest.mark.parametrize("fault", [Fault.DROP_AFTER, Fault.ERROR_AFTER, Fault.SLOW])
async def test_saved_but_unconfirmed_is_verified_without_a_second_post(
    world: World, fake_clock: FakeClock, fault: Fault
) -> None:
    chat = await world.open_chat(await world.tenant())
    write = await world.enqueue(chat, world.slot())
    world.tms.faults.next("write", fault)
    started = fake_clock.monotonic()

    done = await world.dispatch(write)

    assert done.state == "SUCCEEDED"
    assert fake_clock.monotonic() - started < BUDGET
    assert world.traffic(chat.awb) == ["read", "reattempt", "read"]
    assert world.tms.bookings(chat.awb) == 1
    row = await world.write_row(write)
    assert (row.ever_uncertain, row.receipt["via"]) == (True, "read")


async def test_failed_before_saving_is_repeated_with_the_same_key(
    world: World, fake_clock: FakeClock
) -> None:
    chat = await world.open_chat(await world.tenant())
    write = await world.enqueue(chat, world.slot())
    world.tms.faults.next("write", Fault.ERROR_BEFORE, Fault.ERROR_BEFORE)
    started = fake_clock.monotonic()

    assert (await world.dispatch(write)).state == "SUCCEEDED"

    assert fake_clock.monotonic() - started < BUDGET
    posts = [call for call in world.tms.calls_log if call.method == "POST"]
    assert len(posts) == 3
    assert {call.key for call in posts} == {(await world.write_row(write)).idempotency_key}
    traffic = world.traffic(chat.awb)
    assert all(traffic[i - 1] == "read" for i, name in enumerate(traffic) if name == "reattempt")
    assert world.tms.bookings(chat.awb) == 1


async def test_a_read_failure_while_verifying_does_not_cause_a_resend(world: World) -> None:
    chat = await world.open_chat(await world.tenant())
    write = await world.enqueue(chat, world.slot())
    world.tms.faults.next("write", Fault.DROP_AFTER)
    world.tms.faults.next("read", None, Fault.ERROR_BEFORE, Fault.ERROR_BEFORE)

    assert (await world.dispatch(write)).state == "SUCCEEDED"
    assert world.traffic(chat.awb) == ["read", "reattempt", "read", "read", "read"]


async def test_a_long_retry_after_is_respected_and_leaves_no_doubt(
    world: World, fake_clock: FakeClock
) -> None:
    chat = await world.open_chat(await world.tenant())
    write = await world.enqueue(chat, world.slot())
    world.tms.faults.retry_after = 120
    world.tms.faults.next("write", Fault.RATE_LIMIT)
    started = fake_clock.monotonic()

    waiting = await world.dispatch(write)

    assert waiting.state == "UNRESOLVED"
    assert waiting.retry_after is not None
    assert waiting.retry_after >= 60
    assert fake_clock.monotonic() - started < BUDGET
    assert not (await world.write_row(write)).ever_uncertain, "a 429 saved nothing"
    calls = len(world.tms.calls_log)
    assert (await world.dispatch(write)).state == "UNRESOLVED"
    assert len(world.tms.calls_log) == calls, "the key must stay paused"

    fake_clock.advance(121)
    assert (await world.dispatch(write)).state == "SUCCEEDED"
    assert world.tms.bookings(chat.awb) == 1


async def test_t16_rejected_slot_then_another_slot(world: World) -> None:
    chat = await world.open_chat(await world.tenant())
    reject(world, "BAD_SLOT", lambda body: body["slot"] == "morning")
    first = await world.enqueue(chat, world.slot(1, Slot.MORNING))
    refused = await world.dispatch(first)
    assert (refused.state, refused.reason) == ("FAILED", "BAD_SLOT")
    assert world.traffic(chat.awb).count("reattempt") == 1, "a definite no is not repeated"
    assert (await world.chat_row(chat)).state == "COLLECTING"

    second = await world.enqueue(chat, world.slot(2, Slot.EVENING))
    assert (await world.dispatch(second)).state == "SUCCEEDED"

    rows = [await world.write_row(first), await world.write_row(second)]
    assert [row.revision for row in rows] == [1, 2]
    assert rows[0].idempotency_key != rows[1].idempotency_key
    assert world.tms.bookings(chat.awb) == 1


async def test_a_later_4xx_does_not_erase_the_doubt(world: World, fake_clock: FakeClock) -> None:
    chat = await world.open_chat(await world.tenant())
    write = await world.enqueue(chat, world.slot())
    world.tms.faults.next("write", Fault.ERROR_BEFORE)
    reject(world, "BAD_DATE", lambda _body: True)

    assert (await world.dispatch(write)).state == "UNRESOLVED"
    row = await world.write_row(write)
    assert (row.state, row.rejected_code) == ("UNCERTAIN", "BAD_DATE")
    again = await world.confirm(await world.propose(chat, world.slot(2)))
    assert again == Refused("conflicting_write")

    posts = world.traffic(chat.awb).count("reattempt")
    fake_clock.advance(60)
    settled = await world.dispatch(write)
    assert (settled.state, settled.reason) == ("REVIEW", "in_doubt")
    assert world.traffic(chat.awb).count("reattempt") == posts, "only reads look into this"
    another = await world.confirm(await world.propose(chat, world.slot(2)))
    assert isinstance(another, Refused), "time alone proves nothing, so the guard stays"


async def test_an_old_receipt_for_another_slot_is_not_success(world: World) -> None:
    chat = await world.open_chat(await world.tenant())
    write = await world.enqueue(chat, world.slot(1, Slot.EVENING))
    key = (await world.write_row(write)).idempotency_key
    owner = world.tms.tenants["fake-key"]
    old = owner.shipments[chat.awb].result()
    old |= {
        "status": "REATTEMPT_SCHEDULED",
        "next_attempt": {"date": "2026-12-24", "slot": "morning"},
    }
    owner.replies[key] = old

    done = await world.dispatch(write)

    # The receipt was for another slot, but the parcel shows none. So nobody can say what is true.
    assert (done.state, done.reason) == ("REVIEW", "in_doubt")
    assert world.traffic(chat.awb) == ["read", "reattempt", "read"]
    assert (await world.chat_row(chat)).state == "NEEDS_HUMAN"


async def test_somebody_elses_booking_is_never_claimed_as_ours(world: World) -> None:
    chat = await world.open_chat(await world.tenant())
    write = await world.enqueue(chat, world.slot())
    owner = world.tms.tenants["fake-key"]
    world.tms.faults.next("write", Fault.ERROR_BEFORE)
    world.tms.faults.next("read", None, Fault.ERROR_BEFORE, None)
    real = world.tms.receive

    def receive(method: str, path: str, awb: str | None, key: str | None) -> Any:
        call = real(method, path, awb, key)
        if call.fault is Fault.ERROR_BEFORE and method == "POST":
            body = {"date": "2026-12-24", "slot": "morning"}
            world.tms.write(owner, chat.awb, "reattempt", body, "another-system")
        return call

    world.tms.receive = receive  # type: ignore[method-assign]
    done = await world.dispatch(write)
    assert (done.state, done.reason) == ("REVIEW", "conflicting_evidence")
    assert world.tms.bookings(chat.awb) == 1


async def test_an_outage_ends_with_a_person_and_keeps_the_guard(
    world: World, fake_clock: FakeClock
) -> None:
    chat = await world.open_chat(await world.tenant())
    write = await world.enqueue(chat, world.slot())
    world.tms.faults.next("write", Fault.ERROR_BEFORE)
    world.tms.faults.next("read", None)
    leader = await world.lead()
    started = fake_clock.now()
    reconciler = world.services.reconciler
    real = world.tms.receive

    def receive(method: str, path: str, awb: str | None, key: str | None) -> Any:
        call = real(method, path, awb, key)
        if method == "POST":
            world.tms.faults.outage = Fault.ERROR_BEFORE  # everything fails from here on
        return call

    world.tms.receive = receive  # type: ignore[method-assign]
    assert (await world.dispatch(write)).state == "UNRESOLVED"
    while (await world.write_row(write)).state != "REVIEW":
        fake_clock.advance(60)
        await reconciler.run_due(leader)
        assert fake_clock.now() - started < timedelta(minutes=45)

    assert fake_clock.now() - started >= timedelta(minutes=15)
    assert (await world.chat_row(chat)).unresolved_reason == "unresolved"
    assert await world.outcome(write) == "We could not confirm this yet. Our team is checking it."
    world.tms.faults.outage = None
    later = await world.confirm(await world.propose(chat, world.slot(2)))
    assert isinstance(later, Refused)
    assert world.tms.bookings(chat.awb) == 0


async def test_an_unreachable_tms_is_not_called_uncertain(world: World) -> None:
    chat = await world.open_chat(await world.tenant())
    write = await world.enqueue(chat, world.slot())
    world.tms.faults.outage = Fault.UNREACHABLE
    waiting = await world.dispatch(write)
    row = await world.write_row(write)
    assert waiting.state == "UNRESOLVED"
    assert (row.state, row.ever_uncertain, row.dispatches) == ("PENDING", False, 0)


async def test_a_dead_key_needs_a_person(world: World) -> None:
    chat = await world.open_chat(await world.tenant())
    write = await world.enqueue(chat, world.slot())
    del world.tms.tenants["fake-key"]
    done = await world.dispatch(write)
    assert done.state == "REVIEW"
    assert world.traffic(chat.awb) == ["read"]


async def test_a_parcel_already_handled_elsewhere_is_not_booked_again(world: World) -> None:
    chat = await world.open_chat(await world.tenant())
    write = await world.enqueue(chat, world.slot())
    owner = world.tms.tenants["fake-key"]
    world.tms.write(
        owner, chat.awb, "reattempt", {"date": "2026-12-24", "slot": "morning"}, "elsewhere"
    )
    done = await world.dispatch(write)
    assert (done.state, done.reason) == ("REVIEW", "not_waiting")
    assert world.traffic(chat.awb) == ["read"]


async def test_the_day_can_pass_between_the_yes_and_the_request(
    world: World, fake_clock: FakeClock
) -> None:
    chat = await world.open_chat(await world.tenant())
    write = await world.enqueue(chat, world.slot(0, Slot.EVENING))
    fake_clock.advance(3 * 3600)  # 17:30 becomes 20:30 IST
    done = await world.dispatch(write)
    assert (done.state, done.reason) == ("CANCELLED", "slot_over")
    assert "reattempt" not in world.traffic(chat.awb)
    assert isinstance(await world.confirm(await world.propose(chat, world.slot(1))), Enqueued)


async def test_address_and_payment_need_a_separate_booking(world: World) -> None:
    chat = await world.open_chat(await world.tenant())
    address = AddressChange(
        line1="Flat 2, Synthetic Road", landmark="Test Temple", city="Testville", pincode="999002"
    )
    for payload, action, event in (
        (address, Action.ADDRESS, "ADDRESS_UPDATED"),
        (PaymentChange(), Action.PAYMENT_MODE, "PAYMENT_LINK_SENT"),
    ):
        world.tms.faults.next("write", Fault.DROP_AFTER)
        write = await world.enqueue(chat, payload, action)
        assert (await world.dispatch(write)).state == "SUCCEEDED"
        assert world.tms.effects(chat.awb)[event] == 1
        assert (await world.chat_row(chat)).state == "COLLECTING"
        assert "Synthetic" not in str((await world.write_row(write)).receipt)
    assert (await world.dispatch(await world.enqueue(chat, world.slot()))).state == "SUCCEEDED"
    assert world.tms.bookings(chat.awb) == 1


async def test_an_unserved_pincode_can_be_corrected(world: World) -> None:
    chat = await world.open_chat(await world.tenant())
    address = AddressChange(line1="Flat 2", landmark="Test Temple", city="X", pincode="999009")
    first = await world.dispatch(await world.enqueue(chat, address, Action.ADDRESS))
    assert (first.state, first.reason) == ("FAILED", "NOT_SERVICEABLE")
    fixed = address.model_copy(update={"pincode": "999001"})
    second = await world.dispatch(await world.enqueue(chat, fixed, Action.ADDRESS))
    assert second.state == "SUCCEEDED"


async def test_a_return_blocks_a_booking_although_the_tms_would_take_it(world: World) -> None:
    chat = await world.open_chat(await world.tenant())
    write = await world.enqueue(chat, Return(reason="CUSTOMER_REFUSED"), Action.RTO)
    assert (await world.dispatch(write)).state == "SUCCEEDED"
    async with world.engine.begin() as connection:  # even if a bug reopened chat and case
        await connection.execute(update(Conversation).values(state="COLLECTING"))
        await connection.execute(update(Case).values(status="open"))
    answer = await world.confirm(await world.propose(chat, world.slot()))
    assert answer == Refused("conflicting_write")
    assert world.tms.effects(chat.awb) == {"DELIVERY_FAILED": 1, "RTO_CONFIRMED": 1}


async def test_finished_writes_are_sampled_for_drift(world: World, fake_clock: FakeClock) -> None:
    chat = await world.open_chat(await world.tenant())
    assert (await world.dispatch(await world.enqueue(chat, world.slot()))).state == "SUCCEEDED"
    leader = await world.lead()
    assert await world.services.reconciler.sample_drift(leader) is None, "too early"
    world.tms.write(
        world.tms.tenants["fake-key"],
        chat.awb,
        "reattempt",
        {"date": "2026-12-24", "slot": "morning"},
        "elsewhere",
    )
    fake_clock.advance(700)
    assert await world.services.reconciler.sample_drift(leader) == "changed"
    assert "drift_found" in await world.events(chat.shipment_id)
    assert await world.count(Outbox, Outbox.state == "SUCCEEDED") == 1, "reported, not repaired"
    assert await world.services.reconciler.sample_drift(leader) is None
    assert world.tms.bookings(chat.awb) == 2, "we sent nothing to fix it"


async def test_background_work_uses_its_own_lane(world: World, fake_clock: FakeClock) -> None:
    chat = await world.open_chat(await world.tenant())
    write = await world.enqueue(chat, world.slot())
    fake_clock.advance(60)
    assert (await world.dispatch(write, lane=Lane.RECONCILE)).state == "SUCCEEDED"


async def test_a_long_error_code_still_ends_the_write(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    code = "DELIVERY_WINDOW_NOT_AVAILABLE_FOR_THIS_PINCODE_ON_A_HOLIDAY_AAAA"
    assert len(code) == 64, "the longest code that the client accepts"

    def refuse(*_args: Any) -> None:
        raise TmsError(422, code, "no")

    chat = await world.open_chat(await world.tenant())
    write = await world.enqueue(chat, world.slot())
    monkeypatch.setattr(world.tms, "_reattempt", refuse)
    done = await world.dispatch(write)
    assert (done.state, done.reason) == ("FAILED", code)
    assert (await world.chat_row(chat)).state == "COLLECTING"


async def test_a_rush_of_new_chats_does_not_starve_an_older_booking(
    world: World, fake_clock: FakeClock
) -> None:
    tenant, leader = await world.tenant(), await world.lead()
    chat, busy = await world.open_chat(tenant), world.new_ndr(tenant)
    write = await world.enqueue(chat, world.slot())

    async def opener() -> None:
        while True:
            await world.services.client.shipment(tenant.credential, busy, lane=Lane.START)

    crowd = [asyncio.create_task(opener()) for _ in range(3)]
    minutes = 0
    while (await world.write_row(write)).state == "PENDING" and minutes < 10:
        due, minutes = fake_clock.monotonic() + 60, minutes + 1
        await world.services.reconciler.run_due(leader)
        while fake_clock.monotonic() < due:
            await asyncio.sleep(0.001)
    assert not any(task.done() for task in crowd), "the key was busy all the time"
    for task in crowd:
        task.cancel()
    assert (await world.write_row(write)).state == "SUCCEEDED"
    assert world.tms.bookings(chat.awb) == 1


async def test_retries_in_an_outage_leave_live_customers_their_calls(
    world: World, fake_clock: FakeClock
) -> None:
    tenant, leader = await world.tenant(), await world.lead()
    for _ in range(3):
        await world.enqueue(await world.open_chat(tenant), world.slot())
    fake_clock.advance(600)
    world.tms.faults.next("write", *[Fault.ERROR_BEFORE] * 100)
    await world.services.reconciler.run_due(leader)
    async with world.engine.connect() as connection:
        lanes = set(await connection.scalars(select(TmsCall.lane)))
    assert lanes == {Lane.START}


async def test_a_pause_of_the_key_during_the_last_checks_holds_the_booking_back(
    world: World, fake_clock: FakeClock, monkeypatch: pytest.MonkeyPatch
) -> None:
    chat = await world.open_chat(await world.tenant())
    write, client = await world.enqueue(chat, world.slot()), world.services.client
    reserve, slots, paused_at = client.reserve, 0, fake_clock.monotonic()

    async def then_pause(*args: Any, **options: Any) -> Any:
        nonlocal slots
        slot, slots = await reserve(*args, **options), slots + 1
        if slots == 2:  # the read had the first one. A 429 of another call pauses the key now
            await client._limiter.cool_down(chat.tenant.credential.id, 5)
        return slot

    monkeypatch.setattr(client, "reserve", then_pause)
    assert (await world.dispatch(write)).state == "SUCCEEDED"
    sent = [call.at for call in world.tms.calls_log if call.method == "POST"]
    assert len(sent) == 1
    assert sent[0] >= paused_at + 5
