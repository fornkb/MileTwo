"""The customer's page: what it shows, what a message or a tap does, and what it never does."""

import asyncio
import json
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select, update
from sqlalchemy.engine import URL

from app.core.messages import add_message
from app.db.models import Case, Conversation, Message, OptOut, Outbox, Shipment
from fake_tms.app import Shipment as Parcel
from fake_tms.faults import Fault
from tests.desk_world import DEMO_KEY, Browser, DeskWorld
from tests.eval_world import Reply, captured_logs, names
from tests.test_api_demo import code, eventually, link, ready, tenant_of, wake

ADDRESS = "Flat 12B, landmark Clock Tower, pincode 999002"


@pytest.fixture
async def desk(database: URL) -> AsyncIterator[DeskWorld]:
    async with DeskWorld.running(database) as world:
        yield world


@dataclass
class Phone:
    """A customer's page. It keeps messages by number, as a real page has to."""

    browser: Browser
    path: str
    id: UUID
    awb: str
    last_seq: int = 0
    view: dict[str, Any] = field(default_factory=dict)
    messages: dict[int, dict[str, Any]] = field(default_factory=dict)

    async def refresh(self) -> dict[str, Any]:
        reply = await self.browser.get(self.path, after=self.last_seq)
        assert reply.status == 200, reply.body
        return self._keep(reply)

    async def post(self, **body: Any) -> Reply:
        body = {"client_id": uuid4().hex, "after": self.last_seq, **body}
        return await self.browser.post(f"{self.path}/messages", body)

    async def type(self, text: str) -> list[str]:
        return self._new(await self.post(text=text))

    async def tap(self, button: str) -> list[str]:
        """Only what is on the screen can be tapped."""
        shown = {reply["button"] for reply in self.view["quick_replies"]}
        assert button in shown, (button, shown)
        return self._new(await self.post(button=button, offer_id=self.view["offer_id"]))

    def _new(self, reply: Reply) -> list[str]:
        assert reply.status == 200, reply.body
        before = set(self.messages)
        self._keep(reply)
        return [
            message["text"]
            for seq, message in sorted(self.messages.items())
            if seq not in before and message["sender"] != "customer"
        ]

    def _keep(self, reply: Reply) -> dict[str, Any]:
        self.view = reply.body
        self.messages |= {message["seq"]: message for message in reply.body["messages"]}
        self.last_seq = reply.body["last_seq"]
        return reply.body

    @property
    def days(self) -> list[str]:
        return [each["button"] for each in self.view["quick_replies"] if each["kind"] == "day"]

    def label(self, button: str) -> str:
        return next(
            str(each["label"]) for each in self.view["quick_replies"] if each["button"] == button
        )


async def phone(desk: DeskWorld, visitor: Browser, chats: dict[str, UUID], reason: str) -> Phone:
    conversation_id = chats[reason]
    async with desk.engine.connect() as connection:
        awb = await connection.scalar(
            select(Shipment.awb)
            .join(Conversation, Conversation.shipment_id == Shipment.id)
            .where(Conversation.id == conversation_id)
        )
    assert awb is not None
    page = Phone(await desk.browser(), await link(visitor, conversation_id), conversation_id, awb)
    await page.refresh()
    return page


async def opened(desk: DeskWorld, reason: str = "CUSTOMER_NOT_REACHABLE") -> Phone:
    visitor = await desk.visitor()
    return await phone(desk, visitor, await ready(desk, visitor), reason)


def parcel(desk: DeskWorld, page: Phone) -> Parcel:
    return desk.parcel(page.awb, DEMO_KEY)


# --- What the page shows


async def test_the_page_shows_the_opener_and_nothing_internal(desk: DeskWorld) -> None:
    page = await opened(desk)
    assert set(page.view) == {
        *("brand", "language", "messages", "last_seq", "status", "closed", "opted_out"),
        *(
            "answered_by",
            "handed_over",
            "offer_id",
            "offer",
            "proof",
            "quick_replies",
            "more_label",
        ),
    }
    assert (page.view["brand"], page.view["language"]) == ("Example Brand", "en")
    assert (page.view["status"], page.view["answered_by"]) == ("open", "assistant")
    assert (page.view["closed"], page.view["opted_out"], page.view["offer_id"]) == (
        *(False, False, None),
    )
    (opener,) = page.view["messages"]
    assert set(opener) == {"seq", "sender", "text", "at", "client_id", "proven", "shown"}
    assert "Example Brand" in opener["text"]
    raw = str(page.view)
    async with desk.engine.connect() as connection:
        chat = (
            await connection.execute(select(Conversation).where(Conversation.id == page.id))
        ).one()
    for hidden in (chat.id, chat.tenant_id, chat.case_id, chat.shipment_id, page.awb, "OPENED"):
        assert str(hidden) not in raw


