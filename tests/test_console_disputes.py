"""The customer says that nobody came. We show it as a claim, and it decides nothing."""

from datetime import timedelta
from typing import Any

import pytest
from sqlalchemy import func, select
from sqlalchemy.engine import URL

from app.console.metrics import summarize
from app.db.models import Conversation, Event
from tests.desk_world import DeskWorld
from tests.test_console_case import Desk, steps
from tests.test_console_metrics import LATER, parcel

PATH = "/api/desk/cases"


@pytest.fixture
async def desk(database: URL) -> Any:
    async with DeskWorld.running(database) as world:
        yield Desk(world, await world.staff(), await world.pilot())


async def disputes(desk: Desk) -> int:
    async with desk.world.engine.connect() as connection:
        query = select(func.count()).where(Event.type == "attempt_disputed")
        return await connection.scalar(query) or 0


@pytest.mark.parametrize("text", ["nobody came yesterday", "koi nahi aaya"])
async def test_the_claim_is_shown_as_a_claim(desk: Desk, text: str) -> None:
    case_id = await desk.chat("hello", text)
    case = await desk.look(case_id)
    dispute = case["attempt_dispute"]
    assert dispute["at"].endswith("+05:30")
    assert (dispute["turn"], dispute["reason_from_courier"]) == (2, "CUSTOMER_NOT_REACHABLE")
    assert dispute["note"] == "This is what the customer says. We did not verify it."
    [line] = [each for each in steps(case, "note") if "nobody came" in each["title"]]
    assert (line["title"], line["actor"]) == ("The customer says that nobody came", "customer")
    assert line["detail"] == "We did not verify it."
    told = "The customer says that nobody came. We did not verify it."
    assert case["handover"]["have"].count(told) == 1
    shown = [each["title"] for each in case["timeline"]] + case["handover"]["have"]
    assert "fake" not in " ".join(shown).lower()


async def test_only_the_first_claim_is_noted(desk: Desk) -> None:
    case_id = await desk.chat("nobody came")
    first = (await desk.look(case_id))["attempt_dispute"]
    desk.world.clock.advance(60)
    await desk.say("nobody came")
    assert (await desk.look(case_id))["attempt_dispute"] == first
    assert await disputes(desk) == 1


@pytest.mark.parametrize(
    "text",
    ["did anybody come?", "koi aaya tha kya?", "the SMS did not come", "sms nahi aaya", "hello"],
)
async def test_a_question_or_a_missing_message_is_no_claim(desk: Desk, text: str) -> None:
    case = await desk.look(await desk.chat(text))
    assert case["attempt_dispute"] is None
    assert not any("nobody came" in fact for fact in case["handover"]["have"])
    assert await disputes(desk) == 0


async def test_it_changes_no_answer(desk: Desk) -> None:
    case_id = await desk.chat("nobody came, tomorrow evening")
    offer = (await desk.look(case_id))["offer"]
    assert offer["change"]["slot"] == "evening"
    await desk.say("yes")
    case = await desk.look(case_id)
    assert case["chat"]["state"] == "RESOLVED"
    assert case["attempt_dispute"]["turn"] == 1


async def test_a_stop_that_says_it_is_still_one_answer_and_then_silence(desk: Desk) -> None:
    case_id = await desk.chat()
    assert len(await desk.say("nobody came. STOP")) == 1
    assert await desk.say("nobody came") == []
    case = await desk.look(case_id)
    assert case["chat"]["state"] == "OPTED_OUT"
    assert case["attempt_dispute"]["turn"] == 1
    assert await disputes(desk) == 1


async def test_the_queue_shows_and_filters_it(desk: Desk) -> None:
    told, _ = await desk.chat("nobody came"), await desk.chat("hello")
    await desk.parcel()
    everything = (await desk.staff.get(PATH, tab="all")).body["cases"]
    assert {row["case_id"]: row["attempt_disputed"] for row in everything}[told] is True
    assert sum(row["attempt_disputed"] for row in everything) == 1
    reply = (await desk.staff.get(PATH, tab="all", attempt_disputed="true")).body
    assert [row["case_id"] for row in reply["cases"]] == [told]
    assert reply["counts"]["all"] == 1
    reply = (await desk.staff.get(PATH, tab="all", attempt_disputed="false")).body
    assert reply["counts"]["all"] == 3


def test_the_metric_counts_those_who_replied() -> None:
    rows = [
        parcel(5, replied=True, disputed=True),
        parcel(5, replied=True),
        parcel(5, replied=True, rearranged=True, final_at=9),
        parcel(5),
        parcel(disputed=True),  # we never wrote, so it is not among those who replied
    ]
    result = summarize(rows, LATER)
    metric = result.disputed_attempts
    assert (metric.value, metric.numerator, metric.denominator) == (33.3, 1, 3)
    assert metric.label == "Customer says that nobody came"
    assert metric.note is not None
    assert "not a finding" in metric.note
    assert result.rescued.numerator == 1
    assert summarize([], LATER).disputed_attempts.value is None


async def test_the_metric_from_stored_chats(desk: Desk) -> None:
    await desk.chat("nobody came")
    await desk.chat("hello")
    today = desk.world.clock.now().date()
    span = {"from": str(today - timedelta(days=5)), "to": str(today)}
    reply = await desk.staff.get("/api/desk/metrics", **span)
    assert reply.status == 200, reply.body
    metric = reply.body["metrics"]["disputed_attempts"]
    assert (metric["numerator"], metric["denominator"]) == (1, 2)
    async with desk.world.engine.connect() as connection:
        stored = select(func.count()).where(Conversation.attempt_disputed_at.is_not(None))
        assert await connection.scalar(stored) == 1
