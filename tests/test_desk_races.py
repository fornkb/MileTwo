"""The desk over HTTP while things happen at the same time: T5, T6, T13, T15 and their kin.

The customer writes through the chat page, people work through the desk's routes, and the TMS
call in the middle is held until the test lets it go.
"""

import asyncio
from collections.abc import AsyncIterator
from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select, update
from sqlalchemy.engine import URL

from app.ai.types import Answer, SafeInput
from app.core.tenants import Source
from app.crypto import SessionKeys
from app.db.models import Conversation, Event, Message, Outbox, Proposal, Tenant
from tests.desk_world import DEMO_KEY, PILOT_KEY, Browser, DeskWorld
from tests.eval_world import Reply, captured_logs, december


class Customer:
    """A phone with the link to one chat. It remembers the last message on its screen."""

    def __init__(self, phone: Browser, token: str) -> None:
        self.phone, self.token = phone, token
        self.after = 0

    async def look(self) -> Reply:
        reply = await self.phone.get(f"/api/chat/{self.token}", after=self.after)
        assert reply.status == 200, reply.body
        self.after = reply.body["last_seq"]
        return reply

    async def send(self, client_id: str | None = None, **body: Any) -> Reply:
        body = {"client_id": client_id or uuid4().hex, "after": self.after, **body}
        reply = await self.phone.post(f"/api/chat/{self.token}/messages", body)
        if reply.status == 200:
            self.after = reply.body["last_seq"]
        return reply

    async def say(self, text: str) -> list[str]:
        """The new texts from our side."""
        reply = await self.send(text=text)
        assert reply.status == 200, reply.body
        return [m["text"] for m in reply.body["messages"] if m["sender"] != "customer"]


class Case:
    """One synthetic chat of our own tenant, with two people who may work on it."""

    def __init__(self, desk: DeskWorld, awb: str, chat_id: UUID) -> None:
        self.desk, self.awb, self.id = desk, awb, chat_id
        self.customer: Customer
        self.one: Browser
        self.two: Browser

    async def row(self) -> Any:
        async with self.desk.engine.connect() as connection:
            query = select(Conversation).where(Conversation.id == self.id)
            return (await connection.execute(query)).one()

    async def act(self, who: Browser, action: str, **body: Any) -> Reply:
        """With the version that the chat has now, unless the test gives an older one."""
        body = {"version": (await self.row()).version, **body}
        return await who.post(f"/api/desk/chats/{self.id}/{action}", body)

    async def offer(self, who: Browser, **change: Any) -> str:
        change = change or {"action": "reattempt", "date": "2026-12-22", "slot": "evening"}
        reply = await self.act(who, "offers", change=change, client_id=uuid4().hex)
        assert reply.status == 200, reply.body
        async with self.desk.engine.connect() as connection:
            query = select(Proposal.id).where(
                Proposal.conversation_id == self.id, Proposal.status == "PENDING"
            )
            return str(await connection.scalar(query))

    async def sent(self) -> list[tuple[str, str]]:
        """Everything that reached the customer, as (sender, kind)."""
        async with self.desk.engine.connect() as connection:
            rows = await connection.execute(
                select(Message.sender, Message.kind)
                .where(Message.conversation_id == self.id, Message.delivery_state == "delivered")
                .order_by(Message.seq)
            )
            return [(row.sender, row.kind) for row in rows]


@pytest.fixture
async def desk(database: URL) -> AsyncIterator[DeskWorld]:
    """Real speed, because several requests wait at the same time."""
    async with DeskWorld.running(database, live=True, at=december(21)) as world:
        yield world


@pytest.fixture
async def case(desk: DeskWorld) -> Case:
    tenant = await desk.pilot()
    awb = desk.new_parcel(PILOT_KEY)
    started = await desk.services.agent.start(tenant, awb)
    case = Case(desk, awb, started.conversation_id)
    case.one, case.two = await desk.staff("agent-one"), await desk.staff("agent-two")
    # Staff cannot make a customer link. A pilot channel would send it, here the test does.
    secret = desk.services.settings.demo_session_secret
    assert secret is not None
    keys = SessionKeys(secret)
    token = keys.new_token()
    async with desk.engine.begin() as connection:
        await connection.execute(
            update(Conversation)
            .where(Conversation.id == case.id)
            .values(chat_token_hash=keys.chat_digest(token))
        )
    case.customer = Customer(await desk.browser(), token)
    await case.customer.look()
    return case


