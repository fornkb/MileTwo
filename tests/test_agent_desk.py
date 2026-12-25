"""People at the desk, and what our own chats show while a write is still uncertain."""

import asyncio
from typing import Any
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import insert, select
from sqlalchemy.exc import OperationalError

from app.agent.desk import DeskRefused
from app.core.tenants import Source
from app.db.models import BrandSettings, Event, Message, Outbox, Proposal, TurnUsage
from app.safety.promises import PromiseBlocked
from app.tms.types import Action
from fake_tms.faults import Fault, FaultPlan
from tests.conftest import FakeClock
from tests.eval_world import captured_logs
from tests.world import Chat, World

ANITA, BALU = "operator-1", "operator-2"


async def say(world: World, chat: Chat, words: str) -> list[str]:
    return await world.services.agent.receive(
        chat.conversation_id, words, source=chat.tenant.source
    )


async def take(world: World, chat: Chat, operator: str = ANITA) -> None:
    version = (await world.chat_row(chat)).version
    await world.services.desk.take_over(
        chat.tenant.id, chat.conversation_id, operator, version=version
    )


async def tell(world: World, chat: Chat, text: str, operator: str = ANITA) -> None:
    version = (await world.chat_row(chat)).version
    await world.services.desk.say(
        chat.tenant.id, chat.conversation_id, operator, text, version=version
    )


async def last_template(world: World, chat: Chat) -> str | None:
    async with world.engine.connect() as connection:
        return await connection.scalar(
            select(Message.template)
            .where(Message.conversation_id == chat.conversation_id, Message.sender == "ai")
            .order_by(Message.seq.desc())
            .limit(1)
        )


# --- T13


@pytest.mark.parametrize(
    "promise",
    [
        "Sure, you get 10% off",
        "We will refund you today",
        "Delivery is free for you",
        "Aapko cashback milega",
        "हम आपको छूट देंगे",
        "உங்களுக்கு தள்ளுபடி தருகிறோம்",
    ],
)
async def test_a_person_cannot_promise_money(world: World, promise: str) -> None:
    chat = await world.open_chat(await world.tenant())
    await take(world, chat)
    with captured_logs() as logs, pytest.raises(PromiseBlocked) as blocked:
        await tell(world, chat, promise)
    assert await world.messages(chat) == [], "nothing was stored or sent"
    async with world.engine.connect() as connection:
        event = (
            await connection.execute(select(Event).where(Event.type == "promise_blocked"))
        ).one()
    assert event.data["code"] == blocked.value.code
    assert event.actor == f"operator:{ANITA}"
    assert promise not in logs.getvalue() + str(event.data)
    await tell(world, chat, "The courier will come tomorrow evening.")
    assert await world.messages(chat) == [("reply", "delivered")]


async def test_taking_over_silences_the_automation_at_once(world: World) -> None:
    chat = await world.open_chat(await world.tenant())
    await say(world, chat, "kal shaam")
    await take(world, chat)
    assert await say(world, chat, "haan") == []
    assert await world.count(Outbox) == 0
    async with world.engine.connect() as connection:
        assert await connection.scalar(select(Proposal.status)) == "REVOKED"
    row = await world.chat_row(chat)
    assert (row.owner, row.operator_id, row.state) == ("HUMAN", ANITA, "NEEDS_HUMAN")
    await world.services.desk.give_back(
        chat.tenant.id, chat.conversation_id, ANITA, version=row.version
    )
    assert await say(world, chat, "haan"), "the automation is back"
    assert await world.count(Outbox) == 0, "but an old yes confirms nothing"


async def test_two_people_cannot_take_the_same_chat(world: World) -> None:
    chat = await world.open_chat(await world.tenant())
    version = (await world.chat_row(chat)).version
    desk = world.services.desk

    async def one(operator: str) -> str:
        try:
            await desk.take_over(chat.tenant.id, chat.conversation_id, operator, version=version)
        except DeskRefused as refused:
            return refused.code
        return "taken"

    assert sorted(await asyncio.gather(one(ANITA), one(BALU))) == ["already_taken", "taken"]
    second = BALU if (await world.chat_row(chat)).operator_id == ANITA else ANITA
    with pytest.raises(DeskRefused, match="already_taken"):
        await take(world, chat, second)


