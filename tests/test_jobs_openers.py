"""We write first: once per failed delivery, only when allowed, and never at night if asked."""

from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

import pytest
from sqlalchemy import select, update

from app.clock import IST
from app.core.tenants import Source
from app.db.lease import LeaseToken
from app.db.models import Conversation, Event, Job, Message, Tenant
from app.jobs.quiet import QuietHours
from app.jobs.silence import fast_forward
from tests.conftest import FakeClock
from tests.world import World

REASONS = {
    "CUSTOMER_NOT_REACHABLE": "opener_not_reachable",
    "ADDRESS_ISSUE": "opener_address",
    "COD_NOT_READY": "opener_cod",
    "FUTURE_DELIVERY_REQUESTED": "opener_future",
    "CUSTOMER_REFUSED": "opener_refused",
    "SOMETHING_NEW": "opener_other",
}


async def wake(world: World, leader: LeaseToken) -> None:
    while await world.services.jobs.run_due(leader):
        pass


async def sent(world: World) -> list[tuple[str, str | None]]:
    async with world.engine.connect() as connection:
        rows = await connection.execute(
            select(Message.kind, Message.template).order_by(Message.created_at, Message.seq)
        )
        return [(row.kind, row.template) for row in rows]


async def job(world: World, kind: str = "opener") -> Any:
    async with world.engine.connect() as connection:
        return (await connection.execute(select(Job).where(Job.kind == kind))).one()


async def test_every_reason_gets_its_own_opener_once(world: World) -> None:
    tenant = await world.tenant(openers=True)
    leader = await world.lead()
    for number, reason in enumerate(REASONS):
        awb = world.new_ndr(tenant, phone=f"900000000{number}", reason=reason)
        await world.read(tenant, awb)
        await world.read(tenant, awb)
        await wake(world, leader)
    await wake(world.restarted(), leader)
    assert await sent(world) == [("opener", template) for template in REASONS.values()]


async def test_a_late_opener_is_sent_and_its_delay_is_on_record(
    world: World, fake_clock: FakeClock
) -> None:
    tenant, leader = await world.tenant(openers=True), await world.lead()
    await world.read(tenant, world.new_ndr(tenant))
    fake_clock.advance(45 * 60)
    await wake(world, leader)
    async with world.engine.connect() as connection:
        event = (await connection.execute(select(Event).where(Event.type == "chat_opened"))).one()
    assert 15 * 60 <= event.data["late_seconds"] <= 15 * 60 + 5


async def test_an_opener_is_dropped_when_the_situation_changed(world: World) -> None:
    tenant, leader = await world.tenant(openers=True), await world.lead()
    awb = world.new_ndr(tenant)
    await world.read(tenant, awb)
    started = await world.services.agent.start(tenant, awb)
    assert started.texts
    await wake(world, leader)
    assert (await job(world)).result == "already_open"
    assert len(await sent(world)) == 1


async def test_no_opener_after_a_stop_on_another_parcel(world: World) -> None:
    tenant, leader = await world.tenant(openers=True), await world.lead()
    chat = await world.open_chat(tenant, world.new_ndr(tenant))
    await world.read(tenant, world.new_ndr(tenant))  # the same phone number
    await world.stop(chat)
    await wake(world, leader)
    async with world.engine.connect() as connection:
        results = set((await connection.execute(select(Job.result))).scalars())
        openers = await connection.scalar(select(Message.id).where(Message.kind == "opener"))
    assert openers is None
    assert results == {"suppressed"}


async def test_a_pause_only_delays_an_opener(world: World, fake_clock: FakeClock) -> None:
    tenant, leader = await world.tenant(openers=True), await world.lead()
    await world.read(tenant, world.new_ndr(tenant))
    async with world.engine.begin() as connection:
        await connection.execute(update(Tenant).values(mode="paused"))
    await wake(world, leader)
    assert await sent(world) == []
    async with world.engine.begin() as connection:
        await connection.execute(update(Tenant).values(mode="autonomous"))
    fake_clock.advance(15 * 60)
    await wake(world, leader)
    assert len(await sent(world)) == 1


