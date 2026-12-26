"""What a model may and may not do. The model here is a stub: its answers are chosen by the test."""

import re
from typing import Any

import httpx
import pytest
from sqlalchemy import select
from sqlalchemy.engine import URL

from app.agent.guess import from_model
from app.ai.types import Answer, Call, Classified, Intent, SafeInput
from app.core.rules import Slot
from app.db.models import Event, Message, OptOut, TurnUsage
from app.language.types import DayWords, Understood, Want
from tests.eval_world import JudgeWorld, captured_logs, names

SLANG = "arre bhaiya wahi purana jugaad laga do na yaar"  # words that no rule can place


def said(intent: str, **values: Any) -> Classified:
    fields = {
        "day": "none",
        "slot": "none",
        "talks_about_past": False,
        "says_courier_never_came": False,
        "courier_note": "none",
        "language": "hinglish",
        **values,
    }
    return Classified(intent=Intent(intent), **fields)


class StubModel:
    """Answers in order and keeps what it was shown."""

    def __init__(self, *answers: Classified | None) -> None:
        self.answers = list(answers)
        self.seen: list[SafeInput] = []

    async def classify(self, safe: SafeInput, deadline: float) -> Answer:
        self.seen.append(safe)
        result = self.answers.pop(0) if self.answers else None
        outcome = "ok" if result is not None else "timeout"
        return Answer(result, outcome, (Call("gemini", "stub-model", outcome, 12, 90, 30),))


async def begin(world: JudgeWorld, **parcel: Any) -> tuple[str, str, Any]:
    awb = world.new_parcel(**parcel)
    chat = (await world.judge.start(awb)).conversation_id

    async def say(text: str) -> list[str]:
        return (await world.judge.say(chat, text)).texts

    return awb, chat, say


async def rows(world: JudgeWorld, table: Any, *columns: Any) -> list[Any]:
    async with world.engine.connect() as connection:
        return list(await connection.execute(select(*columns).select_from(table)))


async def test_the_day_after_the_offered_one(database: URL) -> None:
    """The example of the brief: "not that day, the next one, and call me first"."""
    model = StubModel(said("reschedule", day="relative_to_proposal", courier_note="call_before"))
    async with JudgeWorld.running(database, classifier=model) as world:
        awb, _, say = await begin(world)
        await say("kal shaam")
        offer = await say("arre nahi, us din nahi, uske agle din 9812345678 pe call karke")
        assert names(offer[0], 23, "evening")
        assert model.seen[0].bot_last_question == "confirm_slot"
        assert model.seen[0].state == "AWAITING_CONFIRMATION"
        assert not re.search(r"\d", model.seen[0].customer_message)
        assert not world.events(awb), "a model's reading is only an offer"
        await say("haan")
        assert world.booked(awb) == ("2026-12-23", "evening")
        assert len(model.seen) == 1, "clear messages never reach a model"


@pytest.mark.parametrize("day", ["none", "tomorrow"])
async def test_a_model_cannot_offer_the_refused_time_again(database: URL, day: str) -> None:
    model = StubModel(said("reschedule", day=day, slot="evening"))
    async with JudgeWorld.running(database, classifier=model) as world:
        awb, chat, say = await begin(world)
        await say("kal shaam")
        await say("no, that is not what I meant")
        assert len(model.seen) == 1
        assert await world.state(chat) == "COLLECTING"
        await say("Hann")
        assert not world.events(awb)


async def test_doubled_yes_confirms_the_latest_offer_without_ai(database: URL) -> None:
    model = StubModel()
    async with JudgeWorld.running(database, classifier=model) as world:
        awb, _, say = await begin(world)
        await say("kal shaam")
        await say("noo")
        await say("parso subah")
        await say("HaNN")
        assert world.booked(awb) == ("2026-12-23", "morning")
        assert not model.seen


async def test_a_model_cannot_confirm_an_offer(database: URL) -> None:
    model = StubModel(said("yes"), said("yes"))
    async with JudgeWorld.running(database, classifier=model) as world:
        awb, chat, say = await begin(world)
        await say("kal shaam")
        again = await say(SLANG)
        assert names(again[0], 22, "evening")
        await say(SLANG)
        assert not world.events(awb)
        assert await world.state(chat) == "NEEDS_HUMAN", "twice unclear"


async def test_a_model_cannot_record_a_stop(database: URL) -> None:
    model = StubModel(said("opt_out"))
    async with JudgeWorld.running(database, classifier=model) as world:
        awb, chat, say = await begin(world)
        await say(SLANG)
        assert await world.state(chat) == "NEEDS_HUMAN"
        assert await world.count(OptOut) == 0
        assert not world.parcel(awb).opted_out
        assert len(await say("STOP")) == 1
        assert await say(SLANG) == []
        assert len(model.seen) == 1, "nobody reads for a customer who said STOP"


async def test_an_address_never_reaches_a_model(database: URL) -> None:
    model = StubModel()
    async with JudgeWorld.running(database, classifier=model) as world:
        _, _, say = await begin(world, reason="ADDRESS_ISSUE")
        for text in (
            "gali wala purana makaan jugaad ke bagal me",
            "Flat 12B near Clock Tower",
            "bas wahi jugaad wala area",
            "999001",
            "haan wahi purana jugaad",
        ):
            await say(text)
        assert model.seen == []
        reasons = {
            row.classifier_skip_reason
            for row in await rows(world, Message, Message.classifier_skip_reason, Message.kind)
            if row.kind == "inbound"
        }
        assert reasons <= {"address_talk", "clear"}


