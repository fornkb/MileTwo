"""STOP and a human takeover while a write is waiting, in flight or uncertain."""

from sqlalchemy import update

from app.db.models import Conversation, Message, OptOut
from fake_tms.faults import Fault
from tests.conftest import FakeClock
from tests.world import World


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
