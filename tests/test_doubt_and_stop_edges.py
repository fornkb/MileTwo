"""Edges around a doubtful change and an opt-out at the courier. Found by a review."""

from collections.abc import AsyncIterator
from typing import Any
from uuid import UUID

import pytest
from sqlalchemy import select, update
from sqlalchemy.engine import URL

from app.core.locks import lock_shipment
from app.core.tenants import Source
from app.db.engine import short_transaction
from app.db.models import Conversation, Event, Job
from app.safety.suppression import heed_tms_stop, is_suppressed
from app.tms.types import Lane
from fake_tms.faults import Fault
from tests.conftest import FakeClock
from tests.eval_world import JudgeWorld
from tests.test_outbox_recheck import REFUSED, hide_the_result
from tests.test_recipient_change import change
from tests.world import World


@pytest.fixture
async def judge(database: URL) -> AsyncIterator[JudgeWorld]:
    async with JudgeWorld.running(database) as world:
        yield world


async def reason(world: JudgeWorld, chat: str) -> tuple[str, str | None]:
    async with world.engine.connect() as connection:
        query = select(Conversation).where(Conversation.id == UUID(chat))
        row = (await connection.execute(query)).one()
        return row.state, row.unresolved_reason


@pytest.mark.parametrize("no", ["no, cancel it", "no"])
async def test_a_no_in_doubt_reaches_a_person_after_the_proof(judge: JudgeWorld, no: str) -> None:
    awb = judge.new_parcel(language="en")
    chat = await judge.offered(awb, "tomorrow evening")
    hide_the_result(judge, reads=3)
    assert (await judge.judge.say(chat, "yes")).status == 503
    assert (await judge.judge.say(chat, no)).status == 503

    assert "evening" in (await judge.judge.say(chat, "hello?")).text  # it is booked, they hear it

    assert await reason(judge, chat) == ("NEEDS_HUMAN", "change_after_outcome")
    assert judge.bookings(awb) == 1


async def test_a_no_from_before_the_doubt_ended_is_kept(judge: JudgeWorld) -> None:
    """The change is still being checked when the no comes. Then the parcel becomes unreadable."""
    awb = judge.new_parcel(language="en")
    chat = await judge.offered(awb, "tomorrow evening")
    judge.meddle("reattempt", saves=True, answer=(500, {}))
    for number in range(8):
        judge.meddle("read", skip=int(number == 0), saves=False, answer=(500, {}))
    assert (await judge.judge.say(chat, "yes")).status == 503
    judge._rules.clear()
    for _ in range(4):
        judge.meddle("read", saves=False, answer=REFUSED)
    assert (await judge.judge.say(chat, "no, cancel it")).status == 503
    judge._rules.clear()

    await judge.judge.say(chat, "hello?")

    assert await reason(judge, chat) == ("NEEDS_HUMAN", "change_after_outcome")


async def test_a_start_after_a_late_proof_tells_the_result(judge: JudgeWorld) -> None:
    awb = judge.new_parcel(language="en")
    chat = await judge.offered(awb, "tomorrow evening")
    hide_the_result(judge)
    receipt = (await judge.judge.say(chat, "yes")).texts
    for _ in range(2):
        assert (await judge.judge.start(awb)).texts == receipt


async def test_a_change_that_was_only_turned_away_locks_nothing(
    world: World, fake_clock: FakeClock
) -> None:
    """A 429 saves nothing, so after half an hour of them the customer can choose again."""
    chat = await world.open_chat(await world.tenant())
    write = await world.enqueue(chat, world.slot())
    leader = await world.lead()
    world.tms.faults.next("write", *[Fault.RATE_LIMIT] * 200)
    for _ in range(70):
        await world.services.reconciler.run_due(leader)
        if (await world.write_row(write)).state != "PENDING":
            break
        fake_clock.advance(30)
    row = await world.write_row(write)
    assert (row.state, row.ever_uncertain, row.dispatches > 0) == ("CANCELLED", False, True)
    assert (await world.chat_row(chat)).state == "COLLECTING"
    assert world.tms.bookings(chat.awb) == 0


async def test_a_newer_failure_is_read_before_the_first_message(
    world: World, fake_clock: FakeClock
) -> None:
    tenant = await world.tenant(Source.EVAL)
    awb = world.new_ndr(tenant)
    await world.services.agent.start(tenant, awb)
    async with world.engine.begin() as connection:
        await connection.execute(update(Conversation).values(state="CLOSED"))
    fake_clock.advance(3600)
    await world.tms.fail_again(awb, at=fake_clock.now())
    world.tms.tenants["fake-key"].shipments[awb].opted_out = True

    started = await world.services.agent.start(tenant, awb)

    assert (await world.count(Conversation), started.texts) == (2, [])


async def test_a_first_message_that_can_never_be_checked_is_reported(
    world: World, fake_clock: FakeClock
) -> None:
    tenant = await world.tenant(openers=True)
    awb = world.new_ndr(tenant)
    await world.read(tenant, awb)
    world.tms.calls_log.clear()
    world.tms.tenants["fake-key"].shipments[awb].status = None  # type: ignore[assignment]
    leader = await world.lead()
    for _ in range(12 * 12):  # twelve hours in steps of five minutes
        await world.services.jobs.run_due(leader)
        fake_clock.advance(300)
    async with world.engine.connect() as connection:
        job = (await connection.execute(select(Job).where(Job.kind == "opener"))).one()
    assert await world.count(Event, Event.type == "job_stuck") == 1
    assert job.done_at is None
    assert len(world.traffic(awb)) < 40


async def test_an_opt_out_at_the_courier_binds_to_its_own_parcel(world: World) -> None:
    """Another parcel's STOP already silences this one, but its phone can change later."""
    tenant = await world.tenant()
    one = await world.open_chat(tenant, world.new_ndr(tenant, phone="9000000002"))
    two: Any = await world.open_chat(tenant, world.new_ndr(tenant, phone="9000000002"))
    await world.stop(one)
    world.tms.tenants["fake-key"].shipments[two.awb].opted_out = True
    view = await world.services.client.shipment(tenant.credential, two.awb, lane=Lane.START)
    async with short_transaction(world.engine) as connection:
        shipment = await lock_shipment(connection, tenant.id, two.shipment_id)
        await heed_tms_stop(connection, world.keyring, world.clock.now(), shipment, view)

    await change(world, two, phone="9000000003")

    async with short_transaction(world.engine) as connection:
        shipment = await lock_shipment(connection, tenant.id, two.shipment_id)
        assert await is_suppressed(connection, shipment)
