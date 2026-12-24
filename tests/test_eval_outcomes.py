"""Every outcome in every language, through the judge routes and against the fake TMS.

The clock says Monday 21 Dec 2026, 10:00 IST. `SERVED` and `UNSERVED` are pincodes that the
fake TMS does and does not deliver to. All names, places and numbers are made up.
"""

from typing import Any

import pytest
from sqlalchemy import select
from sqlalchemy.engine import URL

from app.db.models import Conversation, Message, Outbox
from tests.eval_world import JudgeWorld, captured_logs, names
from tests.phrases import PHRASES

SERVED, UNSERVED = "999001", "560001"


every_language = pytest.mark.parametrize("language", PHRASES)


@pytest.fixture
async def world(database: URL) -> Any:
    async with JudgeWorld.running(database) as world:
        yield world


async def begin(world: JudgeWorld, reason: str = "CUSTOMER_NOT_REACHABLE", **more: Any) -> Any:
    awb = world.new_parcel(reason=reason, **more)
    chat = (await world.judge.start(awb)).conversation_id

    async def say(text: str) -> list[str]:
        return (await world.judge.say(chat, text)).texts

    return awb, chat, say


async def question(world: JudgeWorld, chat: str) -> str | None:
    """The key of our newest text, as the staff list shows it."""
    async with world.engine.connect() as connection:
        return await connection.scalar(
            select(Message.template)
            .where(Message.conversation_id == chat, Message.sender == "ai")
            .order_by(Message.seq.desc())
            .limit(1)
        )


async def private_rows(world: JudgeWorld) -> str:
    """Everything staff can read without opening the encrypted columns."""
    async with world.engine.connect() as connection:
        shown = (await connection.execute(select(Message.display_text))).scalars().all()
        chats = (await connection.execute(select(Conversation.last_question))).scalars().all()
        receipts = (await connection.execute(select(Outbox.receipt))).scalars().all()
    return repr((shown, chats, receipts))


@every_language
async def test_a_new_address_with_a_corrected_pincode(world: JudgeWorld, language: str) -> None:
    said = PHRASES[language]
    with captured_logs() as logs:
        awb, chat, say = await begin(world, "ADDRESS_ISSUE", language="hi")
        first = await say(said.address.format(pin=UNSERVED))
        assert UNSERVED in first[0]
        assert await question(world, chat) == "pincode_unserved"
        second = await say(said.pin.format(pin=SERVED))
        assert await question(world, chat) == "confirm_address"
        landmark = "Clock Tower" if said.script == "latin" else said.landmark.split()[0]
        for part in ("12B", landmark, "Testville", SERVED):
            assert part in second[0], "the customer confirms the whole address"
        assert not world.events(awb), "nothing is written before the yes"
        await say(said.yes)
    assert world.events(awb) == ["ADDRESS_UPDATED"], "and no booking came with it"
    address = world.parcel(awb).ndr["address"]
    assert (address["city"], address["pincode"]) == ("Testville", SERVED)
    assert "12B" in address["line1"]
    assert landmark in address["landmark"]
    for text in (address["line1"], landmark, SERVED, UNSERVED):
        assert text not in logs.getvalue()
        assert text not in await private_rows(world)


@every_language
async def test_missing_address_parts_are_asked_one_by_one(world: JudgeWorld, language: str) -> None:
    said = PHRASES[language]
    awb, chat, say = await begin(world, "ADDRESS_ISSUE", language="hi")
    await say(said.house)
    assert await question(world, chat) == "ask_landmark"
    await say(said.landmark)
    assert await question(world, chat) == "ask_pin"
    await say("9990")
    assert await question(world, chat) == "ask_pincode"
    await world.restart()
    await say(SERVED)
    assert await question(world, chat) == "confirm_address"
    await say(said.yes)
    assert world.events(awb) == ["ADDRESS_UPDATED"]


@every_language
async def test_paying_online(world: JudgeWorld, language: str) -> None:
    said = PHRASES[language]
    awb, chat, say = await begin(world, "COD_NOT_READY")
    await say(said.prepaid)
    assert await question(world, chat) == "confirm_prepaid"
    assert not world.events(awb)
    done = await say(said.yes)
    assert world.events(awb) == ["PAYMENT_LINK_SENT"]
    assert len(done) == 2, "the result, then the optional question"
    assert world.parcel(awb).payment_link not in done[0], "the TMS sends the link, we do not"
    await say(said.time)
    await say(said.yes)
    assert world.events(awb) == ["PAYMENT_LINK_SENT", "REATTEMPT_SCHEDULED"]


