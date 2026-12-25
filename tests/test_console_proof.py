"""The three copies of a change. The one rule above all: "shows" needs the courier's own word.

The customer's page, the queue and the case must always tell the same story.
"""

import asyncio
import re
from collections.abc import AsyncIterator
from typing import Any

import pytest
from sqlalchemy import select, update
from sqlalchemy.engine import URL
from sqlalchemy.exc import DBAPIError

from app.db.models import Message
from fake_tms.faults import Fault
from tests.desk_world import PILOT_KEY, Browser, DeskWorld
from tests.test_console_case import Desk
from tests.test_console_queue import change_case
from tests.test_desk_races import Case as DeskCase
from tests.test_desk_races import case, desk
from tests.test_outbox_recheck import leave_in_doubt, verify

__all__ = ["case", "desk"]  # fixtures
TUESDAY_EVENING = {"action": "reattempt", "date": "2026-12-22", "slot": "evening"}
WEDNESDAY_MORNING = {"action": "reattempt", "date": "2026-12-23", "slot": "morning"}
NOTHING = ("none", "none", "none")


@pytest.fixture
async def screen(database: URL) -> AsyncIterator[Desk]:
    async with DeskWorld.running(database) as world:
        yield Desk(world, await world.staff(), await world.pilot())


def states(proof: dict[str, Any]) -> tuple[str, str, str]:
    return proof["customer"]["state"], proof["booking"]["state"], proof["courier"]["state"]


async def at_the_desk(screen: Desk, case_id: str) -> dict[str, Any]:
    """The queue and the case show the same bill."""
    view = await screen.look(case_id)
    queue = await screen.staff.get("/api/desk/cases", tab="all")
    (row,) = (each for each in queue.body["cases"] if each["case_id"] == case_id)
    assert row == view["row"]
    assert row["proof"] == view["proof"]
    return dict(view["proof"])


async def why(case: DeskCase) -> str | None:
    """The same code for the row in the queue and for the headline of the case."""
    case_id = str((await case.row()).case_id)
    rows = (await case.one.get("/api/desk/cases?tab=all")).body["cases"]
    (row,) = (each for each in rows if each["case_id"] == case_id)
    view = (await case.one.get(f"/api/desk/cases/{case_id}")).body
    assert view["row"]["why_code"] == row["why_code"]
    code = row["why_code"]
    assert code is None or isinstance(code, str)
    return code


async def proof_of(case: DeskCase) -> dict[str, Any]:
    """The customer's page and the desk show the same, except for the customer's own words."""
    seen = (await case.customer.look()).body["proof"]
    view = (await case.one.get(f"/api/desk/cases/{(await case.row()).case_id}")).body["proof"]
    for proof in (seen, view):
        proof["customer"].pop("words")
    assert seen == view
    return dict(view)


# --- From the offer to the proof


async def test_an_offer_fills_only_the_first_copy(screen: Desk) -> None:
    case_id = await screen.chat()
    assert states(await at_the_desk(screen, case_id)) == NOTHING

    await screen.say("tomorrow evening")

    proof = await at_the_desk(screen, case_id)
    assert states(proof) == ("asked", "none", "none")
    assert proof["customer"]["value"] == TUESDAY_EVENING
    assert (proof["customer"]["words"], proof["customer"]["before"]) == (None, None)


async def test_a_changed_offer_keeps_the_one_before_it_until_the_proof(screen: Desk) -> None:
    case_id = await screen.chat("tomorrow evening", "day after tomorrow morning")
    proof = await at_the_desk(screen, case_id)
    assert (proof["customer"]["value"], proof["customer"]["before"]) == (
        WEDNESDAY_MORNING,
        TUESDAY_EVENING,
    )

    await screen.say("yes")

    proof = await at_the_desk(screen, case_id)
    assert states(proof) == ("agreed", "sent", "shows")
    assert proof["customer"]["before"] == TUESDAY_EVENING
    assert proof["customer"]["words"] == "yes"
    assert proof["courier"]["value"] == proof["booking"]["value"] == WEDNESDAY_MORNING
    assert (proof["booking"]["tries"], proof["booking"]["key"][0]) == (1, "…")
    assert proof["courier"]["at"] is not None


async def test_a_refused_booking_leaves_nothing_behind(screen: Desk) -> None:
    case_id = await screen.chat("tomorrow evening")
    refused = {"error": {"code": "BAD_SLOT", "message": "x"}}
    screen.world.meddle("reattempt", saves=False, answer=(422, refused))
    await screen.say("yes")
    assert (await screen.look(case_id))["writes"][-1]["state"] == "FAILED"
    assert (await at_the_desk(screen, case_id))["courier"]["state"] == "none"
    assert (await at_the_desk(screen, case_id))["booking"]["state"] == "none"