async def test_known_details_are_hidden_and_the_rest_arrives(database: URL) -> None:
    model = StubModel(said("reschedule", day="tomorrow"))
    async with JudgeWorld.running(database, classifier=model) as world:
        with captured_logs() as logs:
            _, _, say = await begin(world, name="Sentinel Naam", phone="9812345678")
            offer = await say("Sentinel Naam bol raha hu, 98123 45678, jugaad laga do yaar")
            assert names(offer[0].split("?")[0], 22, "evening")
        seen = model.seen[0].customer_message
        for private in ("Sentinel", "Naam", "98123", "45678"):
            assert private not in seen
        assert "jugaad" in seen, "unfamiliar words alone are no reason to hide a message"
        assert "jugaad" not in logs.getvalue()
        stored = [
            row.classifier_input
            for row in await rows(world, Message, Message.classifier_input)
            if row.classifier_input
        ]
        assert stored == [seen]


async def test_every_reading_is_counted_without_text(database: URL) -> None:
    model = StubModel(said("reschedule", day="tomorrow"), None)
    async with JudgeWorld.running(database, classifier=model) as world:
        _, _, say = await begin(world)
        await say("kal shaam")
        await say(SLANG)
        used = [
            (row.turn, row.understood_by, row.provider, row.error_category)
            for row in await rows(world, TurnUsage, TurnUsage)
        ]
        assert used == [
            (1, "rules", None, None),
            (2, "rules", None, None),
            (2, "ai", "gemini", None),
        ]
        via = [
            row.data["via"]
            for row in await rows(world, Event, Event.type, Event.data)
            if row.type in ("offer_shown", "reply_sent")
        ]
        assert via == ["rules", "ai"]


@pytest.mark.parametrize("enabled", [True, False])
async def test_without_an_answer_the_rules_ask_once_and_then_call_a_person(
    database: URL, enabled: bool
) -> None:
    model = StubModel()
    async with JudgeWorld.running(database, classifier=model, ai_enabled=enabled) as world:
        awb, chat, say = await begin(world)
        await say(SLANG)
        assert await world.state(chat) == "COLLECTING"
        await say(SLANG)
        assert await world.state(chat) == "NEEDS_HUMAN"
        await say("kal shaam")
        await say("haan")
        assert world.booked(awb) == ("2026-12-22", "evening")
        assert len(model.seen) == (2 if enabled else 0)


def test_how_a_reading_becomes_facts() -> None:
    rules = Understood(unknown=True)
    past = from_model(said("reschedule", day="tomorrow", talks_about_past=True), rules, None)
    assert past.day is None
    assert past.deliver
    assert past.guessed
    later = from_model(said("reschedule", day="later"), rules, None)
    assert later.day == DayWords(beyond=True)
    assert from_model(said("reschedule", day="relative_to_proposal"), rules, None).day is None
    slot = from_model(said("reschedule", slot="morning", day="fri"), rules, None)
    assert (slot.slot, slot.day) == (Slot.MORNING, DayWords(weekday=4))
    for intent, want in (
        ("fix_address", Want.ADDRESS),
        ("pay_online", Want.PAY_ONLINE),
        ("return_order", Want.RETURN),
        ("not_ordered", Want.NOT_ORDERED),
        ("ask_discount_or_refund", Want.DISCOUNT),
        ("want_human", Want.HUMAN),
    ):
        assert from_model(said(intent), rules, None).want is want
    assert not from_model(said("yes"), rules, None).plain_yes
    assert from_model(said("unclear"), rules, None).unknown


def test_a_model_cannot_turn_a_refusal_into_a_delivery() -> None:
    """Groq once read "I do not want it, take it back" as a wish for a delivery."""
    refused = Understood(no=True, unknown=True)
    vague = from_model(said("reschedule"), refused, None)
    assert vague.unknown
    assert not vague.deliver
    named = from_model(said("reschedule", day="fri"), refused, None)
    assert named.deliver, "a day of its own is a wish: not tomorrow, Friday"
    assert from_model(said("reschedule"), Understood(unknown=True), None).deliver


async def catch_up(world: JudgeWorld) -> None:
    """What the background does first after a start. It waits in real time, so we call it."""
    await world.work()
    worker = world.app.state.worker
    await world.app.state.services._jobs(worker.leadership)


async def test_the_daily_cap_of_a_provider_survives_a_restart(database: URL) -> None:
    """A host that restarts often must not use up a free quota that it thinks is untouched."""
    asked: list[str] = []

    async def provider(request: httpx.Request) -> httpx.Response:
        asked.append(request.url.host)
        form = said("unclear").model_dump_json()
        part = {"content": {"parts": [{"text": form}]}, "finishReason": "STOP"}
        return httpx.Response(200, json={"candidates": [part]})

    async with JudgeWorld.running(
        database,
        ai_transport=httpx.MockTransport(provider),
        gemini_api_key="made-up-key",
        gemini_max_per_day=2,
    ) as world:
        for _ in range(2):
            _, _, say = await begin(world)
            await say(SLANG)
            world.app.state.services.ai_use_known = False
            await catch_up(world)
        assert len(asked) == 2, "calls of this process are not counted twice"
        world.clock.advance(1)
        await world.restart()
        await catch_up(world)
        _, _, say = await begin(world)
        assert await say(SLANG), "the rules answer without a model"
        assert len(asked) == 2, "the cap of the day is used up"

        world.clock.advance(24 * 3600)
        await world.restart()
        await catch_up(world)
        _, _, say = await begin(world)
        await say(SLANG)
        assert len(asked) == 3, "a new day, a new cap"
