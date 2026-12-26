"""Parcels with a verified change that still have no delivery slot."""

from collections.abc import AsyncIterator
from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy import insert, select, update
from sqlalchemy.engine import URL

from app.core.rules import Payload, PaymentChange
from app.db.models import Case, Conversation, Outbox, Shipment
from app.tms.types import Lane
from tests.desk_world import PILOT_KEY, Browser, DeskWorld
from tests.test_console_queue import PATH, awbs, change, change_case, chat, rows

ADDRESS = "Flat 12B, landmark Clock Tower, pincode 999001"


@pytest.fixture
async def desk(database: URL) -> AsyncIterator[DeskWorld]:
    async with DeskWorld.running(database) as world:
        yield world


async def moved(desk: DeskWorld, *more: str, **values: Any) -> str:
    """A parcel with a verified new address."""
    values.setdefault("reason", "ADDRESS_ISSUE")
    return await chat(desk, await desk.pilot(), ADDRESS, "yes", *more, **values)


async def one(browser: Browser, awb: str) -> dict[str, Any]:
    [row] = await rows(browser, tab="all", awb=awb)
    return row


async def by_person(desk: DeskWorld, staff: Browser, awb: str, payload: Payload) -> None:
    """A person offers it, the customer agrees and the person executes it."""
    actions, pilot = desk.services.desk, await desk.pilot()
    row = await one(staff, awb)
    async with desk.engine.connect() as connection:
        chat_id = await connection.scalar(
            select(Conversation.id)
            .join(Shipment, Shipment.id == Conversation.shipment_id)
            .where(Shipment.awb == awb)
        )
    assert chat_id is not None
    who = (pilot.id, chat_id, "agent-one")
    version = row["version"]
    if row["owner"] != "human":
        version = (await actions.take_over(*who, version=version)).version
    await actions.offer(*who, payload, version=version)
    await desk.services.agent.receive(chat_id, "yes", source="pilot")
    case = (await staff.get(f"{PATH}/{row['case_id']}")).body
    await actions.confirm(*who, UUID(case["offer"]["id"]), version=case["version"])


async def set_write(desk: DeskWorld, awb: str, action: str, **values: Any) -> None:
    mine = select(Shipment.id).where(Shipment.awb == awb).scalar_subquery()
    async with desk.engine.begin() as connection:
        await connection.execute(
            update(Outbox)
            .where(Outbox.shipment_id == mine, Outbox.action == action)
            .values(**values)
        )


async def test_a_new_address_alone_books_nothing(desk: DeskWorld) -> None:
    staff = await desk.staff()
    awb = await moved(desk)
    row = await one(staff, awb)
    assert (row["needs_slot"], row["done_so_far"]) == (True, ["address changed"])
    assert await awbs(staff, tab="all", needs_slot="true") == [awb]


async def test_a_payment_link_is_never_called_paid(desk: DeskWorld) -> None:
    staff = await desk.staff()
    pilot = await desk.pilot()
    awb = await chat(desk, pilot, "I want to talk to a person")
    await by_person(desk, staff, awb, PaymentChange())
    shipment = desk.parcel(awb, PILOT_KEY)
    assert shipment.payment_mode == "PREPAID_PENDING"
    await desk.services.hints.read_parcel(pilot.id, awb, lane=Lane.START, by="direct")
    row = await one(staff, awb)
    assert (row["needs_slot"], row["done_so_far"]) == (True, ["payment link sent"])
    assert row["tab"] == "needs_human"
    shipment.payment_mode = "PREPAID"
    await desk.services.hints.read_parcel(pilot.id, awb, lane=Lane.START, by="direct")
    assert (await one(staff, awb))["done_so_far"] == ["order paid"]


async def test_a_verified_booking_or_return_ends_it(desk: DeskWorld) -> None:
    staff = await desk.staff()
    booked = await moved(desk, "tomorrow evening", "yes")
    row = await one(staff, booked)
    assert (row["needs_slot"], row["done_so_far"]) == (False, ["address changed"])
    returned = await moved(desk, "cancel my order", "yes")
    for awb in (booked, returned):
        await change(desk, awb, state="COLLECTING")
        assert (await one(staff, awb))["needs_slot"] is False, "the write itself counts"
    async with desk.engine.connect() as connection:
        done = await connection.execute(select(Outbox.action).where(Outbox.state == "SUCCEEDED"))
    assert sorted(done.scalars()) == ["address", "address", "reattempt", "rto"]