async def test_an_address_is_never_part_of_it(screen: Desk) -> None:
    case_id = await screen.chat("Flat 12B, landmark Clock Tower, pincode 999002")
    proof = await at_the_desk(screen, case_id)  # look() refuses every private part
    assert proof["customer"]["value"] == {"action": "address", "date": None, "slot": None}

    await screen.say("yes, Flat 12B is right")
    assert "12B" not in str(await at_the_desk(screen, case_id))


# --- A person's offer


async def test_a_yes_to_a_person_waits_for_that_person(case: DeskCase) -> None:
    await case.act(case.one, "take-over")
    offer = await case.offer(case.one)
    assert states(await proof_of(case)) == ("asked", "none", "none")
    await case.customer.say("yes")
    assert states(await proof_of(case)) == ("agreed", "ready", "none")

    reply = await case.act(case.one, "confirm", offer_id=offer)

    assert reply.body["result"] == "done"
    assert states(await proof_of(case)) == ("agreed", "sent", "shows")


async def test_while_the_courier_has_not_answered(case: DeskCase) -> None:
    await case.customer.say("tomorrow evening")
    offer = (await case.customer.look()).body["offer_id"]
    hold = case.desk.meddle("reattempt", hold=True)
    yes = asyncio.create_task(case.customer.send(button="yes", offer_id=offer))
    await hold.arrived.wait()
    other = await case.desk.browser()
    seen = (await other.get(f"/api/chat/{case.customer.token}", after=0)).body
    assert (states(seen["proof"]), seen["status"]) == (
        ("agreed", "sending", "waiting"),
        "confirming",
    )
    hold.release.set()
    assert states((await yes).body["proof"]) == ("agreed", "sent", "shows")


# --- No clear answer, and something else


async def test_a_doubt_has_no_value_and_no_stamp(case: DeskCase) -> None:
    write = await leave_in_doubt(case)
    proof = await proof_of(case)
    assert states(proof) == ("agreed", "sent", "unknown")
    assert proof["courier"] == {"state": "unknown", "value": None, "at": None}

    assert (await verify(case, write)).body["finding"] == "proven"

    proof = await proof_of(case)
    assert (states(proof)[2], proof["courier"]["value"]) == ("shows", TUESDAY_EVENING)
    view = (await case.one.get(f"/api/desk/cases/{(await case.row()).case_id}")).body
    assert [each["proven_by"] for each in view["writes"]] == ["read"]
    assert [each["status"] for each in view["timeline"] if "checked again" in each["title"]] == [
        "proven"
    ]


async def test_a_look_that_finds_nothing_stays_unknown(case: DeskCase) -> None:
    write = await leave_in_doubt(case, saved=False)
    assert (await verify(case, write)).body["finding"] == "unchanged"
    assert states(await proof_of(case))[2] == "unknown"


async def test_a_look_that_finds_something_else_shows_it(case: DeskCase) -> None:
    write = await leave_in_doubt(case)
    parcel = case.desk.parcel(case.awb, PILOT_KEY)
    booked, parcel.next_attempt = (
        parcel.next_attempt,
        {"date": "2026-12-23", "slot": "morning"},
    )

    assert (await verify(case, write)).body["finding"] == "different"

    proof = await proof_of(case)
    assert (states(proof)[2], proof["courier"]["value"]) == ("differs", WEDNESDAY_MORNING)
    assert proof["courier"]["at"] is not None
    assert await why(case) == "conflicting_evidence", "the headline tells the same story"
    # The next look counts, not the one before.
    parcel.next_attempt = booked
    assert (await verify(case, write)).body["finding"] == "proven"
    assert states(await proof_of(case))[2] == "shows"


async def test_our_time_without_our_booking_is_no_other_time(case: DeskCase) -> None:
    """The parcel shows our time, but its story does not. Then nobody can say what is true."""
    write = await leave_in_doubt(case)
    case.desk.parcel(case.awb, PILOT_KEY).timeline.pop()

    assert (await verify(case, write)).body["finding"] == "different"

    assert states(await proof_of(case))[2] == "unknown"
    assert await why(case) != "conflicting_evidence", "it is the time that we sent"