async def test_the_customer_sees_the_full_address_but_the_desk_list_does_not(
    desk: DeskWorld,
) -> None:
    page = await opened(desk, "ADDRESS_ISSUE")
    (offer,) = await page.type(ADDRESS)
    assert "12B" in offer
    assert "999002" in offer
    assert "Clock Tower" in str((await page.refresh(), page.messages))
    async with desk.engine.connect() as connection:
        shown = list(await connection.scalars(select(Message.display_text)))
    assert not [text for text in shown if "999002" in text or "Clock Tower" in text]


async def test_unknown_and_expired_links(desk: DeskWorld) -> None:
    page = await opened(desk)
    for token in ("x", "%00", "a" * 43, "a" * 2000):
        assert code(await page.browser.get(f"/api/chat/{token}")) == (404, "unknown_chat")
    desk.clock.advance(6 * 3600 + 1)
    assert code(await page.browser.get(page.path)) == (410, "chat_expired")
    assert code(await page.post(text="hello")) == (410, "chat_expired")


async def test_reading_costs_no_tms_call(desk: DeskWorld) -> None:
    page = await opened(desk)
    calls = [call for call in desk.tms.calls_log if call.awb == page.awb]
    for _ in range(3):
        await page.refresh()
    assert [call for call in desk.tms.calls_log if call.awb == page.awb] == calls


async def test_a_page_that_reconnects_misses_nothing(desk: DeskWorld) -> None:
    page = await opened(desk)
    away = Phone(page.browser, page.path, page.id, page.awb)
    await away.refresh()
    await page.type("tomorrow evening")
    await page.tap("yes")
    news = await away.refresh()
    assert [message["seq"] for message in news["messages"]] == [2, 3, 4, 5]
    assert (await away.refresh())["messages"] == []
    whole = await page.browser.get(page.path)
    assert list(away.messages.values()) == whole.body["messages"]
    assert page.messages == away.messages
    ahead = await page.browser.get(page.path, after=999)
    assert (ahead.body["messages"], ahead.body["last_seq"]) == ([], 5)


async def test_a_result_that_waits_is_not_skipped(desk: DeskWorld) -> None:
    """Its number is older than that of a message which was delivered before it."""
    page = await opened(desk)
    async with desk.engine.begin() as connection:
        chat = (
            await connection.execute(select(Conversation).where(Conversation.id == page.id))
        ).one()
        for text, state in (("late", "queued"), ("early", "delivered")):
            await add_message(
                connection,
                desk.services.keyring,
                chat,
                sender="ai",
                kind="reply",
                text=text,
                display_text=text,
                delivery_state=state,
                now=desk.clock.now(),
            )
    assert [message["text"] for message in (await page.refresh())["messages"]] == ["early"]
    assert page.last_seq == 1
    async with desk.engine.begin() as connection:
        await connection.execute(
            update(Message).where(Message.seq == 2).values(delivery_state="delivered")
        )
    await page.refresh()
    assert [page.messages[seq]["text"] for seq in (2, 3)] == ["late", "early"]
    assert page.last_seq == 3


# --- Messages


async def test_the_length_of_a_message(desk: DeskWorld) -> None:
    page = await opened(desk)
    assert (await page.post(text="a" * 1001)).status == 422
    assert (await page.post(text="  \n ")).status == 422
    reply = await page.post(text=" " + "a" * 1000 + " ")
    assert reply.status == 200
    assert reply.body["messages"][0]["text"] == "a" * 1000


UNCLEAR_BODIES: list[dict[str, Any]] = [
    {},
    {"text": "hi", "button": "human"},
    {"button": "yes"},
    {"button": "unknown"},
    {"button": "today"},
    {"button": "day-2026-02-30"},
    {"text": "hi", "client_id": "short"},
    {"text": "hi", "client_id": "with space"},
    {"text": "hi", "client_id": "a" * 65},
    {"text": "hi", "after": -1},
    {"text": "hi", "after": 2**31},
    {"text": "\ud800"},
]


async def test_a_body_without_one_clear_meaning_is_refused(desk: DeskWorld) -> None:
    page = await opened(desk)
    for body in UNCLEAR_BODIES:
        content = json.dumps({"client_id": uuid4().hex, **body})
        response = await page.browser.http.post(
            f"{page.path}/messages", content=content, headers={"Content-Type": "application/json"}
        )
        assert response.status_code == 422, body
    assert await desk.kinds(str(page.id)) == ["opener"]


