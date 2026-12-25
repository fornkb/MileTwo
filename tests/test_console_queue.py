"""The queue over HTTP: tabs, filters, order, pages, and nobody else's parcels."""

import json
from collections.abc import AsyncIterator
from datetime import timedelta
from typing import Any
from uuid import UUID

import pytest
from sqlalchemy import insert, select, update
from sqlalchemy.engine import URL

from app.core.tenants import Source, TenantContext
from app.db.models import Case, Conversation, DeskSession, OptOut, Shipment
from app.tms.types import Lane
from tests.desk_world import DEMO_KEY, PILOT_KEY, Browser, DeskWorld
from tests.eval_world import captured_logs, december

PATH = "/api/desk/cases"


@pytest.fixture
async def desk(database: URL) -> AsyncIterator[DeskWorld]:
    async with DeskWorld.running(database) as world:
        yield world


async def parcel(desk: DeskWorld, tenant: TenantContext, **more: Any) -> str:
    """A failed delivery that we have read. Nobody has written to the customer.

    Each one gets an own phone number, because a STOP holds for all parcels of a number.
    """
    more.setdefault("phone", f"90000001{len(desk.secrets):02d}")
    awb = desk.new_parcel(tenant.credential.key.get_secret_value(), **more)
    await desk.services.hints.read_parcel(tenant.id, awb, lane=Lane.START, by="direct")
    return awb


async def chat(desk: DeskWorld, tenant: TenantContext, *said: str, **more: Any) -> str:
    awb = await parcel(desk, tenant, **more)
    started = await desk.services.agent.start(tenant, awb)
    for text in said:
        await desk.services.agent.receive(started.conversation_id, text, source=tenant.source)
    return awb


async def change(desk: DeskWorld, awb: str, **values: Any) -> None:
    """Set a chat to a state directly, where the way to it does not matter."""
    mine = select(Shipment.id).where(Shipment.awb == awb).scalar_subquery()
    async with desk.engine.begin() as connection:
        await connection.execute(
            update(Conversation).where(Conversation.shipment_id == mine).values(**values)
        )


async def change_case(desk: DeskWorld, awb: str, **values: Any) -> None:
    mine = select(Shipment.id).where(Shipment.awb == awb).scalar_subquery()
    async with desk.engine.begin() as connection:
        await connection.execute(update(Case).where(Case.shipment_id == mine).values(**values))


async def tenant_of(desk: DeskWorld, visitor: Browser) -> TenantContext:
    """The newest demo session is the one that just entered."""
    async with desk.engine.connect() as connection:
        found = await connection.scalar(
            select(DeskSession.tenant_id)
            .where(DeskSession.kind == "demo")
            .order_by(DeskSession.expires_at.desc(), DeskSession.created_at.desc())
            .limit(1)
        )
    assert found is not None
    assert visitor.csrf
    return await desk.services.tenants.load(found)


async def rows(browser: Browser, **params: Any) -> list[dict[str, Any]]:
    reply = await browser.get(PATH, **params)
    assert reply.status == 200, reply.body
    return list(reply.body["cases"])


async def awbs(browser: Browser, **params: Any) -> list[str]:
    return [row["awb"] for row in await rows(browser, **params)]


