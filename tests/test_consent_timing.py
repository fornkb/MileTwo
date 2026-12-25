"""A no that comes at an awkward moment still counts. Found by a review."""

import asyncio
from collections.abc import AsyncIterator
from typing import Any

import pytest
from sqlalchemy import update
from sqlalchemy.engine import URL
from sqlalchemy.exc import OperationalError
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core.tenants import Source
from app.db.models import Tenant
from tests.conftest import FakeClock
from tests.eval_world import JudgeWorld
from tests.test_consent_binding import broken, open_offer, press, restrict
from tests.test_desk_offers import say
from tests.world import World


@pytest.fixture
def world(engine: AsyncEngine, fake_clock: FakeClock) -> World:
    return World.build(engine, fake_clock)


@pytest.fixture
async def judge(database: URL) -> AsyncIterator[JudgeWorld]:
    async with JudgeWorld.running(database) as world:
        yield world


@pytest.mark.parametrize("no", ["no", "day after tomorrow morning"])
async def test_a_no_overtakes_a_yes_that_waits_for_a_call(world: World, no: str) -> None:
    """The key is out of calls for some seconds. Nothing has been sent when the no arrives."""
    chat = await world.open_chat(await world.tenant(Source.DEMO))
    await say(world, chat, "kal shaam")
    await world.use_up_calls(chat.tenant, 28, seconds_ago=52)

    await asyncio.gather(say(world, chat, "yes"), say(world, chat, no))

    assert "reattempt" not in world.traffic(chat.awb)
    assert (await world.chat_row(chat)).state in ("COLLECTING", "AWAITING_CONFIRMATION")


async def test_a_no_overtakes_a_yes_while_we_read_the_parcel(judge: JudgeWorld) -> None:
    awb = judge.new_parcel(language="en")
    chat = await judge.offered(awb, "tomorrow evening")
    hold = judge.meddle("read", hold=True)
    yes = asyncio.create_task(judge.judge.say(chat, "yes"))
    await hold.arrived.wait()
    no = asyncio.create_task(judge.judge.say(chat, "no"))
    await asyncio.sleep(0.3)
    hold.release.set()

    answers = [await yes, await no]

    assert [answer.status for answer in answers] == [200, 200]
    assert judge.bookings(awb) == 0
    await judge.judge.say(chat, "tomorrow morning")
    assert "morning" in (await judge.judge.say(chat, "yes")).text
    assert judge.bookings(awb) == 1


async def test_two_quick_yes_book_once(world: World) -> None:
    chat = await world.open_chat(await world.tenant(Source.DEMO))
    await say(world, chat, "kal shaam")
    await asyncio.gather(say(world, chat, "yes"), say(world, chat, "yes"))
    assert world.tms.bookings(chat.awb) == 1
    assert (await world.chat_row(chat)).state == "RESOLVED"


@pytest.mark.parametrize("typed", [False, True])
async def test_a_no_right_after_a_yes_is_never_lost(world: World, typed: bool) -> None:
    """Also by button, whose offer is over by the time its turn comes."""
    chat = await world.open_chat(await world.tenant(Source.DEMO))
    await say(world, chat, "kal shaam")
    offered = await open_offer(world, chat)
    no = say(world, chat, "no") if typed else press(world, chat, "no", offered)
    await asyncio.gather(press(world, chat, "yes", offered), no)
    row = await world.chat_row(chat)
    assert world.tms.bookings(chat.awb) == 0 or row.state == "NEEDS_HUMAN"


async def test_a_repeat_during_a_pause_reaches_the_desk(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The message was stored, but we failed before the answer. Then the pause began."""
    chat = await world.open_chat(await world.tenant(Source.DEMO))
    await say(world, chat, "kal shaam")
    words, sent = "ek insaan se baat karni hai", "same-0001"
    with monkeypatch.context() as patch:
        broken(world, patch)
        with pytest.raises(OperationalError):
            await say(world, chat, words, client_event_id=sent)
    async with world.engine.begin() as connection:
        await connection.execute(update(Tenant).values(mode="paused"))

    assert await say(world, chat, words, client_event_id=sent) == []

    row = await world.chat_row(chat)
    assert (row.state, row.unresolved_reason) == ("NEEDS_HUMAN", "paused")


async def test_a_start_does_not_repeat_an_offer_that_was_refused(
    judge: JudgeWorld, monkeypatch: pytest.MonkeyPatch
) -> None:
    awb = judge.new_parcel(language="en")
    chat = await judge.offered(awb, "tomorrow evening")
    assert len((await judge.judge.start(awb)).texts) == 2
    with monkeypatch.context() as patch:
        services: Any = judge.app.state  # it has the same .services as a World
        broken(services, patch)
        assert (await judge.judge.say(chat, "no")).status == 503
    assert len((await judge.judge.start(awb)).texts) == 1


@pytest.mark.parametrize("words", ["haan ji", "theek hai", "yes please"])
async def test_hindi_in_latin_letters_is_hindi(world: World, words: str) -> None:
    chat = await world.open_chat(await world.tenant(Source.DEMO))
    await restrict(world, chat, "hi")
    await say(world, chat, "kal shaam")
    await say(world, chat, words)
    assert world.tms.bookings(chat.awb) == 1


async def test_a_yes_in_the_language_that_we_speak_counts(world: World) -> None:
    """The brand took the language off its list in the middle of this chat."""
    chat = await world.open_chat(await world.tenant(Source.DEMO))
    await say(world, chat, "can you come tomorrow evening")
    assert (await world.chat_row(chat)).language == "en"
    await restrict(world, chat, "hi")
    await say(world, chat, "yes, that is correct")
    assert world.tms.bookings(chat.awb) == 1