async def test_a_difference_that_is_gone_is_a_doubt_again(case: DeskCase) -> None:
    write = await leave_in_doubt(case, saved=False)
    parcel = case.desk.parcel(case.awb, PILOT_KEY)
    parcel.next_attempt = {"date": "2026-12-23", "slot": "morning"}
    assert (await verify(case, write)).body["finding"] == "different"
    assert await why(case) == "conflicting_evidence"

    parcel.next_attempt = None
    assert (await verify(case, write)).body["finding"] == "unchanged"

    assert states(await proof_of(case))[2] == "unknown"
    assert await why(case) == "in_doubt"


async def test_a_return_instead_of_our_booking(case: DeskCase) -> None:
    write = await leave_in_doubt(case)
    case.desk.parcel(case.awb, PILOT_KEY).status = "RTO_CONFIRMED"
    await verify(case, write)
    assert (await proof_of(case))["courier"]["value"] == {
        "action": "rto",
        "date": None,
        "slot": None,
    }


# --- STOP


async def test_a_stop_is_shown_by_the_courier_only_after_it_answered(case: DeskCase) -> None:
    await case.customer.say("tomorrow evening")
    case.desk.tms.faults.outage = Fault.UNREACHABLE

    assert (await case.customer.send(button="stop")).status == 200

    proof = await proof_of(case)
    assert proof["customer"]["state"] == "stopped"
    assert proof["courier"]["state"] == "none"
    case.desk.tms.faults.outage = None

    async def told() -> bool:
        case.desk.clock.advance(60)
        case.desk.app.state.worker.wake()
        return states(await proof_of(case))[2] == "shows"

    await case.desk.until(told, "the courier hears of the STOP")
    proof = await proof_of(case)
    assert states(proof) == ("stopped", "sent", "shows")
    assert proof["courier"]["value"]["action"] == "opt_out"
    own = (await case.customer.look()).body["proof"]["customer"]
    assert own["words"] == "STOP"


async def test_a_stop_that_the_courier_told_us_was_not_sent_by_us(case: DeskCase) -> None:
    write = await leave_in_doubt(case)
    case.desk.parcel(case.awb, PILOT_KEY).opted_out = True
    await verify(case, write)
    view = (await case.one.get(f"/api/desk/cases/{(await case.row()).case_id}")).body
    assert states(view["proof"]) == ("stopped", "none", "shows")
    assert view["proof"]["customer"]["words"] is None


async def test_a_stop_on_another_parcel_says_nothing_about_this_one(case: DeskCase) -> None:
    await case.customer.say("tomorrow evening")
    phone = case.desk.parcel(case.awb, PILOT_KEY).ndr["customer"]["phone"]
    other = case.desk.new_parcel(PILOT_KEY, phone=phone)
    case.desk.parcel(other, PILOT_KEY).opted_out = True  # only this one, at the courier

    await case.desk.services.agent.start(await case.desk.pilot(), other)  # reads the parcel

    assert states(await proof_of(case)) == ("stopped", "none", "none")
    page = (await case.customer.look()).body
    assert (page["status"], page["opted_out"], page["closed"]) == ("opted_out", True, True)
    assert (page["offer"], page["quick_replies"]) == (None, [])


# --- The customer's page around it


async def test_the_page_knows_where_the_offer_stands_and_which_message_is_proven(
    case: DeskCase,
) -> None:
    offered = (await case.customer.send(text="tomorrow evening")).body
    offer = offered["offer"]
    (message,) = (each for each in offered["messages"] if each["seq"] == offer["seq"])
    assert (offer["id"], offer["value"]) == (offered["offer_id"], TUESDAY_EVENING)
    assert offer["shown"] == ["Tue 22 Dec", "evening"]
    assert all(part in message["text"] for part in offer["shown"])
    assert (message["proven"], message["shown"]) == (None, [])
    assert offered["more_label"] == "Something else"

    done = (await case.customer.send(button="yes", offer_id=offer["id"])).body

    assert done["offer"] is None
    (told,) = (each for each in done["messages"] if each["proven"] is not None)
    assert told["proven"] == TUESDAY_EVENING
    assert all(part in told["text"] for part in told["shown"])
    assert len(told["shown"]) == 2


# --- What the desk gets besides