async def test_each_case_is_in_the_tab_that_its_state_says(desk: DeskWorld) -> None:
    pilot = await desk.pilot()
    staff = await desk.staff()
    silent = await parcel(desk, pilot)
    opened = await chat(desk, pilot)
    offered = await chat(desk, pilot, "tomorrow evening")
    booked = await chat(desk, pilot, "tomorrow evening", "yes")
    stopped = await chat(desk, pilot, "STOP")
    human = await chat(desk, pilot, "I want to talk to a person")
    ended = await chat(desk, pilot)
    await change(desk, ended, state="CLOSED")
    everything = {row["awb"]: row for row in await rows(staff, tab="all")}
    assert {awb: row["tab"] for awb, row in everything.items()} == {
        silent: "active",
        opened: "active",
        offered: "active",
        booked: "resolved",
        stopped: "resolved",
        ended: "resolved",
        human: "needs_human",
    }
    assert await awbs(staff) == [human], "needs human is the first thing a person sees"
    assert set(await awbs(staff, tab="active")) == {silent, opened, offered}
    assert set(await awbs(staff, tab="resolved")) == {booked, stopped, ended}
    counts = (await staff.get(PATH)).body["counts"]
    assert counts == {"needs_human": 1, "active": 3, "resolved": 3, "all": 7, "needs_slot": 0}

    without = everything[silent]
    assert (without["conversation_id"], without["state"], without["version"]) == (None,) * 3
    assert without["why_here"] == "No message was sent to the customer yet."
    assert everything[stopped]["opted_out"] is True
    assert "verified" in everything[booked]["why_here"]
    asked = everything[human]
    assert asked["escalated"] is True
    assert asked["why_here"] == "The customer asked for a person."
    assert asked["waiting_since"].endswith("+05:30")


@pytest.mark.parametrize(
    ("status", "times", "while_open", "after_the_end"),
    [
        (500, 12, "active", "active"),  # uncertain
        (409, 1, "needs_human", "needs_human"),  # in review
        (422, 1, "active", "resolved"),  # proven not done, so the customer may choose again
    ],
)
async def test_an_ended_chat_is_not_resolved_while_a_write_is_open(
    desk: DeskWorld, status: int, times: int, while_open: str, after_the_end: str
) -> None:
    pilot, staff = await desk.pilot(), await desk.staff()
    for _ in range(times):
        body = {"error": {"code": "SOME_CODE", "message": "x"}}
        desk.meddle("reattempt", saves=False, answer=(status, body))
    awb = await chat(desk, pilot, "tomorrow evening", "yes")
    [row] = await rows(staff, tab="all")
    assert row["tab"] == while_open
    await change(desk, awb, state="CLOSED")
    [row] = await rows(staff, tab="all")
    assert row["tab"] == after_the_end
    if after_the_end == "needs_human":
        assert row["escalated"] is True
        assert "courier did not accept" in row["why_here"]


async def test_a_person_who_took_over_keeps_the_case_in_needs_human(desk: DeskWorld) -> None:
    pilot, staff = await desk.pilot(), await desk.staff()
    awb = await chat(desk, pilot)
    await change(desk, awb, owner="HUMAN", operator_id="agent-one", state="AWAITING_CONFIRMATION")
    [row] = await rows(staff)
    assert (row["owner"], row["operator"]) == ("human", "agent-one")
    assert row["why_here"] == "agent-one has taken this chat over."
    await change(desk, awb, unresolved_reason="a_code_of_tomorrow", operator_id=None)
    [row] = await rows(staff)
    assert row["why_here"] == "A person has to look at this chat."


async def test_a_newer_failure_without_proof_brings_a_resolved_case_back(desk: DeskWorld) -> None:
    pilot, staff = await desk.pilot(), await desk.staff()
    awb = await chat(desk, pilot)
    await change(desk, awb, state="CLOSED")
    async with desk.engine.begin() as connection:
        old = (await connection.execute(select(Case))).one()._mapping
        newer = {
            **old,
            "id": UUID(int=7),
            "ndr_id": "ndr-newer",
            "status": "review",
            "attempted_at": old["attempted_at"] + timedelta(hours=1),
        }
        await connection.execute(insert(Case).values(newer))
    [row] = await rows(staff)
    assert row["awb"] == awb
    assert "newer failed delivery" in row["why_here"]