# --- T15


async def test_t15_two_people_press_take_over_at_the_same_moment(case: Case) -> None:
    version = (await case.row()).version
    replies = await asyncio.gather(
        case.act(case.one, "take-over", version=version),
        case.act(case.two, "take-over", version=version),
    )
    assert sorted(reply.status for reply in replies) == [200, 409]
    winner, loser = (case.one, case.two) if replies[0].status == 200 else (case.two, case.one)
    refused = next(reply for reply in replies if reply.status == 409)
    assert refused.body["error"]["code"] == "already_taken"
    text = {"text": "Hello, how can I help?", "client_id": uuid4().hex}
    assert (await case.act(loser, "messages", **text)).body["error"]["code"] == "not_owner"
    assert (await case.act(winner, "messages", **text)).status == 200
    assert (await case.sent())[-1] == ("operator", "reply")
    async with case.desk.engine.connect() as connection:
        rows = await connection.execute(select(Event.actor).where(Event.type == "taken_over"))
        assert len(rows.all()) == 1


# --- T5


async def test_t5_a_take_over_while_the_answer_is_being_made(case: Case) -> None:
    """The model is still thinking about the message when a person takes the chat."""
    thinking, go_on = asyncio.Event(), asyncio.Event()

    class SlowModel:
        async def classify(self, safe: SafeInput, deadline: float) -> Answer:
            thinking.set()
            await go_on.wait()
            return Answer(None, "unavailable")

    agent = case.desk.services.agent
    agent._classifier = SlowModel()
    agent._store._ai_enabled = True
    answer = asyncio.create_task(case.customer.say("jaisa aapko theek lage waisa"))
    await asyncio.wait_for(thinking.wait(), 10)
    before = await case.sent()
    assert (await case.act(case.one, "take-over")).status == 200
    go_on.set()
    assert await answer == []
    assert await case.sent() == before
    assert await case.customer.say("kal shaam") == []
    assert await case.sent() == before, "a person answers now"


async def test_t5_a_take_over_while_a_booking_is_running(case: Case) -> None:
    assert await case.customer.say("kal shaam")
    held = case.desk.meddle("reattempt", hold=True)
    answer = asyncio.create_task(case.customer.say("haan"))
    await asyncio.wait_for(held.arrived.wait(), 10)
    taken = await case.act(case.one, "take-over")
    assert (taken.status, taken.body["state"]) == (200, "WRITING")
    held.release.set()
    assert await answer == [], "the automation says nothing any more"
    await case.desk.until(lambda: _is_state(case, "NEEDS_HUMAN"), "the booking was not settled")
    row = await case.row()
    assert (row.unresolved_reason, row.outcome) == ("done_after_takeover", "reattempt")
    assert case.desk.bookings(case.awb, PILOT_KEY) == 1
    assert ("ai", "outcome") not in await case.sent()


async def _is_state(case: Case, state: str) -> bool:
    return bool((await case.row()).state == state)


# --- T6 and STOP in general


async def _opt_out(case: Case) -> str | None:
    async with case.desk.engine.connect() as connection:
        found: str | None = await connection.scalar(
            select(Outbox.state).where(Outbox.action == "opt_out")
        )
        return found


async def _opted_out(case: Case) -> bool:
    return await _opt_out(case) == "SUCCEEDED"


