"""A second wish arrives before the first one is finished. Neither of them may get lost.

Judge chats, the fake TMS and Monday 21 Dec 2026, 10:00 IST, as in `test_eval_outcomes`.
"""

from typing import Any

import pytest
from sqlalchemy.engine import URL

from tests.eval_world import JudgeWorld, names
from tests.test_eval_outcomes import SERVED, UNSERVED, begin, question

ADDRESS = f"Flat 12B near Clock Tower {SERVED}"
BROKEN = (500, {"error": {"code": "INTERNAL", "message": "made up"}})


@pytest.fixture
async def world(database: URL) -> Any:
    async with JudgeWorld.running(database) as world:
        yield world


async def lose(world: JudgeWorld, chat: str, action: str) -> None:
    """The customer says yes, the write gets lost on its way, and nobody can tell."""
    world.meddle(action, saves=False, answer=(503, {}))
    world.meddle("read", skip=1, saves=False, answer=BROKEN)
    for _ in range(20):
        world.meddle("read", saves=False, answer=BROKEN)
    assert (await world.judge.say(chat, "yes")).status == 503
    world._rules.clear()


# --- A wish against a write that is still open


@pytest.mark.parametrize(
    ("wish", "action"),
    [
        ("tomorrow morning", "reattempt"),
        ("I will pay online", "payment-mode"),
        (ADDRESS, "address"),
    ],
)
@pytest.mark.parametrize("words", ["stop the booking", "STOP booking", "cancel the order"])
async def test_a_doubtful_stop_or_a_cancellation_is_never_answered_with_the_write(
    world: JudgeWorld, wish: str, action: str, words: str
) -> None:
    awb, chat, say = await begin(world, "ADDRESS_ISSUE", language="en")
    await say(wish)
    await lose(world, chat, action)
    sent = len(world.sent)
    await world.say_until_known(chat, words)
    await world.work()
    await world.work()
    assert len(world.sent) == sent, "never sent again"
    assert not world.events(awb)
    if "STOP" in words:
        assert await world.state(chat) == "NEEDS_HUMAN"


@pytest.mark.parametrize("words", ["STOP booking", "leave it in the shoe rack"])
async def test_after_a_booking_a_person_gets_what_we_cannot_do(
    world: JudgeWorld, words: str
) -> None:
    awb, chat, say = await begin(world, language="en")
    await say("tomorrow morning")
    await say("yes")
    await say(words)
    assert await world.state(chat) == "NEEDS_HUMAN"
    assert await question(world, chat) == ("maybe_stop" if "STOP" in words else "change_to_desk")
    assert world.bookings(awb) == 1


# --- An address is saved or given up, never forgotten


async def test_an_address_waits_while_they_switch_to_online_payment(world: JudgeWorld) -> None:
    awb, chat, say = await begin(world, "ADDRESS_ISSUE", language="en")
    await say(ADDRESS)
    await say("I will pay online")
    assert await question(world, chat) == "confirm_prepaid"
    done = await say("yes")
    assert world.events(awb) == ["PAYMENT_LINK_SENT"]
    assert "Clock Tower" in done[-1], "back to the address"
    await say("yes")
    assert world.events(awb) == ["PAYMENT_LINK_SENT", "ADDRESS_UPDATED"]


async def test_half_an_address_waits_too(world: JudgeWorld) -> None:
    awb, chat, say = await begin(world, "ADDRESS_ISSUE", language="en")
    await say("Flat 12B")
    await say("I will pay online")
    await say("yes")
    assert await question(world, chat) == "ask_landmark"
    await say("near Clock Tower")
    await say("tomorrow morning")
    assert await question(world, chat) == "ask_pin", "a time does not jump the queue"
    await say(SERVED)
    done = await say("yes")
    assert names(done[-1], 22, "morning"), "the time was kept"
    assert world.events(awb) == ["PAYMENT_LINK_SENT", "ADDRESS_UPDATED"]