async def test_a_write_that_was_not_sent_ends_with_the_take_over(world: World) -> None:
    chat = await world.open_chat(await world.tenant())
    write = await world.enqueue(chat, world.slot())
    await take(world, chat)
    done = await world.dispatch(write)
    assert (done.state, done.reason) == ("CANCELLED", "not_owner")
    assert "reattempt" not in world.traffic(chat.awb)


async def test_nobody_writes_to_a_customer_who_said_stop(world: World) -> None:
    chat = await world.open_chat(await world.tenant())
    await take(world, chat)
    assert len(await say(world, chat, "STOP")) == 1
    with pytest.raises(DeskRefused, match="suppressed"):
        await tell(world, chat, "Hello")


# --- Our own chats wait for the result instead of a 503


async def test_a_slow_write_is_confirmed_once_and_told_later(
    world: World, fake_clock: FakeClock
) -> None:
    chat = await world.open_chat(await world.tenant(Source.DEMO))
    await say(world, chat, "online payment karna hai")
    world.tms.faults.next("write", Fault.DROP_AFTER)
    world.tms.faults.next("read", None, *[Fault.ERROR_BEFORE] * 40)
    assert len(await say(world, chat, "haan")) == 1
    assert await last_template(world, chat) == "confirming"
    assert await say(world, chat, "haan") == [], "said once"
    world.tms.faults = FaultPlan()

    leader = await world.lead()
    for _ in range(5):
        fake_clock.advance(300)
        await world.services._writes(leader)
    kinds = [kind for kind, state in await world.messages(chat) if state == "delivered"]
    assert kinds[-2:] == ["outcome", "reply"], "the result, then the optional question"
    assert await last_template(world, chat) == "tell_day"
    async with world.engine.connect() as connection:
        written = (await connection.execute(select(Outbox))).one()
    assert (written.action, written.state) == ("payment_mode", "SUCCEEDED")


async def lose_the_write(world: World, chat: Chat) -> None:
    world.tms.faults.next("write", Fault.ERROR_BEFORE)
    world.tms.faults.next("read", None, *[Fault.ERROR_BEFORE] * 40)
    await say(world, chat, "haan")
    assert await last_template(world, chat) == "confirming"


async def let_the_worker_finish(world: World, fake_clock: FakeClock) -> None:
    world.tms.faults = FaultPlan()
    leader = await world.lead()
    for _ in range(8):
        fake_clock.advance(300)
        await world.services._writes(leader)


@pytest.mark.parametrize("words", ["nahi", "nahi, parso subah", "parso subah aana"])
async def test_a_refusal_during_an_uncertain_booking_is_answered_later(
    world: World, fake_clock: FakeClock, words: str
) -> None:
    """Nobody repeats a message here, so our last words must not be "we'll message you"."""
    chat = await world.open_chat(await world.tenant(Source.DEMO))
    await say(world, chat, "kal shaam")
    await lose_the_write(world, chat)
    await say(world, chat, words)
    await let_the_worker_finish(world, fake_clock)
    assert await last_template(world, chat) == "needs_human"
    row = await world.chat_row(chat)
    assert (row.state, row.unresolved_reason) == ("NEEDS_HUMAN", "customer_changed")
    await say(world, chat, "haan")
    assert await world.count(Outbox) == 1, "nobody books again before a person has looked"


async def test_an_address_during_an_uncertain_payment_is_asked_about_later(
    world: World, fake_clock: FakeClock
) -> None:
    chat = await world.open_chat(await world.tenant(Source.DEMO))
    await say(world, chat, "online payment karna hai")
    await lose_the_write(world, chat)
    await say(world, chat, "Flat 12B near Clock Tower 999001")
    await let_the_worker_finish(world, fake_clock)
    assert await last_template(world, chat) == "confirm_address"