@pytest.mark.parametrize("who_confirmed", ["the automation", "a person"])
async def test_t6_stop_while_a_write_is_running(case: Case, who_confirmed: str) -> None:
    held = case.desk.meddle("reattempt", hold=True)
    confirming: asyncio.Task[Any]
    if who_confirmed == "a person":
        await case.act(case.one, "take-over")
        offer_id = await case.offer(case.one)
        await case.customer.look()
        assert await case.customer.say("haan") == []
        confirming = asyncio.create_task(case.act(case.one, "confirm", offer_id=offer_id))
    else:
        assert await case.customer.say("kal shaam")
        confirming = asyncio.create_task(case.customer.say("haan"))
    await asyncio.wait_for(held.arrived.wait(), 10)
    stopped = asyncio.create_task(case.customer.say("STOP"))
    await asyncio.wait_for(_until_opted_out(case), 10)
    held.release.set()
    acknowledged = await stopped
    assert len(acknowledged) == 1
    finished = await confirming
    if who_confirmed == "a person":
        assert finished.body["state"] == "OPTED_OUT"
    else:
        assert finished in ([], acknowledged), "at most the same acknowledgement"
    await case.desk.until(lambda: _opted_out(case), "the TMS never heard of the STOP")
    sent = await case.sent()
    assert sent[-1][1] == "stop_ack"
    assert [kind for _, kind in sent].count("stop_ack") == 1
    assert "outcome" not in [kind for _, kind in sent]
    assert await case.customer.say("haan") == []
    assert await case.customer.say("STOP") == []
    for action, body in (
        ("messages", {"text": "Hello again", "client_id": uuid4().hex}),
        ("give-back", {}),
        ("take-over", {}),
    ):
        reply = await case.act(case.one, action, **body)
        assert (reply.status, reply.body["error"]["code"]) == (409, "suppressed")
    assert await case.sent() == sent, "nothing was sent after the acknowledgement"


async def _until_opted_out(case: Case) -> None:
    while (await case.row()).state != "OPTED_OUT":
        await asyncio.sleep(0.02)


async def test_stop_and_a_take_over_at_the_same_moment(case: Case) -> None:
    stop, taken = await asyncio.gather(
        case.customer.say("STOP"), case.act(case.one, "take-over", version=1)
    )
    assert len(stop) == 1
    assert taken.status in {200, 409}
    assert (await case.row()).state == "OPTED_OUT"
    text = {"text": "Hello", "client_id": uuid4().hex}
    assert (await case.act(case.one, "messages", **text)).status == 409
    assert [kind for _, kind in await case.sent()] == ["opener", "stop_ack"]


# --- T13


async def test_t13_a_discount_is_blocked_and_logged(case: Case) -> None:
    await case.act(case.one, "take-over")
    before = await case.sent()
    promise = "Take it today and you get 10% off"
    with captured_logs() as logs:
        reply = await case.act(case.one, "messages", text=promise, client_id=uuid4().hex)
    assert (reply.status, reply.body["error"]["code"]) == (422, "promise_blocked")
    message = "“10%” sounds like money, and nobody here can promise that. Change the text."
    assert reply.body["error"]["message"] == message  # only for the person who typed it
    assert "10%" not in logs.getvalue()
    assert "text_blocked" in logs.getvalue()
    assert await case.sent() == before
    async with case.desk.engine.connect() as connection:
        event = (
            await connection.execute(select(Event).where(Event.type == "promise_blocked"))
        ).one()
    assert event.actor == "operator:agent-one"
    assert promise not in str(event.data)
    assert "10%" not in str(event.data)


# --- A change made by a person


async def test_a_person_books_what_the_customer_agreed_to(case: Case) -> None:
    await case.act(case.one, "take-over")
    offer_id = await case.offer(case.one)
    page = await case.customer.look()
    assert (page.body["offer_id"], page.body["answered_by"]) == (offer_id, "person")
    early = await case.act(case.one, "confirm", offer_id=offer_id)
    assert (early.status, early.body["error"]["code"]) == (409, "not_agreed")
    tap = {"button": "yes", "offer_id": offer_id}
    assert (await case.customer.send(**tap)).status == 200
    other = await case.act(case.two, "confirm", offer_id=offer_id)
    assert (other.status, other.body["error"]["code"]) == (409, "not_owner")
    version = (await case.row()).version
    clicks = await asyncio.gather(
        *(case.act(case.one, "confirm", offer_id=offer_id, version=version) for _ in range(3))
    )
    assert {(click.status, click.body.get("result")) for click in clicks} == {(200, "done")}
    assert case.desk.bookings(case.awb, PILOT_KEY) == 1
    assert case.desk.booked(case.awb, PILOT_KEY) == ("2026-12-22", "evening")
    assert len((await case.customer.look()).body["messages"]) == 1, "the result, told once"
    back = await case.act(case.one, "give-back")
    assert (back.body["owner"], back.body["state"]) == ("ai", "RESOLVED")
    asked = await case.customer.send(text="kal kab aayega?")
    assert len(asked.body["repeated"]) == 1, "the automation tells the same result again"
    assert case.desk.bookings(case.awb, PILOT_KEY) == 1


