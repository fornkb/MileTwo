"""An opt-out that only the TMS knows, and the time limits of writes, chats and spot checks."""

import asyncio
from datetime import timedelta
from typing import Any

import pytest
from sqlalchemy import select, update

from app.agent.orchestrator import KeyRefused
from app.agent.store import UnknownConversation
from app.core.tenants import EVAL_LIFETIME, Source, TenantContext
from app.db.models import Case, Conversation, Job, Message, OptOut, Outbox, Tenant
from app.outbox.dispatch import Timing
from app.tms.types import Failure, Lane, TmsReadFailed
from fake_tms.faults import Fault
from tests.conftest import FakeClock
from tests.eval_world import captured_logs
from tests.world import World

MAX_AGE = Timing().max_age.total_seconds()


def opt_out_at_the_carrier(world: World, awb: str) -> None:
    world.tms.tenants["fake-key"].shipments[awb].opted_out = True


async def origins(world: World) -> set[str]:
    async with world.engine.connect() as connection:
        return set(await connection.scalars(select(OptOut.origin)))


async def opener_job(world: World) -> Any:
    async with world.engine.connect() as connection:
        return (await connection.execute(select(Job).where(Job.kind == "opener"))).one()


async def waiting_opener(world: World) -> tuple[TenantContext, str]:
    tenant = await world.tenant(openers=True)
    awb = world.new_ndr(tenant)
    await world.read(tenant, awb)
    world.tms.calls_log.clear()
    return tenant, awb


# --- The first message that we send by ourselves


async def test_no_opener_after_an_opt_out_at_the_carrier(world: World) -> None:
    _, awb = await waiting_opener(world)
    opt_out_at_the_carrier(world, awb)
    await world.services.jobs.run_due(await world.lead())
    assert await world.count(Message) == await world.count(Conversation) == 0
    assert (await opener_job(world)).result == "suppressed"
    assert await origins(world) == {"tms"}
    assert world.traffic(awb) == ["read"], "the TMS knows it already"
    assert await world.count(Outbox) == 0


async def test_an_opener_reads_the_parcel_once(world: World) -> None:
    _, awb = await waiting_opener(world)
    await world.services.jobs.run_due(await world.lead())
    assert await world.count(Message, Message.kind == "opener") == 1
    assert world.traffic(awb) == ["read"]


@pytest.mark.parametrize("fault", [Fault.ERROR_BEFORE, Fault.UNREACHABLE, Fault.SLOW])
async def test_an_opener_waits_while_the_tms_cannot_be_read(
    world: World, fake_clock: FakeClock, fault: Fault
) -> None:
    _, awb = await waiting_opener(world)
    leader = await world.lead()
    world.tms.faults.outage = fault
    await world.services.jobs.run_due(leader)
    assert await world.count(Message) == 0, "never blind"
    job = await opener_job(world)
    assert job.done_at is None
    assert timedelta(0) < job.due_at - fake_clock.now() <= timedelta(minutes=2)
    world.tms.faults.outage = None
    opt_out_at_the_carrier(world, awb)
    fake_clock.advance(120)
    await world.services.jobs.run_due(leader)
    assert await world.count(Message) == 0
    assert (await opener_job(world)).result == "suppressed"


async def test_an_opener_respects_the_wait_that_the_tms_asks_for(
    world: World, fake_clock: FakeClock
) -> None:
    await waiting_opener(world)
    leader = await world.lead()
    world.tms.faults.retry_after = 300
    world.tms.faults.next("read", Fault.RATE_LIMIT)
    await world.services.jobs.run_due(leader)
    assert (await opener_job(world)).due_at >= fake_clock.now() + timedelta(seconds=299)
    fake_clock.advance(301)
    await world.services.jobs.run_due(leader)
    assert await world.count(Message, Message.kind == "opener") == 1


