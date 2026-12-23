"""STOP and a human takeover while a write is waiting, in flight or uncertain."""

import asyncio
from typing import Any

import pytest
from sqlalchemy import update

import app.jobs.runner as runner
from app.core.events import record_event
from app.db.models import Conversation, Message, OptOut
from app.safety.suppression import Stopped
from fake_tms.app import TmsError
from fake_tms.faults import Fault
from tests.conftest import FakeClock
from tests.test_jobs_sleep import opened
from tests.world import Chat, World


async def test_stop_before_the_request_cancels_it(world: World) -> None:
    chat = await world.open_chat(await world.tenant())
    write = await world.enqueue(chat, world.slot())
    stopped = await world.stop(chat)
    assert stopped.acknowledge
    assert stopped.opt_out_id is not None
    assert (await world.dispatch(write)).state == "CANCELLED"
    assert (await world.dispatch(stopped.opt_out_id)).state == "SUCCEEDED"
    assert world.traffic(chat.awb) == ["opt-out"]
    assert await world.outcome(write) is None
    assert (await world.chat_row(chat)).state == "OPTED_OUT"


async def test_stop_while_a_booking_is_uncertain_only_verifies(
    world: World, fake_clock: FakeClock
) -> None:
    chat = await world.open_chat(await world.tenant())
    write = await world.enqueue(chat, world.slot())
    world.tms.faults.next("write", Fault.DROP_AFTER)
    world.tms.faults.next("read", None, *[Fault.ERROR_BEFORE] * 6)
    assert (await world.dispatch(write)).state == "UNRESOLVED"

    stopped = await world.stop(chat)
    assert stopped.acknowledge
    fake_clock.advance(60)
    world.tms.faults._queue.clear()
    await world.services.reconciler.run_due(await world.lead())

    assert (await world.write_row(write)).state == "SUCCEEDED"
    assert world.traffic(chat.awb).count("reattempt") == 1
    assert await world.outcome(write) is None, "silence after STOP, whatever the TMS did"
    assert await world.count(Message, Message.kind == "outcome") == 0
    assert "effect_after_stop" in await world.events(chat.shipment_id)
    assert (await world.chat_row(chat)).state == "OPTED_OUT"


async def test_stop_after_a_request_that_saved_nothing_never_sends_it_again(
    world: World, fake_clock: FakeClock
) -> None:
    chat = await world.open_chat(await world.tenant())
    write = await world.enqueue(chat, world.slot())
    world.tms.faults.next("write", Fault.ERROR_BEFORE)
    world.tms.faults.next("read", None, *[Fault.ERROR_BEFORE] * 6)
    assert (await world.dispatch(write)).state == "UNRESOLVED"
    await world.stop(chat)
    world.tms.faults._queue.clear()
    leader = await world.lead()
    for _ in range(3):
        fake_clock.advance(60)
        await world.services.reconciler.run_due(leader)
    row = await world.write_row(write)
    assert (row.state, row.failure) == ("FAILED", "opted_out")
    assert world.traffic(chat.awb).count("reattempt") == 1
    assert world.tms.bookings(chat.awb) == 0


async def test_a_takeover_stops_resends_and_automatic_messages(
    world: World, fake_clock: FakeClock
) -> None:
    chat = await world.open_chat(await world.tenant())
    write = await world.enqueue(chat, world.slot())
    world.tms.faults.next("write", Fault.ERROR_BEFORE)
    world.tms.faults.next("read", None, *[Fault.ERROR_BEFORE] * 6)
    assert (await world.dispatch(write)).state == "UNRESOLVED"
    async with world.engine.begin() as connection:
        await connection.execute(update(Conversation).values(owner="HUMAN", operator_id="op-1"))
    world.tms.faults._queue.clear()
    leader = await world.lead()
    while (await world.write_row(write)).state != "REVIEW":
        fake_clock.advance(60)
        await world.services.reconciler.run_due(leader)
    assert world.traffic(chat.awb).count("reattempt") == 1
    assert await world.count(Message, Message.kind == "outcome") == 0