@pytest.mark.parametrize(
    ("state", "expected"),
    [
        ("PENDING", False),
        ("IN_FLIGHT", False),
        ("UNCERTAIN", False),
        ("REVIEW", False),
        ("FAILED", True),  # proven not done, so the parcel still has no slot
        ("CANCELLED", True),
    ],
)
async def test_an_open_booking_is_not_a_missing_one(
    desk: DeskWorld, state: str, expected: bool
) -> None:
    staff = await desk.staff()
    awb = await moved(desk, "tomorrow evening", "yes")
    unclear = state == "UNCERTAIN"
    await set_write(desk, awb, "reattempt", state=state, verified_at=None, ever_uncertain=unclear)
    await change(desk, awb, state="COLLECTING")
    await change_case(desk, awb, status="open")
    assert (await one(staff, awb))["needs_slot"] is expected


async def test_an_address_that_is_not_verified_does_not_count(desk: DeskWorld) -> None:
    staff = await desk.staff()
    awb = await moved(desk)
    await set_write(desk, awb, "address", state="FAILED", verified_at=None)
    row = await one(staff, awb)
    assert (row["needs_slot"], row["done_so_far"]) == (False, [])


async def test_stopped_closed_and_resolved_parcels_need_none(desk: DeskWorld) -> None:
    staff = await desk.staff()
    await moved(desk, "STOP")
    for status in ("closed", "superseded"):
        await change_case(desk, await moved(desk), status=status)
    await change(desk, await moved(desk), state="RESOLVED")
    assert await awbs(staff, tab="all", needs_slot="true") == []
    goodbye = await moved(desk)
    await change(desk, goodbye, state="CLOSED")
    assert await awbs(staff, tab="all", needs_slot="true") == [goodbye], "easy to forget"


async def test_a_stop_about_another_parcel_of_the_same_customer(desk: DeskWorld) -> None:
    pilot, staff = await desk.pilot(), await desk.staff()
    awb = await moved(desk, phone="9000000177")
    assert (await one(staff, awb))["needs_slot"] is True
    await chat(desk, pilot, "STOP", phone="9000000177")
    assert (await one(staff, awb))["needs_slot"] is False


async def test_the_filter_works_with_tabs_counts_and_other_filters(desk: DeskWorld) -> None:
    pilot, staff = await desk.pilot(), await desk.staff()
    waits = await moved(desk, brand="Brand A")
    person = await moved(desk, "I want to talk to a person", brand="Brand B")
    other = await chat(desk, pilot, "tomorrow evening", brand="Brand A")
    assert await awbs(staff, tab="active", needs_slot="true") == [waits]
    assert await awbs(staff, tab="needs_human", needs_slot="true") == [person]
    assert await awbs(staff, tab="all", needs_slot="true", brand="Brand A") == [waits]
    assert set(await awbs(staff, tab="all", needs_slot="false")) == {waits, person, other}
    counts = (await staff.get(PATH, tab="resolved")).body["counts"]
    assert counts == {"needs_human": 1, "active": 2, "resolved": 0, "all": 3, "needs_slot": 2}
    counts = (await staff.get(PATH, needs_slot="true", brand="Brand B")).body["counts"]
    assert counts == {"needs_human": 1, "active": 0, "resolved": 0, "all": 1, "needs_slot": 1}
    assert (await staff.get(PATH, needs_slot="perhaps")).status == 422


async def test_only_the_current_failed_delivery_counts(desk: DeskWorld) -> None:
    """The slot of a new failure is not saved by a change for an old one."""
    staff = await desk.staff()
    awb = await moved(desk)
    newer_id = uuid4()
    async with desk.engine.begin() as connection:
        old = (await connection.execute(select(Case))).one()._mapping
        newer = {**old, "id": newer_id, "ndr_id": "N-newer", "attempt_no": 2}
        await connection.execute(insert(Case).values(**newer))
        await connection.execute(update(Shipment).values(active_case_id=newer_id))
    row = await one(staff, awb)
    assert (row["needs_slot"], row["done_so_far"]) == (False, [])
