"""Nothing a customer writes may vanish between the automation, a person and a pause."""

from datetime import timedelta
from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select, update

import app.agent.orchestrator as orchestrator
from app.clock import ist_date
from app.console.case import CaseView, read_case
from app.console.metrics import read_parcels, summarize
from app.console.queue import Filters, QueueRow, read_queue
from app.console.scope import Scope
from app.core.tenants import Source
from app.db.models import Case, Conversation, Outbox, Proposal, Shipment
from app.outbox import enqueue, settle
from app.tms.types import Lane
from fake_tms.faults import FaultPlan
from tests.conftest import FakeClock
from tests.test_desk_offers import (
    ONE,
    confirm,
    give_back,
    let_the_worker_finish,
    lose_the_reply,
    offer,
    refusal,
    say,
    switch,
    take,
)
from tests.world import Chat, World


def scope_of(world: World, chat: Chat) -> Scope:
    kind = "demo" if chat.tenant.source is Source.DEMO else "staff"
    ends = world.clock.now() + timedelta(hours=1)
    return Scope(uuid4(), kind, ONE, chat.tenant.id, ends)  # type: ignore[arg-type]


async def in_queue(world: World, chat: Chat) -> QueueRow:
    async with world.engine.connect() as connection:
        queue = await read_queue(
            connection,
            world.keyring,
            scope_of(world, chat),
            Filters(awb=chat.awb),
            "all",
            limit=5,
            offset=0,
            now=world.clock.now(),
        )
    (row,) = queue.cases
    return row


async def case_view(world: World, chat: Chat, case_id: UUID) -> CaseView:
    async with world.engine.connect() as connection:
        return await read_case(
            connection, world.keyring, scope_of(world, chat), case_id, now=world.clock.now()
        )


async def all_chats(world: World) -> list[tuple[str, str | None]]:
    async with world.engine.connect() as connection:
        rows = await connection.execute(
            select(Conversation.state, Conversation.unresolved_reason).order_by(
                Conversation.created_at
            )
        )
        return [(row.state, row.unresolved_reason) for row in rows]


async def fail_again(world: World, chat: Chat, clock: FakeClock) -> None:
    clock.advance(3600)
    await world.tms.fail_again(chat.awb, at=clock.now())
    clock.advance(60)
    await world.read(chat.tenant, chat.awb)
    leader = await world.lead()
    for _ in range(3):
        await world.services.jobs.run_due(leader)
        clock.advance(60)
    async with world.engine.connect() as connection:
        current = await connection.scalar(
            select(Case.id)
            .join(Shipment, Shipment.active_case_id == Case.id)
            .where(Shipment.id == chat.shipment_id, Case.status == "open")
        )
    assert current != (await world.chat_row(chat)).case_id, "the newer failure is proven"


async def booked_by_a_person(world: World, chat: Chat) -> None:
    await take(world, chat)
    offered = await offer(world, chat, world.slot())
    await say(world, chat, "haan")
    assert (await confirm(world, chat, offered)).ending == "SUCCEEDED"


# --- The delivery failed again, and the customer still has the old link


async def test_a_message_in_a_replaced_chat_calls_a_person_to_the_new_one(
    world: World, fake_clock: FakeClock
) -> None:
    chat = await world.open_chat(await world.tenant())
    await booked_by_a_person(world, chat)
    await fail_again(world, chat, fake_clock)
    await world.services.agent.start(chat.tenant, chat.awb)
    before = len(await world.messages(chat))
    assert await say(world, chat, "kal shaam ko aana") == []
    assert len(await world.messages(chat)) == before + 1, "it is stored"
    assert await all_chats(world) == [("RESOLVED", None), ("NEEDS_HUMAN", "wrote_in_old_chat")]
    row = await in_queue(world, chat)
    assert (row.tab, row.why_here) == (
        "needs_human",
        "The customer wrote in the chat of an earlier failed delivery.",
    )
    view = await case_view(world, chat, row.case_id)
    assert [each.case_id for each in view.earlier] == [(await world.chat_row(chat)).case_id]
    old = await case_view(world, chat, view.earlier[0].case_id)
    assert old.messages[-1].text == "kal shaam ko aana"


async def test_a_replaced_chat_never_blocks_the_new_one(
    world: World, fake_clock: FakeClock
) -> None:
    chat = await world.open_chat(await world.tenant())
    await take(world, chat)
    await fail_again(world, chat, fake_clock)
    await say(world, chat, "I want to talk to a person")
    await say(world, chat, "hello?")
    assert await all_chats(world) == [
        ("CLOSED", "newer_failure"),
        ("NEEDS_HUMAN", "wrote_in_old_chat"),
    ]
    assert (await in_queue(world, chat)).tab == "needs_human"
    started = await world.services.agent.start(chat.tenant, chat.awb)
    assert started.conversation_id != chat.conversation_id
    new = Chat(chat.tenant, chat.shipment_id, started.conversation_id, chat.awb)
    assert (await take(world, new)).owner == "HUMAN"
    await offer(world, new, world.slot())


