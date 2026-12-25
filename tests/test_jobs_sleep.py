"""A host that slept: what still happens after it wakes, and what must not."""

import asyncio
import logging
from contextlib import suppress
from datetime import timedelta
from typing import Any

import pytest
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError

import app.jobs.silence as silence
from app.core.locks import lock_conversation, lock_shipment
from app.core.messages import add_message
from app.core.tenants import Source
from app.db.engine import short_transaction
from app.db.lease import LeaseLost, LeaseToken
from app.db.models import Conversation, Event, Job, Outbox, Tenant
from app.jobs.runner import JobRunner
from app.jobs.silence import cancel_silence_jobs, opener_delivered
from app.jobs.store import add_job, finish_job
from tests.conftest import FakeClock
from tests.world import Chat, World

HOUR = 3600.0


async def opened(world: World, **options: Any) -> Chat:
    """A chat whose opener was just delivered. The reminder is due in one hour."""
    chat = await world.open_chat(await world.tenant(**options))
    async with short_transaction(world.engine) as connection:
        await lock_shipment(connection, chat.tenant.id, chat.shipment_id)
        conversation = await lock_conversation(connection, chat.tenant.id, chat.conversation_id)
        await opener_delivered(
            connection, conversation, world.clock.now(), remind_after=timedelta(hours=1)
        )
    return chat


async def wake(world: World, leader: LeaseToken) -> None:
    while await world.services.jobs.run_due(leader):
        pass


async def results(world: World) -> dict[str, str | None]:
    async with world.engine.connect() as connection:
        rows = await connection.execute(select(Job.kind, Job.result))
        return {row.kind: row.result for row in rows}


async def test_130_minutes_asleep_gives_one_reminder_and_a_full_hour_to_answer(
    world: World, fake_clock: FakeClock
) -> None:
    chat, leader = await opened(world), await world.lead()
    fake_clock.advance(130 * 60)
    reminded_at = fake_clock.now()
    await asyncio.gather(*(wake(world, leader) for _ in range(3)))
    await wake(world, leader)
    assert await world.messages(chat) == [("reminder", "delivered")]
    assert (await world.chat_row(chat)).state == "OPENED"
    async with world.engine.connect() as connection:
        due = await connection.scalar(select(Job.due_at).where(Job.kind == "handover"))
        late = (await connection.execute(select(Event).where(Event.type == "job_late"))).one()
    assert due == reminded_at + timedelta(hours=1), "counted from the real reminder"
    assert late.data == {"kind": "reminder", "late_seconds": 70 * 60}

    fake_clock.advance(59 * 60)
    await wake(world, leader)
    assert (await world.chat_row(chat)).state == "OPENED"
    fake_clock.advance(61)
    await wake(world, leader)
    row = await world.chat_row(chat)
    assert (row.state, row.owner, row.unresolved_reason) == ("NEEDS_HUMAN", "AI", "no_reply")


async def test_asleep_after_the_reminder_hands_over_once(
    world: World, fake_clock: FakeClock
) -> None:
    chat, leader = await opened(world), await world.lead()
    fake_clock.advance(HOUR)
    await wake(world, leader)
    fake_clock.advance(130 * 60)
    for _ in range(2):  # a second wake changes nothing
        await asyncio.gather(*(wake(world, leader) for _ in range(3)))
    assert (await world.chat_row(chat)).state == "NEEDS_HUMAN"
    assert await world.messages(chat) == [("reminder", "delivered")]
    assert (await world.events(chat.shipment_id)).count("handed_over") == 1