async def test_a_refused_payment_does_not_lose_the_address(world: JudgeWorld) -> None:
    awb, _, say = await begin(world, "ADDRESS_ISSUE", language="en")
    await say(ADDRESS)
    await say("I will pay online")
    assert "Clock Tower" in (await say("no"))[0]
    await say("yes")
    assert world.events(awb) == ["ADDRESS_UPDATED"]


async def test_a_time_after_a_failed_pincode_check_keeps_the_address(world: JudgeWorld) -> None:
    awb, chat, say = await begin(world, "ADDRESS_ISSUE", language="en")
    for _ in range(12):
        world.meddle("pincode", saves=False, answer=BROKEN)
    await say(ADDRESS)
    assert await question(world, chat) == "pincode_unchecked"
    world._rules.clear()
    assert "Clock Tower" in (await say("tomorrow morning"))[0]
    done = await say("yes")
    assert names(done[-1], 22, "morning")
    assert world.events(awb) == ["ADDRESS_UPDATED"]


async def test_a_time_does_not_answer_what_is_wrong_with_the_address(world: JudgeWorld) -> None:
    awb, chat, say = await begin(world, "ADDRESS_ISSUE", language="en")
    await say(ADDRESS)
    await say("no")
    assert await question(world, chat) == "ask_address_change"
    await say("tomorrow morning")
    assert await question(world, chat) == "ask_address_change"
    assert "Lake View" in (await say("near Lake View"))[0]
    assert names((await say("yes"))[-1], 22, "morning")
    assert world.events(awb) == ["ADDRESS_UPDATED"]


async def test_an_address_they_give_up_does_not_come_back(world: JudgeWorld) -> None:
    awb, chat, say = await begin(world, "ADDRESS_ISSUE", language="en")
    await say(f"Flat 12B near Clock Tower {UNSERVED}")
    assert await question(world, chat) == "pincode_unserved"
    await say("no")
    assert names((await say("tomorrow morning"))[0], 22, "morning")
    await say("yes")
    assert world.events(awb) == ["REATTEMPT_SCHEDULED"]


async def test_an_address_that_comes_during_a_payment_write_is_answered(
    world: JudgeWorld,
) -> None:
    awb, chat, say = await begin(world, "COD_NOT_READY", language="en")
    await say("I will pay online")
    await lose(world, chat, "payment-mode")
    reply = await world.say_until_known(chat, ADDRESS)
    assert "Clock Tower" in reply.texts[-1]
    await say("yes")
    assert world.events(awb) == ["PAYMENT_LINK_SENT", "ADDRESS_UPDATED"]


async def test_after_a_refused_address_another_one_is_not_mixed_with_it(
    world: JudgeWorld, monkeypatch: pytest.MonkeyPatch
) -> None:
    awb, chat, say = await begin(world, "ADDRESS_ISSUE", language="en")
    await say(ADDRESS)
    monkeypatch.setattr("fake_tms.app.SERVICEABLE", frozenset({"999002"}))
    world.clock.advance(3600)
    await say("yes")
    assert await question(world, chat) == "address_refused"
    await say("Flat 9 Rose Apartments 999002")
    assert await question(world, chat) == "ask_landmark", "not the landmark of the old one"
    assert "Clock Tower" not in (await say("near Lake View"))[0]
    await say("yes")
    assert world.events(awb) == ["ADDRESS_UPDATED"]


# --- Payment together with something else


async def test_paying_online_and_a_time_in_one_message(world: JudgeWorld) -> None:
    awb, chat, say = await begin(world, "COD_NOT_READY", language="en")
    await say("I will pay online, deliver tomorrow morning")
    assert await question(world, chat) == "confirm_prepaid"
    assert names((await say("yes"))[-1], 22, "morning")
    await say("yes")
    assert world.events(awb) == ["PAYMENT_LINK_SENT", "REATTEMPT_SCHEDULED"]


async def test_a_time_beside_a_payment_that_is_done_already(world: JudgeWorld) -> None:
    _, _, say = await begin(world, payment_mode="PREPAID", language="en")
    assert names((await say("I paid online, deliver tomorrow morning"))[0], 22, "morning")