async def test_nobody_works_in_a_chat_that_was_replaced_after_its_booking(
    world: World, fake_clock: FakeClock
) -> None:
    """Its state stays "resolved", but a newer chat of the same parcel goes on."""
    chat = await world.open_chat(await world.tenant())
    await booked_by_a_person(world, chat)
    old = await world.chat_row(chat)
    await fail_again(world, chat, fake_clock)
    await world.services.agent.start(chat.tenant, chat.awb)
    assert (await world.chat_row(chat)).state == "RESOLVED"
    view = await case_view(world, chat, old.case_id)
    assert (view.is_current, view.can_write) == (False, False)
    assert await refusal(take(world, chat)) == "chat_is_over"


async def test_a_replaced_chat_during_a_pause(world: World, fake_clock: FakeClock) -> None:
    chat = await world.open_chat(await world.tenant())
    await fail_again(world, chat, fake_clock)
    await world.services.agent.start(chat.tenant, chat.awb)
    await switch(world, chat, mode="paused")
    assert await say(world, chat, "thank you") == []
    assert (await all_chats(world))[1][0] == "OPENED", "thanks calls nobody"
    assert await say(world, chat, "kal shaam ko aana") == []
    assert (await all_chats(world))[1] == ("NEEDS_HUMAN", "wrote_in_old_chat")


async def test_an_old_chat_makes_the_person_look_again_but_ends_no_offer(
    world: World, fake_clock: FakeClock
) -> None:
    chat = await world.open_chat(await world.tenant())
    await booked_by_a_person(world, chat)
    await fail_again(world, chat, fake_clock)
    started = await world.services.agent.start(chat.tenant, chat.awb)
    new = Chat(chat.tenant, chat.shipment_id, started.conversation_id, chat.awb)
    await take(world, new)
    offered = await offer(world, new, world.slot(2))
    await say(world, new, "haan")
    seen = (await world.chat_row(new)).version
    await say(world, chat, "nahi, mat bhejo")
    with_old_screen = world.services.desk.confirm(
        chat.tenant.id, new.conversation_id, ONE, offered, version=seen
    )
    assert await refusal(with_old_screen) == "changed_meanwhile"
    assert (await in_queue(world, new)).why_here.startswith("The customer wrote in the chat of")


# --- A result that nobody told


async def test_after_a_give_back_the_customer_hears_what_was_booked(
    world: World, fake_clock: FakeClock
) -> None:
    chat = await world.open_chat(await world.tenant(Source.DEMO))
    await say(world, chat, "kal shaam")
    await lose_the_reply(world)
    await say(world, chat, "haan")
    await take(world, chat)
    await let_the_worker_finish(world, fake_clock)
    assert (await give_back(world, chat)).state == "RESOLVED"
    first = await say(world, chat, "kya booking ho gayi?")
    assert len(first) == 1
    assert "shaam" in first[0].lower()
    in_english = await say(world, chat, "hello? is it booked?")
    assert "evening" in in_english[0], "and again, as often as they ask"
    assert (await world.chat_row(chat)).state == "RESOLVED"
    assert world.traffic(chat.awb).count("reattempt") == 1


async def test_nobody_gives_a_chat_back_before_its_result_is_told(
    world: World, fake_clock: FakeClock
) -> None:
    chat = await world.open_chat(await world.tenant(Source.DEMO))
    await take(world, chat)
    offered = await offer(world, chat, world.slot())
    await say(world, chat, "haan")
    await lose_the_reply(world)
    assert (await confirm(world, chat, offered)).ending == "UNRESOLVED"
    async with world.engine.connect() as connection:
        write = await connection.scalar(select(Outbox.id))
    assert write is not None
    world.tms.faults = FaultPlan()
    fake_clock.advance(120)
    done = await world.services.dispatcher.run(write, lane=Lane.RECONCILE, seconds=20)
    assert done.state == "SUCCEEDED"
    assert await refusal(give_back(world, chat)) == "write_running"
    await world.services.agent.deliver_news()
    assert ("outcome", "delivered") in await world.messages(chat)
    assert (await give_back(world, chat)).owner == "AI"