async def test_odd_characters_do_no_harm(desk: DeskWorld) -> None:
    page = await opened(desk)
    text = "kal\u0000 shaam \u202e <b>&amp;</b> 🙂"
    reply = await page.post(text=text)
    assert reply.status == 200
    assert reply.body["messages"][0]["text"] == text


async def test_only_our_own_page_can_send(desk: DeskWorld) -> None:
    page = await opened(desk)
    body = {"client_id": uuid4().hex, "text": "hello"}
    foreign = await page.browser.post(
        f"{page.path}/messages", body, Origin="https://elsewhere.example"
    )
    assert code(foreign) == (403, "wrong_origin")
    assert await desk.kinds(str(page.id)) == ["opener"]


async def test_the_same_message_twice_is_stored_once(desk: DeskWorld) -> None:
    page = await opened(desk)
    body = {"client_id": str(uuid4()), "text": "tomorrow evening"}
    path = f"{page.path}/messages"
    first, *together = await asyncio.gather(*(page.browser.post(path, body) for _ in range(3)))
    again = await page.browser.post(path, body)
    for reply in (*together, again):
        assert reply.status == 200
        assert reply.body == first.body
    assert first.body["repeated"] == []
    assert await desk.kinds(str(page.id)) == ["opener", "inbound", "reply"]


async def test_too_many_messages_wait_but_a_stop_does_not(desk: DeskWorld) -> None:
    page = await opened(desk)
    replies = [await page.post(text="hello") for _ in range(20)]
    assert {reply.status for reply in replies} == {200}
    refused = await page.post(text="hello")
    assert code(refused) == (429, "too_many_requests")
    assert refused.retry_after
    assert (await page.post(button="human")).status == 429
    stopped = await page.post(text="please stop sending messages")
    assert stopped.status == 200
    assert (stopped.body["status"], stopped.body["opted_out"]) == ("opted_out", True)
    assert await desk.count(Message, Message.kind == "stop_ack") == 1
    # After that a flood of STOPs has no reason to pass.
    assert (await page.post(text="stop")).status == 429
    desk.clock.advance(61)
    assert (await page.post(text="stop")).status == 200


async def test_a_full_demo_stores_no_more_messages_but_takes_a_stop(
    desk: DeskWorld, monkeypatch: pytest.MonkeyPatch
) -> None:
    page = await opened(desk)
    monkeypatch.setattr("app.agent.demo_limits.MESSAGES", await desk.count(Message) + 2)
    await page.type("hello")
    stored = await desk.count(Message)
    assert code(await page.post(text="kal shaam")) == (429, "demo_limit")
    assert code(await page.post(button="human")) == (429, "demo_limit")
    assert await desk.count(Message) == stored
    assert (await page.post(text="STOP")).body["status"] == "opted_out"
    stored = await desk.count(Message)
    assert code(await page.post(text="STOP")) == (429, "demo_limit")
    assert await desk.count(Message) == stored


async def test_stop_is_acknowledged_once_and_then_there_is_silence(desk: DeskWorld) -> None:
    page = await opened(desk)
    await page.type("tomorrow evening")
    offer_id = page.view["offer_id"]
    assert len(await page.type("STOP")) == 1
    assert (page.view["closed"], page.view["offer_id"], page.view["quick_replies"]) == (
        *(True, None, []),
    )
    for body in ({"text": "STOP"}, {"button": "stop"}, {"text": "tomorrow evening"}):
        assert page._new(await page.post(**body)) == []
    assert page._new(await page.post(button="yes", offer_id=offer_id)) == []
    assert await desk.count(OptOut, OptOut.scope == "shipment") == 1
    assert await desk.count(Outbox, Outbox.action == "opt_out") == 1
    assert await desk.count(Outbox, Outbox.action != "opt_out") == 0

    async def told_the_tms() -> bool:
        return parcel(desk, page).opted_out

    await eventually(desk, told_the_tms, "the opt-out did not arrive")


async def test_stop_counts_while_the_tms_is_down(desk: DeskWorld) -> None:
    page = await opened(desk)
    desk.tms.faults.outage = Fault.UNREACHABLE
    assert len(page._new(await page.post(button="stop"))) == 1
    assert page.view["opted_out"] is True
    assert await desk.count(Outbox, Outbox.action == "opt_out") == 1
    desk.tms.faults.outage = None