async def test_a_restart_does_not_repeat_the_reminder(world: World, fake_clock: FakeClock) -> None:
    chat = await opened(world)
    fake_clock.advance(130 * 60)
    await wake(world, await world.lead())
    later = world.restarted()
    await wake(later, await later.lead())
    assert await world.messages(chat) == [("reminder", "delivered")]


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        ("stop", "suppressed"),
        ("stop_on_another_parcel", "suppressed"),
        ("answer", "answered"),
        ("unnoticed_answer", "answered"),
        ("takeover", "human_owner"),
        ("newer_failure", "case_closed"),
    ],
)
async def test_nothing_is_sent_when_the_situation_changed(
    world: World, fake_clock: FakeClock, change: str, reason: str
) -> None:
    tenant = await world.tenant()
    awb = world.new_ndr(tenant, phone="9000000001")
    await world.read(tenant, awb)
    chat, leader = await opened_on(world, awb), await world.lead()
    fake_clock.advance(60)
    row = update(Conversation).where(Conversation.id == chat.conversation_id)
    match change:
        case "stop":
            await world.stop(chat)
        case "stop_on_another_parcel":
            other = world.new_ndr(tenant, phone="9000000001")
            await world.stop(await world.open_chat(tenant, other))
        case "answer":
            async with short_transaction(world.engine) as connection:
                await cancel_silence_jobs(connection, chat.conversation_id, fake_clock.now())
        case "unnoticed_answer":
            async with world.engine.begin() as connection:
                await connection.execute(row.values(last_inbound_at=fake_clock.now()))
        case "takeover":
            async with world.engine.begin() as connection:
                await connection.execute(row.values(owner="HUMAN", operator_id="op-1"))
        case "newer_failure":
            await world.tms.fail_again(awb, at=fake_clock.now())
            await world.read(tenant, awb)
            await wake(world, leader)
    fake_clock.advance(130 * 60)
    await wake(world, leader)
    assert await world.messages(chat) == []
    assert (await results(world))["reminder"] == reason
    assert "handover" not in await results(world)


async def opened_on(world: World, awb: str) -> Chat:
    chat = await world.open_chat(await world.tenant(), awb)
    async with short_transaction(world.engine) as connection:
        await lock_shipment(connection, chat.tenant.id, chat.shipment_id)
        conversation = await lock_conversation(connection, chat.tenant.id, chat.conversation_id)
        await opener_delivered(
            connection, conversation, world.clock.now(), remind_after=timedelta(hours=1)
        )
    return chat


async def test_a_paused_tenant_waits_and_then_continues(
    world: World, fake_clock: FakeClock
) -> None:
    chat, leader = await opened(world), await world.lead()
    async with world.engine.begin() as connection:
        await connection.execute(update(Tenant).values(mode="paused"))
    fake_clock.advance(130 * 60)
    await wake(world, leader)
    assert await world.messages(chat) == []
    async with world.engine.begin() as connection:
        await connection.execute(update(Tenant).values(mode="autonomous"))
    fake_clock.advance(15 * 60)
    await wake(world, leader)
    assert await world.messages(chat) == [("reminder", "delivered")]


async def test_a_judge_chat_gets_no_unasked_message(world: World, fake_clock: FakeClock) -> None:
    await opened(world, source=Source.EVAL, key="fake-judge")
    assert await world.count(Job) == 0


async def test_openers_are_queued_once_and_only_where_opted_in(world: World) -> None:
    quiet = await world.tenant(key="fake-a")
    await world.read(quiet, world.new_ndr(quiet))
    assert await world.count(Job) == 0
    loud = await world.tenant(key="fake-b", openers=True)
    one, two = world.new_ndr(loud, phone="9000000001"), world.new_ndr(loud, phone="9000000001")
    for _ in range(3):
        await world.read(loud, one)
    assert await world.count(Job, Job.kind == "opener") == 1
    await world.stop(await world.open_chat(loud, one))
    await world.read(loud, two)
    assert await world.count(Job, Job.kind == "opener", Job.done_at.is_(None)) == 0


# --- Overlapping leaders


async def test_a_paused_leader_that_returns_writes_nothing(
    world: World, fake_clock: FakeClock
) -> None:
    """The old process slept through its lease, and another one took over."""
    chat, old = await opened(world), await world.lead()
    write = await world.enqueue(await world.open_chat(chat.tenant), world.slot())
    new = await world.lead()
    fake_clock.advance(130 * 60)
    services = world.services
    with pytest.raises(LeaseLost):
        await services.jobs.run_due(old)
    with pytest.raises(LeaseLost):
        await services.reconciler.run_due(old)
    assert await world.messages(chat) == []
    assert (await world.write_row(write)).state == "PENDING"
    await wake(world, new)
    await services.reconciler.run_due(new)
    assert await world.messages(chat) == [("reminder", "delivered")]
    assert await world.count(Outbox, Outbox.state == "SUCCEEDED") <= 1


async def test_a_job_that_loses_its_leader_midway_is_redone_by_the_next(
    world: World, fake_clock: FakeClock
) -> None:
    chat, old = await opened(world), await world.lead()
    fake_clock.advance(HOUR)
    jobs = world.services.jobs
    taken = await jobs._claim(old, 5)
    new = await world.lead()
    with pytest.raises(LeaseLost):
        await jobs._handlers["reminder"](taken[0], old)
    assert await world.services.jobs.run_due(new) == 0, "still leased"
    fake_clock.advance(121)
    await wake(world, new)
    assert await world.messages(chat) == [("reminder", "delivered")]