async def test_a_failed_change_is_not_called_done(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    chat = await world.open_chat(await world.tenant())
    real = settle.take_outcome

    async def somebody_was_faster(*args: Any) -> str | None:
        await take(world, chat)
        return await real(*args)

    await say(world, chat, "Flat 12B, near Clock Tower, 999001")
    monkeypatch.setattr("fake_tms.app.SERVICEABLE", frozenset())
    monkeypatch.setattr(orchestrator, "take_outcome", somebody_was_faster)
    assert await say(world, chat, "yes") == []
    row = await world.chat_row(chat)
    assert (row.state, row.unresolved_reason) == ("NEEDS_HUMAN", "not_done")


# --- A message while a write is running


@pytest.mark.parametrize("words", ["leave with neighbour?", "kya mera parcel safe hai?"])
async def test_words_during_a_persons_write_wait_for_that_person(
    world: World, fake_clock: FakeClock, words: str
) -> None:
    chat = await world.open_chat(await world.tenant(Source.DEMO))
    await take(world, chat)
    offered = await offer(world, chat, world.slot())
    await say(world, chat, "haan")
    await lose_the_reply(world)
    assert (await confirm(world, chat, offered)).standing.state == "WRITING"
    assert await say(world, chat, words) == []
    await let_the_worker_finish(world, fake_clock)
    row = await world.chat_row(chat)
    assert (row.state, row.unresolved_reason) == ("NEEDS_HUMAN", "new_message")
    assert row.outcome == "reattempt"
    assert (await world.messages(chat))[-1] == ("outcome", "delivered"), "the result is told"


@pytest.mark.parametrize(
    ("words", "state"),
    [
        ("leave with neighbour?", "NEEDS_HUMAN"),
        ("kya mera parcel safe hai?", "NEEDS_HUMAN"),
        ("haan", "RESOLVED"),  # the result answers it
        ("thank you", "RESOLVED"),
    ],
)
async def test_words_during_a_write_and_a_pause_reach_the_desk(
    world: World, fake_clock: FakeClock, words: str, state: str
) -> None:
    chat = await world.open_chat(await world.tenant(Source.DEMO))
    await say(world, chat, "kal shaam")
    await lose_the_reply(world)
    await say(world, chat, "haan")
    await switch(world, chat, mode="paused")
    assert await say(world, chat, words) == []
    await let_the_worker_finish(world, fake_clock)
    row = await world.chat_row(chat)
    assert (row.state, row.outcome) == (state, "reattempt")


# --- A pause that begins in the middle of a turn


async def test_a_pause_just_before_the_booking_leaves_the_yes_to_the_desk(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    chat = await world.open_chat(await world.tenant(Source.DEMO))
    await say(world, chat, "kal shaam")
    real = enqueue.enqueue_confirmed

    async def paused_first(*args: Any) -> Any:
        await switch(world, chat, mode="paused")
        return await real(*args)

    monkeypatch.setattr(orchestrator, "enqueue_confirmed", paused_first)
    assert await say(world, chat, "haan") == []
    row = await world.chat_row(chat)
    assert (row.state, row.unresolved_reason) == ("NEEDS_HUMAN", "paused")
    assert await world.count(Outbox) == 0


async def test_a_pause_just_before_the_call_leaves_the_yes_to_the_desk(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    chat = await world.open_chat(await world.tenant(Source.DEMO))
    await say(world, chat, "kal shaam")
    dispatcher = type(world.services.dispatcher)
    real = dispatcher.run

    async def paused_first(self: Any, *args: Any, **more: Any) -> Any:
        await switch(world, chat, mode="paused")
        return await real(self, *args, **more)

    monkeypatch.setattr(dispatcher, "run", paused_first)
    said = await say(world, chat, "haan")
    assert len(said) == 1
    assert "?" not in said[0], "nobody would read the answer to a question"
    row = await world.chat_row(chat)
    assert (row.state, row.unresolved_reason) == ("NEEDS_HUMAN", "paused")
    assert "reattempt" not in world.traffic(chat.awb)
    assert (await in_queue(world, chat)).tab == "needs_human"


async def test_no_new_offer_during_a_pause(world: World, fake_clock: FakeClock) -> None:
    chat = await world.open_chat(await world.tenant(Source.DEMO))
    await say(world, chat, "online payment karunga, kal shaam bhejo")
    await lose_the_reply(world)
    await say(world, chat, "haan")
    await switch(world, chat, mode="paused")
    await let_the_worker_finish(world, fake_clock)
    assert ("outcome", "delivered") in await world.messages(chat), "the proven change is told"
    assert await world.count(Proposal, Proposal.status == "PENDING") == 0


# --- The queue, the case and the numbers say the same


async def test_a_stop_on_another_parcel_counts_in_the_numbers_too(world: World) -> None:
    tenant = await world.tenant()
    phone = "9876543210"
    one = await world.open_chat(tenant, world.new_ndr(tenant, phone=phone))
    two = await world.open_chat(tenant, world.new_ndr(tenant, phone=phone))
    await take(world, two)
    await say(world, one, "STOP")
    assert {(await in_queue(world, chat)).tab for chat in (one, two)} == {"resolved"}
    today = ist_date(world.clock.now())
    async with world.engine.connect() as connection:
        parcels = await read_parcels(
            connection, scope_of(world, one), None, today - timedelta(days=30), today
        )
    resolved = summarize(parcels, world.clock.now()).resolved
    assert (resolved.numerator, resolved.denominator) == (2, 2)


async def test_an_opt_out_that_the_tms_refused_stays_with_a_person(
    world: World, fake_clock: FakeClock
) -> None:
    chat = await world.open_chat(await world.tenant())
    await say(world, chat, "STOP")
    async with world.engine.begin() as connection:
        await connection.execute(
            update(Outbox).values(state="REVIEW", failure="unauthorized", verified_at=None)
        )
    first = await in_queue(world, chat)
    await fail_again(world, chat, fake_clock)
    second = await in_queue(world, chat)
    assert first.case_id != second.case_id
    for row in (first, second):
        assert (row.tab, row.opted_out) == ("needs_human", True)
        assert (await case_view(world, chat, row.case_id)).handover.needs_person