async def test_a_visitor_stops_one_parcel_and_not_all(desk: DeskWorld) -> None:
    """All sandbox parcels share one dummy phone, which proves no common customer."""
    visitor = await desk.visitor()
    chats = await ready(desk, visitor)
    one = await phone(desk, visitor, chats, "CUSTOMER_NOT_REACHABLE")
    other = await phone(desk, visitor, chats, "CUSTOMER_REFUSED")
    await one.type("STOP")
    assert await other.type("tomorrow evening")


# --- Yes, twice and too late


async def test_a_double_click_books_once(desk: DeskWorld) -> None:
    page = await opened(desk)
    await page.type("tomorrow evening")
    offer_id = page.view["offer_id"]
    replies = await asyncio.gather(*(page.post(button="yes", offer_id=offer_id) for _ in range(3)))
    assert {reply.status for reply in replies} == {200}
    assert desk.bookings(page.awb, DEMO_KEY) == 1
    assert len(set(desk.keys(page.awb))) == 1
    view = await page.refresh()
    results = [m for m in page.messages.values() if "scheduled" in m["text"]]
    assert (len(results), view["status"], view["offer_id"]) == (1, "done", None)
    for reply in replies:  # each click is answered, and nobody hears it twice
        texts = [message["text"] for message in reply.body["messages"]] + reply.body["repeated"]
        assert sum("scheduled" in text for text in texts) == 1


async def test_a_question_after_the_result_gets_the_result_again(desk: DeskWorld) -> None:
    page = await opened(desk)
    await page.type("tomorrow evening")
    (result,) = await page.tap("yes")
    later = await page.post(text="ok")
    assert page._new(later) == []  # no new message, so the page has to show this one again
    assert later.body["repeated"] == [result]


async def test_a_stale_yes_books_nothing(desk: DeskWorld) -> None:
    page = await opened(desk)
    await page.type("tomorrow evening")
    old = page.view["offer_id"]
    await page.type("no, day after tomorrow morning")
    new = page.view["offer_id"]
    assert new not in (None, old)
    (again,) = page._new(await page.post(button="yes", offer_id=old))
    assert names(again, 23, "morning")
    assert desk.bookings(page.awb, DEMO_KEY) == 0
    assert page._new(await page.post(button="yes", offer_id=str(uuid4())))
    assert desk.bookings(page.awb, DEMO_KEY) == 0
    assert page.view["offer_id"] == new
    await page.tap("yes")
    assert desk.booked(page.awb, DEMO_KEY) == ("2026-12-23", "morning")


async def test_a_yes_to_an_offer_that_was_not_on_the_screen_is_asked_again(
    desk: DeskWorld,
) -> None:
    page = await opened(desk)
    before = page.last_seq
    await page.type("tomorrow evening")
    (again,) = page._new(await page.post(text="yes", after=before))
    assert names(again, 22, "evening")
    assert desk.bookings(page.awb, DEMO_KEY) == 0


async def test_an_unknown_result_is_never_called_a_success(desk: DeskWorld) -> None:
    """The write was saved, but neither its reply nor any later look came back."""
    page = await opened(desk)
    await page.type("tomorrow evening")
    offer_id = page.view["offer_id"]
    desk.tms.faults.next("write", Fault.DROP_AFTER)
    desk.tms.faults.next("read", None, *[Fault.ERROR_BEFORE] * 40, action="shipment")
    body = {"button": "yes", "offer_id": offer_id, "client_id": uuid4().hex}
    first = await page.post(**body)
    said = page._new(first)
    assert (page.view["status"], page.view["quick_replies"]) == ("confirming", [])
    assert not any("scheduled" in text for text in said)
    repeated = await page.post(**body)
    assert repeated.status in (200, 503)
    assert "scheduled" not in str(repeated.body)
    desk.tms.faults._queue.clear()

    async def settled() -> bool:
        await desk.work()
        wake(desk)
        return bool((await page.refresh())["status"] == "done")

    await eventually(desk, settled, "the result never arrived")
    results = [m["text"] for m in page.messages.values() if "scheduled" in m["text"]]
    assert len(results) == 1
    assert desk.bookings(page.awb, DEMO_KEY) == 1


async def test_no_answer_in_time_asks_to_send_it_again(desk: DeskWorld) -> None:
    page = await opened(desk)
    body = {"text": "tomorrow evening", "client_id": uuid4().hex}
    queue = desk.services.agent._queue
    async with queue.place(page.id, 1):  # an earlier message is still being answered
        budget, desk.services.agent._budget = desk.services.agent._budget, 0.05
        waiting = await page.post(**body)
        desk.services.agent._budget = budget
    assert code(waiting) == (503, "try_again")
    assert waiting.retry_after
    assert len(page._new(await page.post(**body))) == 1
    assert (await desk.kinds(str(page.id))).count("inbound") == 1