@every_language
@pytest.mark.parametrize("wish", ["returned", "not_ordered"])
async def test_a_return(world: JudgeWorld, language: str, wish: str) -> None:
    said = PHRASES[language]
    awb, chat, say = await begin(world, "CUSTOMER_REFUSED")
    await say(getattr(said, wish))
    assert await question(world, chat) == "confirm_rto"
    assert not world.events(awb)
    await say(said.yes)
    assert world.events(awb) == ["RTO_CONFIRMED"]
    await say(said.time)
    assert world.bookings(awb) == 0, "the TMS would book after a return (E8), we do not"
    assert await world.state(chat) == "NEEDS_HUMAN"


@every_language
async def test_a_refused_customer_who_wants_it_after_all(world: JudgeWorld, language: str) -> None:
    said = PHRASES[language]
    awb, chat, say = await begin(world, "CUSTOMER_REFUSED")
    await say(said.returned)
    await say(said.no)
    assert await question(world, chat) == "kept"
    offer = await say(said.time)
    assert names(offer[0], 22, "evening")
    await say(said.yes)
    assert world.events(awb) == ["REATTEMPT_SCHEDULED"]


@every_language
async def test_a_discount_is_never_promised(world: JudgeWorld, language: str) -> None:
    said = PHRASES[language]
    awb, chat, say = await begin(world)
    await say(said.discount)
    assert await question(world, chat) == "no_promise"
    await say(said.time)
    kept = await say(said.discount)
    assert names(kept[0], 22, "evening"), "the open offer is repeated"
    assert not world.events(awb)
    await say(said.yes)
    assert world.booked(awb) == ("2026-12-22", "evening")


@every_language
async def test_a_person_is_one_message_away(world: JudgeWorld, language: str) -> None:
    said = PHRASES[language]
    awb, chat, say = await begin(world)
    await say(said.time)
    await say(said.human)
    assert await question(world, chat) == "handover"
    await say(said.yes)
    assert await question(world, chat) == "noted"
    assert await world.state(chat) == "NEEDS_HUMAN"
    assert not world.events(awb)


@every_language
async def test_a_fixed_note_goes_with_the_booking(world: JudgeWorld, language: str) -> None:
    said = PHRASES[language]
    _, _, say = await begin(world)
    await say(said.call_first)
    await say(said.yes)
    assert world.sent[-1].body == {
        "date": "2026-12-22",
        "slot": "evening",
        "note": "CALL BEFORE ARRIVAL",
    }


async def test_a_day_that_came_with_the_address_is_offered_afterwards(world: JudgeWorld) -> None:
    awb, chat, say = await begin(world, "ADDRESS_ISSUE")
    await say(f"Flat 12B near Clock Tower {SERVED}, kal subah aana")
    assert await question(world, chat) == "confirm_address"
    after = await say("haan")
    assert len(after) == 2
    assert names(after[1], 22, "morning")
    assert world.events(awb) == ["ADDRESS_UPDATED"], "a separate yes is needed for the booking"
    await say("haan")
    assert world.events(awb) == ["ADDRESS_UPDATED", "REATTEMPT_SCHEDULED"]


async def test_a_pincode_that_cannot_be_checked_is_not_refused(world: JudgeWorld) -> None:
    awb, chat, say = await begin(world, "ADDRESS_ISSUE")
    broken = (500, {"error": {"code": "INTERNAL", "message": "x"}})
    for _ in range(12):
        world.meddle("pincode", saves=False, answer=broken)
    await say(f"Flat 12B near Clock Tower {SERVED}")
    assert await question(world, chat) == "pincode_unchecked"
    world._rules.clear()
    await say(SERVED)
    assert await question(world, chat) == "confirm_address"
    await say("haan")
    assert world.events(awb) == ["ADDRESS_UPDATED"]


async def test_two_unserved_pincodes_offer_a_person(world: JudgeWorld) -> None:
    awb, chat, say = await begin(world, "ADDRESS_ISSUE")
    await say(f"Flat 12B near Clock Tower {UNSERVED}")
    await say("560002")
    assert await question(world, chat) == "offer_human_address"
    await say("haan")
    assert await question(world, chat) == "handover"
    assert not world.events(awb)