async def test_escalated_first_then_attempt_then_the_longest_wait(desk: DeskWorld) -> None:
    pilot, staff = await desk.pilot(), await desk.staff()

    async def waiting(reason: str, attempt: int, minutes: int) -> str:
        awb = await chat(desk, pilot, "hello?")
        await change_case(desk, awb, attempt_no=attempt)
        await change(
            desk,
            awb,
            state="NEEDS_HUMAN",
            unresolved_reason=reason,
            updated_at=december(21, 10) - timedelta(minutes=minutes),
        )
        return awb

    first_short = await waiting("unclear", 1, 5)
    first_long = await waiting("unclear", 1, 50)
    second_short = await waiting("off_topic", 2, 1)
    asked_short = await waiting("wants_human", 1, 1)
    asked_second = await waiting("change_after_outcome", 2, 1)
    expected = [asked_second, asked_short, second_short, first_long, first_short]
    assert await awbs(staff) == expected
    assert await awbs(staff, tab="all") == expected

    # Pages: nothing twice, nothing missing.
    paged: list[str] = []
    for offset in range(0, 6, 2):
        reply = (await staff.get(PATH, limit=2, offset=offset)).body
        paged += [row["awb"] for row in reply["cases"]]
        assert reply["more"] is (offset + 2 < 5)
        assert reply["counts"]["needs_human"] == 5, "counts do not depend on the page"
    assert paged == expected


async def test_the_wait_starts_with_the_first_unanswered_message(desk: DeskWorld) -> None:
    pilot, staff = await desk.pilot(), await desk.staff()
    awb = await chat(desk, pilot)
    async with desk.engine.connect() as connection:
        found = await connection.scalar(
            select(Conversation.id).join(Shipment, Shipment.id == Conversation.shipment_id)
        )
    assert found is not None

    async def say(text: str) -> None:
        await desk.services.agent.receive(found, text, source="pilot")

    await say("I want to talk to a person")
    [before] = await rows(staff)
    desk.clock.advance(600)
    await say("hello?")
    [row] = await rows(staff)
    assert row["waiting_since"] == before["waiting_since"], "our 'noted' is no answer"
    assert row["waiting_seconds"] >= 600
    pilot_id, version = pilot.id, row["version"]
    await desk.services.desk.take_over(pilot_id, found, "agent-one", version=version)
    [row] = await rows(staff)
    assert row["waiting_seconds"] >= 600, "taking over answers nothing"
    await desk.services.desk.say(
        pilot_id, found, "agent-one", "We are looking at it.", version=row["version"]
    )
    [row] = await rows(staff)
    assert (row["awb"], row["waiting_since"], row["waiting_seconds"]) == (awb, None, None)


async def test_every_filter_and_the_counts_under_it(desk: DeskWorld) -> None:
    pilot = await desk.pilot()
    one, two = await desk.staff(), await desk.staff("agent-two")
    mumbai = await chat(
        desk, pilot, reason="ADDRESS_ISSUE", brand="Brand A", city="Mumbai", language="en"
    )
    chennai = await chat(desk, pilot, brand="Brand B", city="Chennai", language="ta")
    plain = await parcel(desk, pilot, brand="Brand B", city="Pune", language="hi")
    await change(desk, chennai, owner="HUMAN", operator_id="agent-one", state="NEEDS_HUMAN")
    for params, expected in (
        ({"state": "OPENED"}, {mumbai}),
        ({"state": "NO_CHAT"}, {plain}),
        ({"reason": "ADDRESS_ISSUE"}, {mumbai}),
        ({"brand": "Brand B"}, {chennai, plain}),
        ({"brand": "Brand B", "city": "pune"}, {plain}),
        ({"language": "ta"}, {chennai}),
        ({"owner": "human"}, {chennai}),
        ({"owner": "ai"}, {mumbai, plain}),
        ({"owner": "me"}, {chennai}),
        ({"awb": mumbai}, {mumbai}),
        ({"awb": mumbai[:6].lower()}, {mumbai, chennai, plain}),
        ({"city": "Nowhere"}, set()),
        ({"source": "pilot"}, {mumbai, chennai, plain}),
        ({"source": ["demo", "eval"]}, set()),
    ):
        reply = (await one.get(PATH, tab="all", **params)).body
        assert {row["awb"] for row in reply["cases"]} == expected, params
        assert reply["counts"]["all"] == len(expected), params
    assert await awbs(two, tab="all", owner="me") == []


