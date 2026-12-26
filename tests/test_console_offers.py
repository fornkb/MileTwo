"""Every offer of a chat, what changed between them, and the receipt of the confirmed one."""

from typing import Any
from uuid import UUID

import pytest
from sqlalchemy import select, update
from sqlalchemy.engine import URL

from app.core.events import record_event
from app.core.proposals import Ended
from app.core.rules import AddressChange, PaymentChange, Reattempt, Return, Slot
from app.db.models import Conversation, Proposal
from app.tms.types import Lane
from tests.desk_world import PILOT_KEY, DeskWorld
from tests.test_console_case import BROKEN, Desk, steps


@pytest.fixture
async def desk(database: URL) -> Any:
    async with DeskWorld.running(database) as world:
        yield Desk(world, await world.staff(), await world.pilot())


async def end_offers(desk: Desk, why: str | None) -> None:
    async with desk.world.engine.begin() as connection:
        await connection.execute(
            update(Proposal)
            .where(Proposal.status == "REVOKED")
            .values(ended_by=why, decided_at=desk.world.clock.now())
        )


async def tell(desk: Desk, event: str, actor: str, **data: Any) -> None:
    """An event as another part of the app stores it."""
    async with desk.world.engine.begin() as connection:
        chat = (
            await connection.execute(
                select(Conversation).where(Conversation.id == desk.conversation_id)
            )
        ).one()
        await record_event(
            connection,
            event,
            tenant_id=chat.tenant_id,
            actor=actor,
            at=desk.world.clock.now(),
            shipment_id=chat.shipment_id,
            case_id=chat.case_id,
            conversation_id=chat.id,
            **data,
        )


async def test_a_declined_return_and_then_one_verified_booking(desk: Desk) -> None:
    case_id = await desk.chat("cancel my order", "no")
    await end_offers(desk, Ended.DECLINED)
    await desk.say("tomorrow morning")
    await desk.say("yes")
    case = await desk.look(case_id)
    first, second = case["offers"]
    assert (first["number"], first["action"], first["status"]) == (1, "rto", "ended")
    assert first["ended_by"] == "declined"
    assert first["ended_why"] == "The customer said no."
    assert first["ended_at"].endswith("+05:30")
    assert (first["what_changed"], first["write_id"], first["result"]) == ([], None, None)
    assert (second["number"], second["status"], second["by_person"]) == (2, "confirmed", False)
    assert (second["ended_by"], second["ended_why"], second["ended_at"]) == (None, None, None)
    assert second["what_changed"] == [{"field": "action", "before": "rto", "after": "reattempt"}]
    [write] = case["writes"]
    assert (second["write_id"], second["result"]) == (write["id"], "verified with the courier")
    receipt = case["receipt"]
    assert (receipt["offer_number"], receipt["write_id"]) == (2, write["id"])
    assert (receipt["change"]["slot"], receipt["change"]["date"]) == ("morning", "2026-12-22")
    assert (receipt["customer_turn"], receipt["executed_by"]) == (4, None)
    assert receipt["result"] == "verified with the courier"
    assert receipt["verified"] == write["verified"]
    assert receipt["verified_at"] == write["verified_at"]
    assert receipt["after"] == {
        "count": 1,
        "offers": [
            {
                "number": 1,
                "action": "rto",
                "ended_by": "declined",
                "ended_why": "The customer said no.",
            }
        ],
    }


async def test_a_new_day_and_slot_are_shown_with_their_values(desk: Desk) -> None:
    case = await desk.look(await desk.chat("tomorrow evening", "day after tomorrow morning"))
    first, second = case["offers"]
    assert (first["status"], first["ended_by"]) == ("ended", "replaced")
    assert first["ended_why"] == "The next offer replaced it."
    assert (second["status"], case["receipt"]) == ("open", None)
    assert second["id"] == case["offer"]["id"]
    assert second["what_changed"] == [
        {"field": "day", "before": "2026-12-22", "after": "2026-12-23"},
        {"field": "slot", "before": "evening", "after": "morning"},
    ]


