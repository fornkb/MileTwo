"""What the judge routes cannot show: other traffic, people in the chat, repeats and races."""

import asyncio
from collections.abc import Awaitable, Callable
from datetime import timedelta
from functools import partial
from typing import Any
from uuid import UUID

import pytest
from pydantic import SecretStr
from sqlalchemy import select, text, update
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine

from app.agent.orchestrator import NotSettled, TurnQueue
from app.agent.store import UnknownConversation
from app.core.tenants import Source, Tenants
from app.db.engine import repeat_lost_races
from app.db.models import (
    Conversation,
    Message,
    Outbox,
    Proposal,
    Tenant,
    TmsCall,
    TmsCredential,
)
from app.language.understand import understand
from app.outbox.dispatch import LeaseTaken, _Work
from app.outbox.enqueue import Confirmation, Enqueued
from app.tms.types import Lane
from tests.conftest import FakeClock
from tests.world import Chat, World


@pytest.fixture
def world(engine: AsyncEngine, fake_clock: FakeClock) -> World:
    return World.build(engine, fake_clock)


async def say(world: World, chat: Chat, words: str, event: str | None = None) -> list[str]:
    return await world.services.agent.receive(
        chat.conversation_id, words, source=chat.tenant.source, client_event_id=event
    )


async def change(world: World, chat: Chat, **values: Any) -> None:
    async with world.engine.begin() as connection:
        await connection.execute(
            update(Conversation).where(Conversation.id == chat.conversation_id).values(**values)
        )


async def test_the_same_delivery_twice_gets_the_same_answer(world: World) -> None:
    chat = await world.open_chat(await world.tenant())
    offer = await say(world, chat, "kal shaam", "event-1")
    assert offer
    assert await say(world, chat, "kal shaam", "event-1") == offer
    receipt = await say(world, chat, "haan", "event-2")
    assert await say(world, chat, "haan", "event-2") == receipt
    assert await say(world, chat, "kal shaam", "event-1") == [], "a later turn made it stale"
    assert await world.count(Outbox) == 1
    assert (await world.chat_row(chat)).turns == 3, "1 from the set-up and 2 messages"


async def test_a_repeated_delivery_whose_answer_was_lost_is_answered(world: World) -> None:
    """The process ended after it stored the message and before it said anything."""
    chat = await world.open_chat(await world.tenant())
    words = "kal shaam"
    await world.services.agent._store.accept(
        chat.conversation_id,
        chat.tenant.source,
        words,
        understand(words),
        client_event_id="event-1",
        ahead=0,
        received=world.clock.now(),
        deadline=world.clock.monotonic() + 15,
    )
    assert len(await say(world, chat, words, "event-1")) == 1


@pytest.mark.parametrize("answered", [True, False], ids=["answered", "answer_lost"])
async def test_a_yes_behind_a_repeated_delivery_is_asked_again(
    world: World, answered: bool
) -> None:
    """Somebody who sends a message again has perhaps not seen the offer that answered it."""
    chat, words = await world.open_chat(await world.tenant()), "kal shaam"
    if answered:
        await say(world, chat, words, "event-1")
    else:
        await world.services.agent._store.accept(
            chat.conversation_id,
            chat.tenant.source,
            words,
            understand(words),
            client_event_id="event-1",
            ahead=0,
            received=world.clock.now(),
            deadline=world.clock.monotonic() + 15,
        )
    offer, again = await asyncio.gather(
        say(world, chat, words, "event-1"), say(world, chat, "haan", "event-2")
    )
    assert len(offer) == len(again) == 1
    assert await world.count(Outbox) == 0, "this yes may be older than the offer"
    await say(world, chat, "haan", "event-3")
    assert await world.count(Outbox) == 1


async def test_a_person_in_the_chat_is_never_interrupted_but_stop_works(world: World) -> None:
    chat = await world.open_chat(await world.tenant())
    await say(world, chat, "kal shaam")
    await change(world, chat, owner="HUMAN")
    assert await say(world, chat, "haan") == []
    assert await world.count(Outbox) == 0
    assert (await world.messages(chat))[-1][0] == "inbound", "stored for that person"
    assert len(await say(world, chat, "STOP")) == 1
    assert await say(world, chat, "STOP") == []


async def test_a_paused_tenant_is_silent_but_stop_works(world: World) -> None:
    chat = await world.open_chat(await world.tenant())
    async with world.engine.begin() as connection:
        await connection.execute(update(Tenant).values(mode="paused"))
    assert await say(world, chat, "kal shaam") == []
    assert len(await say(world, chat, "STOP")) == 1


async def test_a_chat_is_found_only_through_its_own_channel_and_while_it_lives(
    world: World, fake_clock: FakeClock
) -> None:
    agent = world.services.agent
    chat = await world.open_chat(await world.tenant(Source.EVAL, key="judge-key"))
    for words in ("kal shaam", "STOP"):
        with pytest.raises(UnknownConversation):
            await agent.receive(chat.conversation_id, words, source=Source.DEMO)
    fake_clock.advance(timedelta(days=15).total_seconds())
    with pytest.raises(UnknownConversation):
        await say(world, chat, "kal shaam")
    assert len(await say(world, chat, "STOP")) == 1, "STOP never expires"