async def test_a_change_while_the_yes_was_stored_needs_a_new_look(case: Case) -> None:
    """The customer changed their mind while the person's finger was on the button."""
    await case.act(case.one, "take-over")
    offer_id = await case.offer(case.one)
    await case.customer.look()
    await case.customer.say("haan")
    seen = (await case.row()).version
    await case.customer.say("nahi, abhi nahi")
    late = await case.act(case.one, "confirm", offer_id=offer_id, version=seen)
    assert (late.status, late.body["error"]["code"]) == (409, "not_agreed")
    assert case.desk.bookings(case.awb, PILOT_KEY) == 0


async def test_an_old_screen_changes_nothing(case: Case) -> None:
    await case.act(case.one, "take-over")
    seen = (await case.row()).version
    await case.customer.say("ek baat aur")
    for action, body in (
        ("messages", {"text": "Is tomorrow fine?", "client_id": uuid4().hex}),
        ("offers", {"change": {"action": "payment_mode"}, "client_id": uuid4().hex}),
        ("give-back", {}),
    ):
        reply = await case.act(case.one, action, version=seen, **body)
        assert (reply.status, reply.body["error"]["code"]) == (409, "changed_meanwhile"), action


async def test_a_released_chat_starts_clean(case: Case) -> None:
    await case.customer.say("kal shaam")
    await case.act(case.one, "take-over")
    await case.offer(case.one, action="rto", reason="requested")
    assert (await case.act(case.one, "give-back")).body["state"] == "COLLECTING"
    await case.customer.look()
    assert await case.customer.say("haan"), "the automation asks again"
    assert case.desk.bookings(case.awb, PILOT_KEY) == 0
    assert await case.customer.say("kal shaam")
    assert await case.customer.say("haan")
    assert case.desk.booked(case.awb, PILOT_KEY) == ("2026-12-22", "evening")
    assert case.desk.traffic(case.awb).count("rto") == 0


async def test_an_address_never_comes_back_from_the_desk(case: Case) -> None:
    await case.act(case.one, "take-over")
    change = {
        "action": "address",
        "line1": "Sentinel House 9",
        "landmark": "Sentinel Gate",
        "city": "Testville",
        "pincode": "999001",
    }
    with captured_logs() as logs:
        reply = await case.act(case.one, "offers", change=change, client_id=uuid4().hex)
        wrong = await case.act(
            case.one,
            "offers",
            change={**change, "pincode": "Sentinel 1"},
            client_id=uuid4().hex,
        )
    assert (reply.status, wrong.status) == (200, 422)
    assert "Sentinel" not in str(reply.body) + str(wrong.body) + logs.getvalue()
    page = await case.customer.look()
    assert "Sentinel House 9" in str(page.body), "the customer checks the whole address"


# --- Strangers


async def test_nobody_else_can_touch_the_chat(case: Case) -> None:
    visitor, stranger = await case.desk.visitor(), await case.desk.browser()
    bodies: dict[str, dict[str, Any]] = {
        "take-over": {},
        "give-back": {},
        "messages": {"text": "Hello", "client_id": uuid4().hex},
        "offers": {"change": {"action": "payment_mode"}, "client_id": uuid4().hex},
        "confirm": {"offer_id": str(uuid4())},
    }
    before = await case.row()
    for action, body in bodies.items():
        assert (await case.act(visitor, action, **body)).status == 404, action
        assert (await case.act(stranger, action, **body)).status == 401, action
        no_token = await case.one.post(
            f"/api/desk/chats/{case.id}/{action}", {"version": 1, **body}, X_CSRF_Token=""
        )
        assert no_token.status == 403, action
    assert await case.row() == before


async def test_staff_cannot_act_in_a_demo(case: Case) -> None:
    await case.desk.visitor()
    awb = case.desk.new_parcel(DEMO_KEY)
    async with case.desk.engine.connect() as connection:
        demo_id = await connection.scalar(select(Tenant.id).where(Tenant.source == Source.DEMO))
    assert demo_id is not None
    demo = await case.desk.services.tenants.load(demo_id)
    started = await case.desk.services.agent.start(demo, awb)
    path = f"/api/desk/chats/{started.conversation_id}/take-over"
    assert (await case.one.post(path, {"version": 1})).status == 404