async def test_a_repeat_finishes_an_answer_that_broke_off(
    world: World, fake_clock: FakeClock, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The result was told, then the database failed. The wish behind it still counts."""
    chat = await world.open_chat(await world.tenant(Source.DEMO))
    await say(world, chat, "online payment karna hai")
    world.tms.faults.next("write", Fault.DROP_AFTER)
    world.tms.faults.next("read", None, *[Fault.ERROR_BEFORE] * 40)
    await say(world, chat, "haan")
    world.tms.faults = FaultPlan()
    fake_clock.advance(120)

    async def wish() -> list[str]:
        return await world.services.agent.receive(
            chat.conversation_id, "wapas le jao", source=Source.DEMO, client_event_id="e2"
        )

    with monkeypatch.context() as broken:
        broken.setattr(
            world.services.agent._store,
            "apply",
            AsyncMock(side_effect=OperationalError("made up", {}, Exception("closed"))),
        )
        with pytest.raises(OperationalError):
            await wish()
    again = await wish()
    assert len(again) == 2, "the result once more, and the question about the return"
    assert await last_template(world, chat) == "confirm_rto"
    assert await wish() == again


# --- What a brand allows, checked again before the write


async def restrict(world: World, chat: Chat, **values: Any) -> None:
    async with world.engine.begin() as connection:
        await connection.execute(
            insert(BrandSettings).values(
                tenant_id=chat.tenant.id,
                brand="Example Brand",
                **{
                    "languages": ["en", "hi", "hi-Latn", "ta"],
                    "actions": ["reattempt", "address", "payment_mode", "rto"],
                    "tone": "friendly",
                    "updated_at": world.clock.now(),
                    **values,
                },
            )
        )


async def test_an_action_that_was_switched_off_is_not_written(world: World) -> None:
    chat = await world.open_chat(await world.tenant())
    await say(world, chat, "wapas le jao")
    assert await last_template(world, chat) == "confirm_rto"
    await restrict(world, chat, actions=["reattempt"])
    await say(world, chat, "haan")
    assert await world.count(Outbox) == 0
    row = await world.chat_row(chat)
    assert (row.state, row.unresolved_reason) == ("NEEDS_HUMAN", "action_not_allowed")


async def test_a_brand_with_one_language_answers_in_it(world: World) -> None:
    chat = await world.open_chat(await world.tenant())
    await restrict(world, chat, languages=["en"])
    offer = await say(world, chat, "நாளை மாலை")
    assert offer[0].isascii(), "understood, and answered in the language of the brand"
    unclear = await say(world, chat, "இது புரியாத வார்த்தை")
    assert "English" in unclear[0]


# --- Buttons


async def test_a_tap_goes_the_same_way_as_a_message(world: World) -> None:
    chat = await world.open_chat(await world.tenant(Source.DEMO))
    agent = world.services.agent

    async def press(button: str, **more: Any) -> list[str]:
        return await agent.press(chat.conversation_id, button, source=Source.DEMO, **more)

    await press("tomorrow")
    async with world.engine.connect() as connection:
        first = await connection.scalar(select(Proposal.id))
    await press("morning")
    await press("yes", offer_id=first)
    assert await world.count(Outbox) == 0, "that button stood beside an older offer"
    async with world.engine.connect() as connection:
        second = await connection.scalar(select(Proposal.id).where(Proposal.status == "PENDING"))
        read_by = set((await connection.execute(select(TurnUsage.understood_by))).scalars())
    assert read_by == {"buttons"}
    await press("yes", offer_id=second)
    async with world.engine.connect() as connection:
        written = (await connection.execute(select(Outbox))).one()
    assert (written.action, written.state) == (Action.REATTEMPT, "SUCCEEDED")
    assert len(await press("stop")) == 1
    assert await press("yes") == []