async def test_offers_of_a_person_and_of_an_address(desk: Desk) -> None:
    case_id = await desk.chat("I want to talk to a person")
    actions = desk.world.services.desk
    who = (desk.pilot.id, desk.conversation_id, "agent-one")
    version = (await desk.look(case_id))["version"]
    version = (await actions.take_over(*who, version=version)).version
    day = desk.world.clock.now().date().replace(day=22)
    parts = {"landmark": "Clock Tower", "city": "Testville", "pincode": "999001"}
    [awb] = desk.world.tms.tenants[PILOT_KEY].shipments
    original = desk.world.parcel(awb, PILOT_KEY).ndr["address"]["line1"]
    for payload in (
        Reattempt(date=day, slot=Slot.EVENING),
        Reattempt(date=day, slot=Slot.EVENING, note="CALL BEFORE ARRIVAL"),
        AddressChange(line1="Flat 12B", **parts),
        AddressChange(line1=original, **parts),
        PaymentChange(),
    ):
        version = (await actions.offer(*who, payload, version=version)).version
    # A refresh after both operator offers must not rewrite the history of either.
    desk.world.parcel(awb, PILOT_KEY).ndr["address"]["line1"] = "Flat 12B"
    await desk.world.services.hints.read_parcel(desk.pilot.id, awb, lane=Lane.START, by="direct")
    await desk.say("yes")
    case = await desk.look(case_id)  # also proves that no address value is in it
    _, note, moved, corrected, paid = case["offers"]
    assert [each["number"] for each in case["offers"]] == [1, 2, 3, 4, 5]
    assert note["what_changed"] == [
        {"field": "note", "before": None, "after": "CALL BEFORE ARRIVAL"}
    ]
    assert moved["what_changed"] == [{"field": "action", "before": "reattempt", "after": "address"}]
    assert moved["change"]["changed_fields"] == ["house and street", "landmark"]
    assert corrected["change"]["changed_fields"] == ["landmark"]
    assert corrected["what_changed"] == [
        {"field": "house and street", "before": None, "after": None}
    ]
    assert (paid["status"], paid["by_person"]) == ("agreed", True)

    await actions.confirm(*who, UUID(paid["id"]), version=case["version"])
    receipt = (await desk.look(case_id))["receipt"]
    assert (receipt["offer_number"], receipt["executed_by"]) == (5, "agent-one")
    assert (receipt["customer_turn"], receipt["after"]["count"]) == (2, 4)


async def test_the_receipt_never_claims_an_unknown_result(desk: Desk) -> None:
    for _ in range(12):
        desk.world.meddle("reattempt", saves=False, answer=(500, BROKEN))
    case = await desk.look(await desk.chat("tomorrow evening", "yes"))
    receipt = case["receipt"]
    assert receipt["result"] == "sent, but the result is not known yet"
    assert (receipt["verified"], receipt["verified_at"]) == (None, None)
    assert receipt["after"] == {"count": 0, "offers": []}


@pytest.mark.parametrize(
    ("code", "why"),
    [
        (None, "This offer ended. The reason was not stored."),
        ("a_code_of_tomorrow", "This offer ended."),
        *((each.value, None) for each in Ended),
    ],
)
async def test_every_end_has_a_plain_line(desk: Desk, code: str | None, why: str | None) -> None:
    case_id = await desk.chat("cancel my order", "no")
    await end_offers(desk, code)
    [offer] = (await desk.look(case_id))["offers"]
    assert offer["ended_by"] == code
    if why is None:
        assert offer["ended_why"] not in (None, "This offer ended.")
    else:
        assert offer["ended_why"] == why


async def test_the_timeline_tells_the_end_of_an_offer(desk: Desk) -> None:
    case_id = await desk.chat("cancel my order")
    await tell(desk, "offer_declined", "customer", code="declined", action="rto", turn=1)
    await tell(desk, "offer_declined", "customer", code="changed", action="reattempt", turn=1)
    await tell(desk, "offer_declined", "customer", code="new_code", action="new_action")
    await tell(desk, "offer_declined", "customer")
    await tell(desk, "recipient_changed", "worker")
    await tell(desk, "recipient_confirmed", "operator:agent-one")
    case = await desk.look(case_id)
    told = [(entry["title"], entry["detail"]) for entry in case["timeline"][-6:]]
    assert told == [
        ("The customer declined the offer", "It was: return of the order."),
        ("The customer asked for something else than the offer", "It was: new delivery."),
        ("The offer ended", None),
        ("The offer ended", None),
        ("The courier names another recipient. Everything stops.", None),
        ("Confirmed that the recipient is right", None),
    ]
    assert steps(case, "desk")[-1]["actor"] == "operator:agent-one"


async def test_the_card_says_what_the_customer_did_not_want(desk: Desk) -> None:
    case_id = await desk.chat("cancel my order", "no")
    for code, line in (
        (Ended.DECLINED, "They said no to the last offer: return of the order"),
        (Ended.CHANGED, "They asked for something else than the last offer: return of the order"),
    ):
        await end_offers(desk, code)
        assert line in (await desk.look(case_id))["handover"]["wants"]
    await end_offers(desk, Ended.TAKEN_OVER)
    assert "last offer" not in (await desk.look(case_id))["handover"]["wants"]
    await desk.say("tomorrow evening")
    assert "last offer" not in (await desk.look(case_id))["handover"]["wants"], "a new one is open"


async def test_a_case_without_offers(desk: Desk) -> None:
    for case_id in (await desk.parcel(), await desk.chat("hello")):
        case = await desk.look(case_id)
        assert (case["offers"], case["receipt"]) == ([], None)


async def test_a_return_with_another_reason(desk: Desk) -> None:
    case_id = await desk.chat("I want to talk to a person")
    actions = desk.world.services.desk
    who = (desk.pilot.id, desk.conversation_id, "agent-one")
    version = (await desk.look(case_id))["version"]
    version = (await actions.take_over(*who, version=version)).version
    for reason in ("CUSTOMER REFUSED", "ORDERED BY MISTAKE"):
        version = (await actions.offer(*who, Return(reason=reason), version=version)).version
    second = (await desk.look(case_id))["offers"][1]
    assert second["what_changed"] == [
        {"field": "reason", "before": "customer refused", "after": "ordered by mistake"}
    ]