async def test_a_wildcard_in_the_awb_search_is_only_a_character(desk: DeskWorld) -> None:
    pilot, staff = await desk.pilot(), await desk.staff()
    first = await parcel(desk, pilot)
    async with desk.engine.begin() as connection:
        await connection.execute(update(Shipment).where(Shipment.awb == first).values(awb="AB_1%2"))
    await parcel(desk, pilot)
    assert await awbs(staff, tab="all", awb="AB_1%") == ["AB_1%2"]
    for pattern in ("%", "_", "A__", "AB%2", "FAKE%", "\\"):
        assert await awbs(staff, tab="all", awb=pattern) == [], pattern


@pytest.mark.parametrize(
    "params",
    [
        {"tab": "other"},
        {"limit": 0},
        {"limit": 101},
        {"offset": -1},
        {"owner": "you"},
        {"source": "live"},
        {"awb": "a b"},
        {"awb": "x" * 65},
        {"awb": ""},
    ],
)
async def test_a_wrong_parameter_is_refused(desk: DeskWorld, params: dict[str, Any]) -> None:
    assert (await (await desk.staff()).get(PATH, **params)).status == 422


async def test_everybody_sees_only_their_own_parcels(desk: DeskWorld) -> None:
    pilot = await desk.pilot()
    one = await desk.visitor()
    first = await tenant_of(desk, one)
    desk.clock.advance(1)
    two = await desk.visitor()
    second = await tenant_of(desk, two)
    assert first.id != second.id
    mine = await parcel(desk, first)
    theirs = await parcel(desk, second)
    ours = await parcel(desk, pilot)
    judged = desk.new_parcel()
    await desk.judge.start(judged)
    staff = await desk.staff()

    assert (await (await desk.browser()).get(PATH)).status == 401
    assert mine in await awbs(one, tab="all")
    assert not {theirs, ours, judged} & set(await awbs(one, tab="all"))
    asked = await awbs(one, tab="all", source=["pilot", "eval", "demo"])
    assert mine in asked
    assert not {theirs, ours, judged} & set(asked), "a filter opens nothing"
    assert mine not in await awbs(two, tab="all")
    assert await awbs(staff, tab="all") == [ours]
    assert await awbs(staff, tab="all", source="eval") == [judged]
    assert {mine, theirs} <= set(await awbs(staff, tab="all", source="demo", limit=100))
    [row] = await rows(staff, tab="all", source=["eval"])
    assert row["source"] == "eval"
    assert DEMO_KEY != PILOT_KEY


async def test_a_stop_about_another_parcel_counts_here_too(desk: DeskWorld) -> None:
    """The queue repeats the rule of app/safety/suppression.py, so both must agree."""
    pilot, staff = await desk.pilot(), await desk.staff()
    stopped = await chat(desk, pilot, phone="9000000007")
    other = await parcel(desk, pilot, phone="9000000007")
    someone = await parcel(desk, pilot, phone="9000000008")
    async with desk.engine.connect() as connection:
        subjects = {
            row.awb: row.phone_subject for row in await connection.execute(select(Shipment))
        }
        found = await connection.scalar(select(Conversation.id))
    assert found is not None
    assert subjects[stopped] == subjects[other] != subjects[someone]
    await desk.services.agent.receive(found, "STOP", source="pilot")
    async with desk.engine.connect() as connection:
        scopes = set((await connection.execute(select(OptOut.scope))).scalars())
    assert "phone" in scopes
    seen = {row["awb"]: (row["tab"], row["opted_out"]) for row in await rows(staff, tab="all")}
    assert seen == {
        stopped: ("resolved", True),
        other: ("resolved", True),
        someone: ("active", False),
    }


async def test_nothing_private_is_in_the_queue_or_the_logs(desk: DeskWorld) -> None:
    pilot, staff = await desk.pilot(), await desk.staff()
    with captured_logs() as logs:
        await chat(desk, pilot, "Flat 12B near Clock Tower, pincode 999001", reason="ADDRESS_ISSUE")
        body = json.dumps(await rows(staff, tab="all"), ensure_ascii=False)
    for secret in (PILOT_KEY, "90000001", "Sentinel", "Synthetic Road", "12B", "Clock", "999001"):
        assert secret not in body, secret
        assert secret not in logs.getvalue(), secret
    assert Source.PILOT in body