@pytest.mark.parametrize("mode", ["paused", "off", "chat", "closed"])
async def test_an_opener_that_would_not_be_sent_costs_no_call(world: World, mode: str) -> None:
    tenant, awb = await waiting_opener(world)
    if mode == "chat":
        await world.open_chat(tenant, awb)
    async with world.engine.begin() as connection:
        if mode == "paused":
            await connection.execute(update(Tenant).values(mode="paused"))
        if mode == "off":
            await connection.execute(update(Tenant).values(openers_enabled=False))
        if mode == "closed":
            await connection.execute(update(Case).values(status="closed"))
    world.tms.calls_log.clear()
    await world.services.jobs.run_due(await world.lead())
    assert world.tms.calls_log == []


async def test_what_happens_during_the_read_still_counts(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    tenant, awb = await waiting_opener(world)
    client = world.services.client
    ask = client.shipment

    async def slow(*args: Any, **options: Any) -> Any:
        view = await ask(*args, **options)
        await world.open_chat(tenant, awb)
        return view

    monkeypatch.setattr(client, "shipment", slow)
    await world.services.jobs.run_due(await world.lead())
    assert (await opener_job(world)).result == "already_open"
    assert await world.count(Message) == 0


# --- A chat that somebody starts


async def test_a_start_after_an_opt_out_at_the_carrier_is_silent(world: World) -> None:
    tenant = await world.tenant(Source.EVAL)
    awb = world.new_ndr(tenant)
    opt_out_at_the_carrier(world, awb)
    started = await world.services.agent.start(tenant, awb)
    assert started.texts == []
    assert await origins(world) == {"tms"}
    async with world.engine.connect() as connection:
        chat = (await connection.execute(select(Conversation))).one()
    assert (chat.id, chat.state) == (started.conversation_id, "OPTED_OUT")
    said = await world.services.agent.receive(chat.id, "kal shaam", source=Source.EVAL)
    assert said == []
    assert (await world.services.agent.start(tenant, awb)).texts == []
    assert await world.count(Message, Message.sender != "customer") == 0


async def test_only_the_first_start_of_a_parcel_reads_it(world: World) -> None:
    tenant = await world.tenant(Source.EVAL)
    awb = world.new_ndr(tenant)
    first = await world.services.agent.start(tenant, awb)
    assert world.traffic(awb) == ["read"]
    assert await world.services.agent.start(tenant, awb) == first
    assert world.traffic(awb) == ["read"], "one key has 28 calls a minute"


@pytest.mark.parametrize("fault", [Fault.ERROR_BEFORE, Fault.RATE_LIMIT, Fault.UNREACHABLE])
async def test_a_start_goes_on_when_only_the_second_read_fails(world: World, fault: Fault) -> None:
    tenant = await world.tenant(Source.EVAL)
    awb = world.new_ndr(tenant)
    world.tms.faults.next("read", fault, action="shipment")
    with captured_logs() as logs:
        started = await world.services.agent.start(tenant, awb)
    assert len(started.texts) == 1
    assert "opt_out_not_checked" in logs.getvalue()
    assert awb not in logs.getvalue()


async def test_a_slow_second_read_hardly_delays_a_start(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    tenant = await world.tenant(Source.EVAL)
    awb = world.new_ndr(tenant)
    gone = asyncio.Event()

    async def never(*_args: Any, **_options: Any) -> Any:
        try:
            await asyncio.sleep(30)
        finally:
            gone.set()

    monkeypatch.setattr(world.services.client, "shipment", never)
    loop = asyncio.get_running_loop()
    began = loop.time()
    assert (await world.services.agent.start(tenant, awb)).texts
    assert loop.time() - began < 15, "far less than the 30 seconds that the read would take"
    assert gone.is_set(), "nothing is left running"


async def test_a_refused_key_is_refused_whatever_the_second_read_says(world: World) -> None:
    tenant = await world.tenant(Source.EVAL)
    awb = world.new_ndr(tenant)
    del world.tms.tenants["fake-key"]
    with pytest.raises(KeyRefused):
        await world.services.agent.start(tenant, awb)
    assert await world.count(Tenant) == 0


# --- Reads for other reasons


async def test_a_spot_check_records_an_opt_out_at_the_carrier(
    world: World, fake_clock: FakeClock
) -> None:
    chat = await world.open_chat(await world.tenant())
    assert (await world.dispatch(await world.enqueue(chat, world.slot()))).state == "SUCCEEDED"
    opt_out_at_the_carrier(world, chat.awb)
    fake_clock.advance(700)
    assert await world.services.reconciler.sample_drift(await world.lead()) == "same"
    assert await origins(world) == {"tms"}
    assert await world.outcome((await rows(world))[0].id) is None


async def rows(world: World) -> list[Any]:
    async with world.engine.connect() as connection:
        return list(await connection.execute(select(Outbox).order_by(Outbox.created_at)))


async def test_the_check_of_a_newer_failure_records_an_opt_out_too(
    world: World, fake_clock: FakeClock
) -> None:
    tenant, leader = await world.tenant(openers=True), await world.lead()
    chat = await world.open_chat(tenant)
    fake_clock.advance(3600)
    await world.tms.fail_again(chat.awb, at=fake_clock.now())
    await world.read(tenant, chat.awb)
    opt_out_at_the_carrier(world, chat.awb)
    while await world.services.jobs.run_due(leader):
        pass
    assert await origins(world) == {"tms"}
    assert (await world.chat_row(chat)).state == "OPTED_OUT"
    assert await world.count(Message) == 0


# --- A write that was never sent gets too old


async def test_a_yes_from_long_ago_is_not_sent_any_more(
    world: World, fake_clock: FakeClock
) -> None:
    chat = await world.open_chat(await world.tenant())
    write = await world.enqueue(chat, world.slot())
    fake_clock.advance(MAX_AGE)
    done = await world.dispatch(write)
    assert (done.state, done.reason) == ("CANCELLED", "too_old")
    assert "reattempt" not in world.traffic(chat.awb)
    assert (await world.chat_row(chat)).state == "COLLECTING"
    assert await world.outcome(write), "the customer hears that it was not done"


async def test_it_can_get_too_old_while_it_waits_for_a_call(
    world: World, fake_clock: FakeClock, monkeypatch: pytest.MonkeyPatch
) -> None:
    chat = await world.open_chat(await world.tenant())
    write, client = await world.enqueue(chat, world.slot()), world.services.client
    fake_clock.advance(MAX_AGE - 5)
    reserve = client.reserve

    async def slowly(*args: Any, **options: Any) -> Any:
        fake_clock.advance(3)
        return await reserve(*args, **options)

    monkeypatch.setattr(client, "reserve", slowly)
    assert (await world.dispatch(write)).reason == "too_old"
    assert "reattempt" not in world.traffic(chat.awb)


async def test_a_request_that_was_turned_away_gets_too_old_as_well(
    world: World, fake_clock: FakeClock
) -> None:
    """A 429 saved nothing, so the write is as unsent as before."""
    chat = await world.open_chat(await world.tenant())
    write = await world.enqueue(chat, world.slot())
    world.tms.faults.retry_after = 120
    world.tms.faults.next("write", Fault.RATE_LIMIT)
    assert (await world.dispatch(write)).state == "UNRESOLVED"
    fake_clock.advance(MAX_AGE)
    assert (await world.dispatch(write)).reason == "too_old"
    assert world.tms.bookings(chat.awb) == 0


async def test_an_unclear_write_and_an_opt_out_do_not_get_too_old(
    world: World, fake_clock: FakeClock
) -> None:
    tenant = await world.tenant()
    chat, other = await world.open_chat(tenant), await world.open_chat(tenant)
    write = await world.enqueue(chat, world.slot())
    world.tms.faults.next("write", Fault.DROP_AFTER)
    world.tms.faults.next("read", None, *[Fault.ERROR_BEFORE] * 4)
    assert (await world.dispatch(write, seconds=6)).state == "UNRESOLVED"
    world.tms.faults._queue.clear()
    stop = (await world.stop(other)).opt_out_id
    assert stop is not None
    fake_clock.advance(MAX_AGE)
    assert (await world.dispatch(write)).state == "SUCCEEDED"
    assert (await world.dispatch(stop, lane=Lane.OPT_OUT)).state == "SUCCEEDED"


# --- A judge chat ends by itself


async def test_a_judge_chat_ends_after_its_own_last_start(
    world: World, fake_clock: FakeClock
) -> None:
    tenant, agent = await world.tenant(Source.EVAL), world.services.agent
    awb, again = world.new_ndr(tenant), world.new_ndr(tenant)
    old = (await agent.start(tenant, awb)).conversation_id
    moved = (await agent.start(tenant, again)).conversation_id
    fake_clock.advance(EVAL_LIFETIME.total_seconds() - 60)
    tenant = await world.tenant(Source.EVAL)  # as every start does
    await agent.start(tenant, again)
    await agent.start(tenant, world.new_ndr(tenant))
    assert await agent.receive(old, "hello", source=Source.EVAL), "it lives until then"
    fake_clock.advance(60)
    with pytest.raises(UnknownConversation):
        await agent.receive(old, "kal shaam", source=Source.EVAL)
    assert await agent.receive(moved, "kal shaam", source=Source.EVAL)
    assert await agent.receive(old, "STOP", source=Source.EVAL), "STOP has no end"


@pytest.mark.parametrize("source", [Source.PILOT, Source.DEMO])
async def test_our_own_chats_have_no_such_limit(world: World, source: Source) -> None:
    tenant = await world.tenant(source)
    await world.services.agent.start(tenant, world.new_ndr(tenant))
    async with world.engine.connect() as connection:
        assert await connection.scalar(select(Conversation.expires_at)) is None


# --- The spot check of finished writes


async def finished(world: World, fake_clock: FakeClock, count: int) -> list[str]:
    tenant = await world.tenant()
    parcels = []
    for _ in range(count):
        chat = await world.open_chat(tenant)
        assert (await world.dispatch(await world.enqueue(chat, world.slot()))).state == "SUCCEEDED"
        parcels.append(chat.awb)
        fake_clock.advance(60)
    fake_clock.advance(700)
    world.tms.calls_log.clear()
    return parcels


async def test_an_unreadable_parcel_does_not_block_the_others(
    world: World, fake_clock: FakeClock, monkeypatch: pytest.MonkeyPatch
) -> None:
    older, newest = await finished(world, fake_clock, 2)
    leader, client = await world.lead(), world.services.client
    ask, asked, broken = client.shipment, list[str](), {newest}

    async def picky(cred: Any, awb: str, **options: Any) -> Any:
        asked.append(awb)
        if awb in broken:
            raise TmsReadFailed(Failure.REJECTED, status=404, code="NOT_FOUND")
        return await ask(cred, awb, **options)

    monkeypatch.setattr(client, "shipment", picky)
    checks = [await world.services.reconciler.sample_drift(leader) for _ in range(4)]
    assert checks == ["unreadable", "same", None, None]
    assert asked == [newest, older], "not again right away"
    broken.clear()
    fake_clock.advance(3601)
    assert await world.services.reconciler.sample_drift(leader) == "same"
    assert asked == [newest, older, newest]


@pytest.mark.parametrize("fault", [Fault.ERROR_BEFORE, Fault.UNREACHABLE, Fault.SLOW])
async def test_a_spot_check_ends_soon_and_never_fails_the_duty(
    world: World, fake_clock: FakeClock, fault: Fault
) -> None:
    await finished(world, fake_clock, 1)
    leader = await world.lead()
    await world.services.agent.deliver_news()
    world.tms.faults.outage = fault
    began = fake_clock.monotonic()
    assert await world.services._writes(leader) == 60
    assert fake_clock.monotonic() - began <= 11


async def test_a_paused_key_does_not_hold_up_the_spot_check(
    world: World, fake_clock: FakeClock
) -> None:
    await finished(world, fake_clock, 1)
    tenant, leader = await world.tenant(), await world.lead()
    await world.services.client._limiter.cool_down(tenant.credential.id, 600)
    began = fake_clock.monotonic()
    assert await world.services.reconciler.sample_drift(leader) == "unreadable"
    assert fake_clock.monotonic() - began <= 11