async def test_our_own_texts_come_in_english_too(screen: Desk) -> None:
    case_id = await screen.chat(
        "कल शाम", "Flat 12B, landmark Clock Tower, pincode 999002", language="hi", city="Varanasi"
    )
    messages = (await screen.look(case_id))["messages"]
    ours = [each for each in messages if each["sender"] != "customer"]
    theirs = [each for each in messages if each["sender"] == "customer"]
    assert len(ours) == 3
    greeting, offer, address = ours
    assert not any(re.search("[\u0900-\u097f]", each["english"]) for each in (greeting, offer))
    assert greeting["template"].startswith("opener")
    assert "Tue 22 Dec" in offer["english"]
    # The customer went on in English, and so did we. Then there is nothing to say twice.
    assert (address["english"], address["text"].endswith("[address]")) == (None, True)
    assert all(each["english"] is None for each in theirs)


async def test_the_english_text_can_never_change(screen: Desk) -> None:
    await screen.chat(language="hi", city="Varanasi")
    with pytest.raises(DBAPIError):
        async with screen.world.engine.begin() as connection:
            await connection.execute(update(Message).values(english="something else"))


async def test_an_english_chat_has_nothing_twice(screen: Desk) -> None:
    case_id = await screen.chat("tomorrow evening", "yes")
    assert {each["english"] for each in (await screen.look(case_id))["messages"]} == {None}
    async with screen.world.engine.connect() as connection:
        rows = (await connection.execute(select(Message))).all()
    assert all(row.english is None for row in rows if row.sender == "customer")


async def test_the_suggestion_has_its_english_and_what_the_customer_named(screen: Desk) -> None:
    case_id = await screen.chat("कल शाम", "किसी व्यक्ति से बात करें", language="hi", city="Varanasi")
    card = (await screen.look(case_id))["handover"]
    assert (card["day"], card["slot"]) == ("2026-12-22", "evening")
    assert "Tue 22 Dec" in card["suggested_reply"]["english"]
    assert not card["suggested_reply"]["text"].isascii()


async def test_the_results_show_each_parcel_with_its_bill(screen: Desk) -> None:
    booked = await screen.chat("tomorrow evening", "yes")
    person = await screen.chat("I want to talk to a person")
    fresh = await screen.parcel(city="Sampleton", brand="Other")
    reply = (await screen.staff.get("/api/desk/metrics")).body
    places = {place["key"]: place for place in reply["places"]}
    assert {key: place["count"] for key, place in places.items()} == {
        "rearranged": 1,
        "person": 1,
        "none": 1,
    }
    assert [places[key]["parcels"][0]["case_id"] for key in places] == [booked, person, fresh]
    (bill,) = places["rearranged"]["parcels"]
    assert bill["proof"] == (await screen.look(booked))["proof"]
    assert (places["none"]["parcels"][0]["brand"], reply["metrics"]["rescued"]["numerator"]) == (
        "Other",
        1,
    )
    visitor = await screen.world.visitor()
    theirs = str((await visitor.get("/api/desk/metrics")).body)
    assert not any(each in theirs for each in (booked, person, fresh))


async def rows_with(staff: Browser, **params: Any) -> list[str]:
    reply = await staff.get("/api/desk/cases", tab="all", **params)
    assert reply.status == 200, reply.body
    return [row["awb"] for row in reply.body["cases"]]


async def test_find_by_the_last_digits_and_by_the_second_attempt(screen: Desk) -> None:
    first = (await screen.look(await screen.parcel()))["shipment"]["awb"]
    second = (await screen.look(await screen.parcel(city="Sampleton", brand="Other")))["shipment"][
        "awb"
    ]
    assert await rows_with(screen.staff, awb=first[-4:]) == [first]
    assert await rows_with(screen.staff, awb="%") == []
    assert await rows_with(screen.staff, second_attempt=True) == []
    await change_case(screen.world, second, attempt_no=2)
    assert await rows_with(screen.staff, second_attempt=True) == [second]


async def test_the_filter_lists_hold_only_what_this_person_may_see(screen: Desk) -> None:
    await screen.parcel(city="Sampleton", brand="Other Brand")
    visitor = await screen.world.visitor()
    assert (await screen.staff.get("/api/desk/facets")).body == {
        "brands": ["Other Brand"],
        "cities": ["Sampleton"],
    }
    assert "Other Brand" not in str((await visitor.get("/api/desk/facets")).body)
    assert (await (await screen.world.browser()).get("/api/desk/facets")).status == 401


async def test_the_reason_is_also_a_code(screen: Desk) -> None:
    case_id = await screen.chat("I want to talk to a person")
    row = (await screen.look(case_id))["row"]
    assert (row["tab"], row["why_code"]) == ("needs_human", "wants_human")
    offered = (await screen.look(await screen.chat("tomorrow evening")))["row"]
    assert (offered["tab"], offered["why_code"]) == ("active", None)
