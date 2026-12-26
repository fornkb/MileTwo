"""What the desk reads after a doubt, a no and a payment link. Found by a review."""

from collections.abc import AsyncIterator
from datetime import date
from typing import Any

import pytest
from sqlalchemy import update
from sqlalchemy.engine import URL

from app.core.rules import Reattempt, Slot
from app.db.models import Conversation
from tests.desk_world import DeskWorld
from tests.test_console_case import Desk
from tests.test_console_needs_slot import moved, one
from tests.test_desk_races import Case as DeskCase
from tests.test_desk_races import case, desk
from tests.test_outbox_recheck import leave_in_doubt, verify

__all__ = ["case", "desk"]  # fixtures


@pytest.fixture
async def screen(database: URL) -> AsyncIterator[Desk]:
    async with DeskWorld.running(database) as world:
        yield Desk(world, await world.staff(), await world.pilot())


async def view_of(case: DeskCase) -> Any:
    return (await case.one.get(f"/api/desk/cases/{(await case.row()).case_id}")).body


async def test_a_late_proof_does_not_rewrite_the_doubt(case: DeskCase) -> None:
    write = await leave_in_doubt(case)
    before = [entry["title"] for entry in (await view_of(case))["timeline"]]

    await verify(case, write)

    view = await view_of(case)
    after = [entry["title"] for entry in view["timeline"]]
    assert after[: len(before)] == before
    assert "A person has to check this change" in before
    assert after[len(before) :] == [
        "A doubtful change was checked again",
        "Verified with the courier",
    ]
    # The customer still waits for the news, so the card has it ready.
    assert "Tue 22 Dec" in view["handover"]["suggested_reply"]["text"]


async def test_a_look_without_an_answer_is_on_record_too(case: DeskCase) -> None:
    write = await leave_in_doubt(case)
    for _ in range(2):
        case.desk.meddle("read", saves=False, answer=(500, {}))
    assert (await verify(case, write)).status == 503
    last = (await view_of(case))["timeline"][-1]
    assert last["title"] == "A doubtful change was checked again"
    assert "did not show us the parcel" in last["detail"]


async def test_nobody_suggests_a_time_that_was_just_refused(screen: Desk) -> None:
    case_id = await screen.chat("tomorrow evening", "I want to talk to a person")
    who = (screen.pilot.id, screen.conversation_id, "agent-one")
    people = screen.world.services.desk
    version = (await screen.look(case_id))["version"]
    version = (await people.take_over(*who, version=version)).version
    change = Reattempt(date=date(2026, 12, 22), slot=Slot.EVENING)
    await people.offer(*who, change, version=version)

    await screen.say("no")

    card = (await screen.look(case_id))["handover"]
    assert card["suggested_reply"]["template"] == "ask_when"
    assert card["missing"] == ["Day", "Time of day"]
    assert "They said no to the last offer" in card["wants"]


async def test_a_sent_link_is_never_called_paid(screen: Desk) -> None:
    view = await screen.look(await screen.chat("I will pay online", "yes"))
    receipt = view["receipt"]
    assert receipt["change"]["payment_mode"] == "payment_link"
    assert "no proof of a payment" in receipt["result"]
    assert "no proof of a payment" in receipt["verified"]
    # The worker may already have read the parcel again. The courier then says "pending".
    assert view["shipment"]["payment_mode"] in ("COD", "PREPAID_PENDING")


async def test_an_ended_chat_without_a_delivery_says_so(desk: DeskWorld) -> None:
    awb = await moved(desk, "you are idiots")
    row = await one(await desk.staff(), awb)
    assert (row["tab"], row["needs_slot"]) == ("resolved", True)
    assert row["why_here"] == "The chat ended, but no delivery is booked."


async def test_after_a_stop_nobody_is_asked_to_check_the_recipient(case: DeskCase) -> None:
    async with case.desk.engine.begin() as connection:
        now = case.desk.clock.now()
        await connection.execute(update(Conversation).values(recipient_changed_at=now))
    assert (await view_of(case))["chat"]["check_recipient"]
    await case.act(case.one, "take-over")
    await case.customer.say("STOP")
    assert not (await view_of(case))["chat"]["check_recipient"]
    assert (await case.act(case.one, "confirm-recipient")).status == 409