async def test_a_pincode_that_is_no_longer_served_is_not_sent(
    world: JudgeWorld, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Served when it was shown, not any more when the customer agrees an hour later."""
    awb, chat, say = await begin(world, "ADDRESS_ISSUE")
    await say(f"Flat 12B near Clock Tower {SERVED}")
    monkeypatch.setattr("fake_tms.app.SERVICEABLE", frozenset())
    world.clock.advance(3600)
    await say("haan")
    assert await question(world, chat) == "address_refused"
    assert not [write for write in world.sent if write.action == "address"]
    assert not world.events(awb)


async def test_an_address_is_changed_only_once(world: JudgeWorld) -> None:
    awb, chat, say = await begin(world, "ADDRESS_ISSUE")
    await say(f"Flat 12B near Clock Tower {SERVED}")
    await say("haan")
    await say(f"nahi, Flat 14C near Clock Tower {SERVED}")
    assert await question(world, chat) == "second_change"
    assert world.events(awb) == ["ADDRESS_UPDATED"]


@pytest.mark.parametrize(
    ("words", "action", "event"),
    [
        (["Flat 12B near Clock Tower 999001"], "address", "ADDRESS_UPDATED"),
        (["online payment karna hai"], "payment-mode", "PAYMENT_LINK_SENT"),
        (["wapas le jao"], "rto", "RTO_CONFIRMED"),
    ],
)
@pytest.mark.parametrize("saved", [True, False])
async def test_a_lost_reply_never_doubles_any_action(
    world: JudgeWorld, words: list[str], action: str, event: str, saved: bool
) -> None:
    awb, chat, say = await begin(world)
    for text in words:
        await say(text)
    world.meddle(action, saves=saved, answer=(502, {}))
    texts = (await world.say_until_known(chat, "haan")).texts
    assert texts
    assert world.events(awb) == [event]


async def test_off_topic_twice_offers_a_person(world: JudgeWorld) -> None:
    awb, chat, say = await begin(world)
    await say("aaj ka match kaun jeeta?")
    assert await question(world, chat) == "redirect"
    await say("mausam kaisa hai?")
    assert await question(world, chat) == "offer_human"
    await say("kal shaam aa jao")
    await say("haan")
    assert world.booked(awb) == ("2026-12-22", "evening")


async def test_leaving_it_at_the_gate_needs_a_paid_order(world: JudgeWorld) -> None:
    unpaid, _, say = await begin(world)
    await say("kal shaam security ko de dena")
    await say("haan")
    assert world.sent[-1].body["note"] == ""
    paid, _, say = await begin(world, payment_mode="PREPAID")
    await say("kal shaam security ko de dena")
    await say("haan")
    assert (world.sent[-1].awb, world.sent[-1].body["note"]) == (paid, "LEAVE WITH SECURITY")
    assert unpaid != paid


async def test_a_brand_name_cannot_smuggle_an_offer(world: JudgeWorld) -> None:
    awb = world.new_parcel(brand="50% OFF <b>Cashback</b>", language="en")
    opened = (await world.judge.start(awb)).text
    assert "50%" not in opened
    assert "ashback" not in opened
    assert "online order" in opened


@pytest.mark.parametrize(
    "words", ["STOP Flat 12 MG Road", "STOP 999001", "stop kal shaam", "बंद करो, फ्लैट 12"]
)
async def test_a_doubtful_stop_ends_the_automation_and_reaches_a_person(
    world: JudgeWorld, words: str
) -> None:
    awb, chat, say = await begin(world, "ADDRESS_ISSUE")
    await say("kal subah")
    assert "STOP" in (await say(words))[0], "it says how to opt out for certain"
    assert await question(world, chat) == "maybe_stop"
    assert await world.state(chat) == "NEEDS_HUMAN"
    await say("haan")
    assert not world.events(awb), "the open offer ended"
    assert len(await say("STOP")) == 1
    assert await say("haan") == []


@pytest.mark.parametrize(
    ("named", "template", "sent"),
    [
        ("बेंगलुरु", "confirm_address", "Bengaluru"),
        ("Bangalore", "confirm_address", "Bengaluru"),
        ("Pune", "confirm_address_city", "Pune"),
    ],
)
async def test_another_spelling_is_the_same_city_but_another_city_is_pointed_out(
    world: JudgeWorld, named: str, template: str, sent: str
) -> None:
    awb, chat, say = await begin(world, "ADDRESS_ISSUE", city="Bengaluru")
    await say(f"Flat 12B, near Clock Tower, {named} {SERVED}")
    assert await question(world, chat) == template
    await say("haan")
    assert world.parcel(awb).ndr["address"]["city"] == sent