async def test_a_lost_database_is_a_503(desk: DeskWorld, monkeypatch: pytest.MonkeyPatch) -> None:
    page = await opened(desk)

    async def lost(*_: Any, **__: Any) -> None:
        raise TimeoutError("SENTINEL")

    monkeypatch.setattr(desk.services.agent, "receive", lost)
    with captured_logs() as logs:
        reply = await page.post(text="SECRET WORDS")
    assert code(reply) == (503, "try_again")
    assert "SENTINEL" not in str(reply.body) + logs.getvalue()
    assert "SECRET" not in str(reply.body) + logs.getvalue()


# --- Whole conversations, once by tapping and once by typing the same labels


async def answer(page: Phone, button: str, *, typing: bool) -> list[str]:
    return await (page.type(page.label(button)) if typing else page.tap(button))


@pytest.mark.parametrize("typing", [False, True], ids=["tapped", "typed"])
async def test_every_reason_can_be_solved(desk: DeskWorld, typing: bool) -> None:
    visitor = await desk.visitor()
    chats = await ready(desk, visitor)

    # Nobody at home: a day, another slot, yes.
    page = await phone(desk, visitor, chats, "CUSTOMER_NOT_REACHABLE")
    assert await answer(page, page.days[1], typing=typing)
    assert await answer(page, "morning", typing=typing)
    assert await answer(page, "yes", typing=typing)
    assert desk.booked(page.awb, DEMO_KEY) == ("2026-12-22", "morning")
    assert (page.view["status"], page.view["closed"]) == ("done", True)

    # A wrong address has to be typed. Then a day.
    page = await phone(desk, visitor, chats, "ADDRESS_ISSUE")
    assert page.view["language"] == "hi-Latn"
    assert await page.type(ADDRESS)
    assert await answer(page, "yes", typing=typing)
    assert parcel(desk, page).ndr["address"]["pincode"] == "999002"
    assert await answer(page, page.days[2], typing=typing)
    assert await answer(page, "yes", typing=typing)
    assert desk.booked(page.awb, DEMO_KEY) == ("2026-12-23", "evening")

    # No cash: pay online, then a day.
    page = await phone(desk, visitor, chats, "COD_NOT_READY")
    assert page.view["language"] == "ta"
    assert await answer(page, "pay_online", typing=typing)
    assert await answer(page, "yes", typing=typing)
    assert parcel(desk, page).payment_mode == "PREPAID_PENDING"
    assert await answer(page, page.days[0], typing=typing)
    assert await answer(page, "yes", typing=typing)
    assert desk.booked(page.awb, DEMO_KEY) == ("2026-12-21", "evening")
    assert page.view["language"] == "ta"
    own = [m["text"] for m in page.messages.values() if m["sender"] == "customer"]
    assert own[1] == "ஆம்"  # a tap shows the label, not our English name for it

    # Asked for a later day, and changes their mind once.
    page = await phone(desk, visitor, chats, "FUTURE_DELIVERY_REQUESTED")
    assert await answer(page, page.days[1], typing=typing)
    assert await answer(page, "no", typing=typing)
    assert await answer(page, page.days[3], typing=typing)
    assert await answer(page, "yes", typing=typing)
    assert desk.booked(page.awb, DEMO_KEY) == ("2026-12-24", "evening")

    # Does not want it.
    page = await phone(desk, visitor, chats, "CUSTOMER_REFUSED")
    assert await answer(page, "return_order", typing=typing)
    assert await answer(page, "yes", typing=typing)
    assert parcel(desk, page).status == "RTO_CONFIRMED"
    assert page.view["status"] == "done"
    tenant_id = await tenant_of(desk, visitor)
    assert await desk.count(Case, Case.tenant_id == tenant_id, Case.status == "resolved") == 5


async def test_a_person_can_be_asked_for(desk: DeskWorld) -> None:
    page = await opened(desk)
    assert await page.tap("human")
    assert (page.view["answered_by"], page.view["handed_over"]) == ("assistant", True)
    assert page.view["quick_replies"] == []
    assert page.view["closed"] is False


async def test_changing_the_address_by_button(desk: DeskWorld) -> None:
    page = await opened(desk)
    assert await page.tap("fix_address")
    assert [each["button"] for each in page.view["quick_replies"]] == ["human"]
    assert await page.type(ADDRESS)
    assert await page.tap("yes")
    assert parcel(desk, page).ndr["address"]["pincode"] == "999002"