async def test_a_customer_who_opted_out_at_the_tms_is_silent_here_too(world: World) -> None:
    chat = await world.open_chat(await world.tenant())
    write = await world.enqueue(chat, world.slot())
    world.tms.write(world.tms.tenants["fake-key"], chat.awb, "opt-out", {}, "elsewhere")
    done = await world.dispatch(write)
    assert (done.state, done.reason) == ("CANCELLED", "opted_out")
    assert await world.count(OptOut, OptOut.origin == "tms") >= 1
    assert await world.outcome(write) is None
    assert not (await world.stop(chat)).acknowledge, "already silent, so no message at all"


async def test_the_opt_out_itself_survives_a_long_outage(
    world: World, fake_clock: FakeClock
) -> None:
    chat = await world.open_chat(await world.tenant())
    stopped = await world.stop(chat)
    assert stopped.opt_out_id is not None
    world.tms.faults.outage = Fault.ERROR_BEFORE
    leader = await world.lead()
    for _ in range(45):
        fake_clock.advance(60)
        await world.services.reconciler.run_due(leader)
    row = await world.write_row(stopped.opt_out_id)
    assert row.state == "UNCERTAIN", "it keeps trying, slowly"
    assert await world.count(OptOut, OptOut.tms_sync == "alert") == 1
    assert (await world.events(chat.shipment_id)).count("opt_out_sync_alert") == 1

    world.tms.faults.outage = None
    fake_clock.advance(3600)
    await world.services.reconciler.run_due(leader)
    assert (await world.write_row(stopped.opt_out_id)).state == "SUCCEEDED"
    assert await world.count(OptOut, OptOut.tms_sync == "synced") == 1