@pytest.mark.parametrize("source", [Source.PILOT, Source.DEMO])
async def test_quiet_hours_hold_back_only_our_own_first_words(
    world: World, fake_clock: FakeClock, source: Source
) -> None:
    fake_clock.start = datetime(2026, 12, 21, 21, 30, tzinfo=IST).astimezone(UTC)
    quiet = World.build(world.engine, fake_clock, quiet_hours="21:00-09:00")
    tenant, leader = await quiet.tenant(source, openers=True), await quiet.lead()
    awb = quiet.new_ndr(tenant)
    await quiet.read(tenant, awb)
    await wake(quiet, leader)
    if source is Source.DEMO:
        assert len(await sent(quiet)) == 1, "a demo never waits"
        return
    assert await sent(quiet) == []
    assert (await job(quiet)).due_at == datetime(2026, 12, 22, 9, 0, tzinfo=IST)
    fake_clock.start = datetime(2026, 12, 22, 9, 0, tzinfo=IST).astimezone(UTC)
    await wake(quiet, leader)
    assert await sent(quiet) == [("opener", "opener_not_reachable")]


async def test_a_reminder_waits_for_the_morning_and_the_handover_counts_from_it(
    world: World, fake_clock: FakeClock
) -> None:
    fake_clock.start = datetime(2026, 12, 21, 20, 30, tzinfo=IST).astimezone(UTC)
    quiet = World.build(world.engine, fake_clock, quiet_hours="21:00-09:00")
    tenant, leader = await quiet.tenant(openers=True), await quiet.lead()
    await quiet.read(tenant, quiet.new_ndr(tenant))
    await wake(quiet, leader)
    fake_clock.start = datetime(2026, 12, 21, 21, 31, tzinfo=IST).astimezone(UTC)
    await wake(quiet, leader)
    assert [kind for kind, _ in await sent(quiet)] == ["opener"]
    fake_clock.start = datetime(2026, 12, 22, 9, 0, tzinfo=IST).astimezone(UTC)
    await wake(quiet, leader)
    assert [kind for kind, _ in await sent(quiet)] == ["opener", "reminder"]
    assert (await job(quiet, "handover")).due_at - fake_clock.now() == timedelta(hours=1)


async def test_the_reminder_names_the_brand_in_the_language_of_the_chat(
    world: World, fake_clock: FakeClock
) -> None:
    tenant, leader = await world.tenant(openers=True), await world.lead()
    await world.read(tenant, world.new_ndr(tenant))
    await wake(world, leader)
    fake_clock.advance(3600)
    await wake(world.restarted(), leader)
    await wake(world, leader)
    async with world.engine.connect() as connection:
        text = await connection.scalar(
            select(Message.display_text).where(Message.kind == "reminder")
        )
    assert text is not None
    assert "Example Brand" in text
    assert [kind for kind, _ in await sent(world)] == ["opener", "reminder"]


async def test_fast_forward_moves_one_demo_chat_only(world: World) -> None:
    chats = {}
    for source in (Source.DEMO, Source.PILOT):
        tenant = await world.tenant(source)
        started = await world.services.agent.start(tenant, world.new_ndr(tenant))
        chats[source] = started.conversation_id
    leader = await world.lead()
    other = await world.services.agent.start(tenant, world.new_ndr(tenant, phone="9000000002"))
    assert not await fast_forward(world.engine, world.clock, chats[Source.PILOT])
    assert await fast_forward(world.engine, world.clock, chats[Source.DEMO])
    await wake(world, leader)
    assert await reminded(world) == {chats[Source.DEMO]}
    assert await fast_forward(world.engine, world.clock, chats[Source.DEMO])
    await wake(world, leader)
    async with world.engine.connect() as connection:
        state = await connection.scalar(
            select(Conversation.state).where(Conversation.id == chats[Source.DEMO])
        )
    assert state == "NEEDS_HUMAN"
    assert not await fast_forward(world.engine, world.clock, chats[Source.DEMO])
    assert other.texts


async def reminded(world: World) -> set[UUID]:
    async with world.engine.connect() as connection:
        rows = await connection.execute(
            select(Message.conversation_id).where(Message.kind == "reminder")
        )
        return set(rows.scalars())


def test_when_quiet_hours_end() -> None:
    def at(day: int, hour: int, minute: int = 0) -> datetime:
        return datetime(2026, 12, day, hour, minute, tzinfo=IST)

    assert QuietHours.parse("off") is None
    night = QuietHours.parse("21:00-09:00")
    assert night is not None
    assert night.ends_after(at(21, 20, 59)) is None
    assert night.ends_after(at(21, 21)) == at(22, 9)
    assert night.ends_after(at(22, 8, 59)) == at(22, 9)
    assert night.ends_after(at(22, 9)) is None
    noon = QuietHours.parse("12:00-14:00")
    assert noon is not None
    assert noon.ends_after(at(21, 13)) == at(21, 14)
    assert noon.ends_after(at(21, 14)) is None