async def test_a_failing_job_backs_off_and_hides_details(
    world: World, fake_clock: FakeClock, caplog: pytest.LogCaptureFixture
) -> None:
    tenant, leader = await world.tenant(), await world.lead()
    tries: list[int] = []

    async def broken(job: Any, _leader: LeaseToken) -> None:
        tries.append(job.attempts)
        raise RuntimeError("9000000001 lives at 1 Synthetic Road")

    async def fine(job: Any, _leader: LeaseToken) -> None:
        async with short_transaction(world.engine) as connection:
            await finish_job(connection, job, "ok", fake_clock.now())

    handlers = {"broken": broken, "fine": fine}
    runner = JobRunner(world.engine, fake_clock, handlers, repeatable={"broken"})
    async with short_transaction(world.engine) as connection:
        for kind in ("broken", "fine"):
            now = fake_clock.now()
            for _ in range(2):
                await add_job(
                    connection, kind, tenant_id=tenant.id, dedupe_key="one", due_at=now, now=now
                )
    with caplog.at_level(logging.INFO):
        for _ in range(200):
            await runner.run_due(leader)
            fake_clock.advance(600)
    assert tries == list(range(1, 13)), "a bounded number of tries"
    assert await results(world) == {"broken": "failed", "fine": "ok"}
    assert "Synthetic" not in caplog.text
    assert "9000000001" not in caplog.text


async def test_a_job_that_must_not_be_lost_is_tried_until_it_works(
    world: World, fake_clock: FakeClock
) -> None:
    tenant, leader = await world.tenant(), await world.lead()
    tries: list[int] = []

    async def works_on_day_two(job: Any, _leader: LeaseToken) -> None:
        tries.append(job.attempts)
        if len(tries) == 12:
            raise asyncio.CancelledError  # the host stops during this try
        if len(tries) <= 30:
            raise RuntimeError
        async with short_transaction(world.engine) as connection:
            await finish_job(connection, job, "ok", fake_clock.now())

    runner = JobRunner(world.engine, fake_clock, {"needed": works_on_day_two})
    async with short_transaction(world.engine) as connection:
        now = fake_clock.now()
        await add_job(
            connection, "needed", tenant_id=tenant.id, dedupe_key="one", due_at=now, now=now
        )
    hours = 0
    while await results(world) != {"needed": "ok"}:
        with suppress(asyncio.CancelledError):
            await runner.run_due(leader)
        fake_clock.advance(3600)
        hours += 1
        assert hours < 40
    assert await world.count(Event, Event.type == "job_stuck") == 1, "somebody can see it"


async def test_a_long_pause_does_not_use_up_the_tries(
    world: World, fake_clock: FakeClock, monkeypatch: pytest.MonkeyPatch
) -> None:
    chat, leader = await opened(world), await world.lead()
    fake_clock.advance(HOUR)
    async with world.engine.begin() as connection:
        await connection.execute(update(Tenant).values(mode="paused"))
    for _ in range(14):
        await wake(world, leader)
        fake_clock.advance(901)
    async with world.engine.begin() as connection:
        await connection.execute(update(Tenant).values(mode="autonomous"))

    async def broken(*_args: Any, **_values: Any) -> None:
        raise OSError("one dropped connection")

    with monkeypatch.context() as patch:
        patch.setattr(silence, "add_message", broken)
        await wake(world, leader)
    assert await world.messages(chat) == []
    fake_clock.advance(60)
    await wake(world, leader)
    assert await world.messages(chat) == [("reminder", "delivered")]


async def test_one_reminder_per_chat_is_a_database_rule(world: World) -> None:
    chat = await opened(world)

    async def add() -> None:
        async with short_transaction(world.engine) as connection:
            conversation = await lock_conversation(connection, chat.tenant.id, chat.conversation_id)
            await add_message(
                connection,
                world.keyring,
                conversation,
                sender="ai",
                kind="reminder",
                text="hello",
                display_text="hello",
                delivery_state="delivered",
                now=world.clock.now(),
            )

    await add()
    with pytest.raises(IntegrityError, match="uq_messages_once_per_conversation"):
        await add()