async def test_a_refusal_because_the_customer_already_opted_out_is_checked_not_alarmed(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    chat = await world.open_chat(await world.tenant())
    stopped = await world.stop(chat)
    assert stopped.opt_out_id is not None
    world.tms.write(world.tms.tenants["fake-key"], chat.awb, "opt-out", {}, "somebody else")

    def refuse(*_args: Any) -> Any:
        raise TmsError(409, "OPTED_OUT", "already done")

    monkeypatch.setattr(world.tms, "_opt_out", refuse)
    assert (await world.dispatch(stopped.opt_out_id)).state == "SUCCEEDED"
    assert await world.count(OptOut, OptOut.tms_sync == "synced") == 1


# --- Races


async def two_parcels(world: World) -> tuple[Chat, Chat]:
    """One customer, two parcels, two chats."""
    tenant = await world.tenant()
    one, two = (world.new_ndr(tenant, phone="9000000001") for _ in range(2))
    return await world.open_chat(tenant, one), await world.open_chat(tenant, two)


@pytest.mark.parametrize("on_other_parcel", [False, True], ids=["same-parcel", "other-parcel"])
async def test_stop_during_the_wait_for_a_call_slot_prevents_the_booking(
    world: World,
    fake_clock: FakeClock,
    monkeypatch: pytest.MonkeyPatch,
    on_other_parcel: bool,
) -> None:
    chat, other = await two_parcels(world)
    write = await world.enqueue(chat, world.slot())
    # The read before the booking gets the last slot. The booking has to wait 5 seconds.
    await world.use_up_calls(chat.tenant, 26, seconds_ago=56)
    really_sleep, stops = fake_clock.sleep, list[Stopped]()

    async def sleep(seconds: float) -> None:
        if not stops and world.traffic(chat.awb) == ["read"]:
            stops.append(await world.stop(other if on_other_parcel else chat))
        await really_sleep(seconds)

    monkeypatch.setattr(fake_clock, "sleep", sleep)
    done = await world.dispatch(write)
    assert [stop.acknowledge for stop in stops] == [True], "the STOP came during the wait"
    assert (done.state, done.reason) == ("CANCELLED", "suppressed")
    assert world.tms.bookings(chat.awb) == 0
    assert world.traffic(chat.awb) == ["read"]
    assert (await world.chat_row(chat)).state == "OPTED_OUT"


@pytest.mark.parametrize("booked", [False, True], ids=["not-booked", "booked"])
async def test_an_opt_out_seen_while_checking_an_uncertain_booking_counts(
    world: World, fake_clock: FakeClock, booked: bool
) -> None:
    """The customer told the courier, not us, while we did not know if the booking worked."""
    chat = await world.open_chat(await world.tenant())
    write = await world.enqueue(chat, world.slot())
    world.tms.faults.next("write", Fault.DROP_AFTER if booked else Fault.ERROR_BEFORE)
    world.tms.faults.next("read", None, *[Fault.ERROR_BEFORE] * 6)
    assert (await world.dispatch(write)).state == "UNRESOLVED"
    world.tms.write(world.tms.tenants["fake-key"], chat.awb, "opt-out", {}, "somebody-else")
    world.tms.faults._queue.clear()
    fake_clock.advance(60)

    done = await world.dispatch(write)
    assert done.state == ("SUCCEEDED" if booked else "FAILED")
    assert world.traffic(chat.awb).count("reattempt") == 1, "never sent again"
    assert await world.outcome(write) is None
    assert await world.count(Message, Message.kind == "outcome") == 0
    assert await world.count(OptOut, OptOut.origin == "tms") > 0
    assert (await world.chat_row(chat)).state == "OPTED_OUT"


async def test_an_opt_out_seen_right_after_a_failure_prevents_the_resend(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    chat = await world.open_chat(await world.tenant())
    write = await world.enqueue(chat, world.slot())
    receive = world.tms.receive

    def and_then_opt_out(method: str, *rest: Any) -> Any:
        call = receive(method, *rest)
        if method == "POST":
            monkeypatch.setattr(world.tms, "receive", receive)
            world.tms.write(world.tms.tenants["fake-key"], chat.awb, "opt-out", {}, "other")
        return call

    monkeypatch.setattr(world.tms, "receive", and_then_opt_out)
    world.tms.faults.next("write", Fault.ERROR_BEFORE)
    await world.dispatch(write)
    assert world.traffic(chat.awb).count("reattempt") == 1
    assert world.tms.bookings(chat.awb) == 0
    assert await world.count(OptOut, OptOut.origin == "tms") > 0


async def test_a_chat_silenced_through_another_parcel_does_not_stay_open(world: World) -> None:
    chat, other = await two_parcels(world)
    write = await world.enqueue(chat, world.slot())
    await world.stop(other)
    assert (await world.dispatch(write)).state == "CANCELLED"
    row = await world.chat_row(chat)
    assert (row.state, row.outcome) == ("OPTED_OUT", "opted_out")


async def test_stop_and_a_late_job_do_not_block_each_other(
    world: World, fake_clock: FakeClock, monkeypatch: pytest.MonkeyPatch
) -> None:
    """After a sleep the worker holds the job and stores an event about the same parcel."""
    chat, leader = await opened(world), await world.lead()
    fake_clock.advance(130 * 60)
    claimed = asyncio.Event()

    async def slow_event(*args: Any, **data: Any) -> None:
        claimed.set()
        await asyncio.sleep(0.3)  # long enough for the STOP to lock the parcel
        await record_event(*args, **data)

    monkeypatch.setattr(runner, "record_event", slow_event)

    async def stop() -> bool:
        await claimed.wait()
        return (await world.stop(chat)).acknowledge

    _, acknowledged = await asyncio.gather(world.services.jobs.run_due(leader), stop())
    assert acknowledged
    assert await world.messages(chat) == []
    assert (await world.chat_row(chat)).state == "OPTED_OUT"