async def test_an_acknowledgement_survives_a_restart(world: World) -> None:
    """The process ended between the stored STOP and its answer. The next STOP gets it, once."""
    chat = await world.open_chat(await world.tenant())
    await world.services.agent._store.take_stop(
        chat.conversation_id,
        chat.tenant.source,
        "STOP",
        understand("STOP"),
        client_event_id=None,
        deadline=world.clock.monotonic() + 15,
    )
    after = world.restarted()
    assert await say(after, chat, "kal shaam") == [], "silence starts with the stored STOP"
    assert [len(await say(after, chat, "STOP")) for _ in range(3)] == [1, 0, 0]


async def test_a_refused_key_is_forgotten_unless_parcels_need_it(world: World) -> None:
    tenants: Tenants = world.services.tenants
    bad = await tenants.register(SecretStr("not-a-real-key"), Source.EVAL)
    await world.use_up_calls(bad, 1, seconds_ago=1)
    await asyncio.gather(tenants.forget_refused(bad), tenants.forget_refused(bad))
    assert [await world.count(table) for table in (TmsCredential, Tenant, TmsCall)] == [0, 0, 0]
    used = await world.tenant(Source.EVAL, key="judge-key")
    await world.open_chat(used)
    await tenants.forget_refused(used)
    assert await world.count(TmsCredential) == 1


async def test_a_lost_race_is_repeated_and_a_real_error_is_not(
    engine: AsyncEngine, fake_clock: FakeClock
) -> None:
    tries = 0

    async def failing(code: str, times: int) -> str:
        nonlocal tries
        tries += 1
        async with engine.begin() as connection:
            if tries <= times:
                await connection.execute(
                    text(f"DO $$ BEGIN RAISE EXCEPTION 'x' USING ERRCODE = '{code}'; END $$")
                )
        return "done"

    deadline = fake_clock.monotonic() + 1
    assert await repeat_lost_races(fake_clock, deadline, lambda: failing("40P01", 2)) == "done"
    assert tries == 3
    for code, limit in (("23505", 1), ("40P01", 30)):
        tries = 0
        with pytest.raises(DBAPIError):
            await repeat_lost_races(fake_clock, deadline, partial(failing, code, 10**6))
        assert 1 <= tries <= limit


async def test_the_queue_gives_up_in_time_and_cleans_up() -> None:
    queue, chat = TurnQueue(), UUID(int=1)
    order: list[int] = []

    async def turn(number: int) -> None:
        async with queue.place(chat, 5):
            order.append(number)
            await asyncio.sleep(0.01)

    async with queue.place(chat, 5):
        with pytest.raises(NotSettled):
            async with queue.place(chat, 0.02):
                raise AssertionError("two turns at once")
        async with queue.place(UUID(int=2), 0.02):
            pass  # another chat does not wait
        waiting = [asyncio.create_task(turn(number)) for number in range(3)]
        await asyncio.sleep(0.02)
    await asyncio.gather(*waiting)
    assert order == [0, 1, 2]
    assert not queue._lines


async def test_a_message_is_counted_when_it_arrives_not_when_the_database_answers() -> None:
    """The answer before it may finish while it still waits for the database."""
    queue, chat = TurnQueue(), UUID(int=1)
    slow = asyncio.Event()
    seen: list[tuple[int, int]] = []

    async def turn(number: int, meanwhile: Callable[[], Awaitable[None]] | None = None) -> None:
        async with queue.place(chat, 5, meanwhile) as ahead:
            seen.append((number, ahead))

    async with queue.place(chat, 5) as first:
        assert first == 0
        early = asyncio.create_task(turn(1, lambda: ignore(slow.wait())))
        await asyncio.sleep(0)
        later = asyncio.create_task(turn(2))
        await asyncio.sleep(0)
    await asyncio.sleep(0.01)
    assert seen == [], "the third one does not overtake the second one"
    slow.set()
    await asyncio.gather(early, later)
    assert seen == [(1, 1), (2, 2)]
    assert not queue._lines


async def ignore(result: Awaitable[object]) -> None:
    await result


async def test_customer_words_are_stored_encrypted_with_a_safe_copy(world: World) -> None:
    chat = await world.open_chat(await world.tenant())
    await say(world, chat, "kal shaam, call 9812345678")
    async with world.engine.connect() as connection:
        row = (await connection.execute(select(Message).where(Message.kind == "inbound"))).one()
    assert b"9812345678" not in row.body
    assert "9812345678" not in row.display_text


async def test_a_worker_that_holds_the_write_cannot_send_it_after_a_no(world: World) -> None:
    """It waits for a call slot while the customer says no."""
    chat = await world.open_chat(await world.tenant())
    await say(world, chat, "kal shaam")
    services, deadline = world.services, world.clock.monotonic() + 15
    patient = services.dispatcher
    row = await world.chat_row(chat)
    async with world.engine.connect() as connection:
        offer = (await connection.execute(select(Proposal))).one()
    write = await world.confirm(
        Confirmation(chat.tenant.id, chat.conversation_id, offer.id, offer.digest, row.turns + 1)
    )
    assert isinstance(write, Enqueued)
    work = await patient._claim(write.outbox_id, Lane.POLL, deadline, None)
    turn = await services.agent._store.accept(
        chat.conversation_id,
        chat.tenant.source,
        "nahi",
        understand("nahi"),
        client_event_id=None,
        ahead=0,
        received=world.clock.now(),
        deadline=deadline,
    )
    assert await services.agent._store.take_back(turn, write.outbox_id)
    assert isinstance(work, _Work)
    with pytest.raises(LeaseTaken):
        await patient._drive(work)
    assert "reattempt" not in world.traffic(chat.awb)
    assert not await services.agent._store.take_back(turn, write.outbox_id), "it is over"
