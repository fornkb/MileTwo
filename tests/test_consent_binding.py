"""Consent is bound to what the customer saw: one offer, one message, one answer."""

import asyncio
from collections.abc import AsyncIterator
from typing import Any
from unittest.mock import AsyncMock
from uuid import UUID, uuid4

import pytest
from sqlalchemy import insert, select
from sqlalchemy.engine import URL
from sqlalchemy.exc import OperationalError
from sqlalchemy.ext.asyncio import AsyncEngine

from app.agent.desk import DeskRefused
from app.agent.policy import ends_offer, only_refuses
from app.agent.store import MessageIdReused, Turn
from app.core.locks import lock_conversation, lock_shipment
from app.core.messages import add_message
from app.core.rules import Payload, PaymentChange, Reattempt, Return, Slot
from app.core.tenants import Source
from app.db.engine import short_transaction
from app.db.models import BrandSettings, Event, Message, OptOut, Outbox, Proposal
from app.language.understand import understand
from fake_tms.faults import Fault, FaultPlan
from tests.conftest import FakeClock
from tests.desk_world import DEMO_KEY, DeskWorld
from tests.eval_world import captured_logs, names
from tests.test_api_chat import opened
from tests.test_api_demo import code
from tests.test_desk_offers import (
    ADDRESS,
    ONE,
    RETURN,
    agreed,
    confirm,
    last_text,
    let_the_worker_finish,
    offer,
    refusal,
    say,
    take,
    version,
)
from tests.world import Chat, World


@pytest.fixture
def world(engine: AsyncEngine, fake_clock: FakeClock) -> World:
    return World.build(engine, fake_clock)


@pytest.fixture
async def chat(world: World) -> Chat:
    """Taken over by the first person."""
    chat = await world.open_chat(await world.tenant())
    await take(world, chat)
    return chat


@pytest.fixture
async def desk(database: URL) -> AsyncIterator[DeskWorld]:
    async with DeskWorld.running(database) as world:
        yield world


async def press(
    world: World, chat: Chat, button: str, offer_id: UUID | None = None, **more: Any
) -> list[str]:
    return await world.services.agent.press(
        chat.conversation_id, button, source=chat.tenant.source, offer_id=offer_id, **more
    )


async def ended(world: World, offer_id: UUID) -> tuple[str, str | None]:
    async with world.engine.connect() as connection:
        query = select(Proposal.status, Proposal.ended_by).where(Proposal.id == offer_id)
        row = (await connection.execute(query)).one()
        return row.status, row.ended_by


async def open_offer(world: World, chat: Chat) -> UUID | None:
    async with world.engine.connect() as connection:
        found: UUID | None = await connection.scalar(
            select(Proposal.id).where(
                Proposal.conversation_id == chat.conversation_id, Proposal.status == "PENDING"
            )
        )
        return found


async def restrict(world: World, chat: Chat, *languages: str) -> None:
    async with world.engine.begin() as connection:
        await connection.execute(
            insert(BrandSettings).values(
                tenant_id=chat.tenant.id,
                brand="Example Brand",
                languages=list(languages),
                actions=["reattempt", "address", "payment_mode", "rto"],
                tone="friendly",
                updated_at=world.clock.now(),
            )
        )


def broken(world: World, monkeypatch: pytest.MonkeyPatch, step: str = "look") -> None:
    """The message is stored, and then the process cannot go on."""
    lost = OperationalError("made up", {}, Exception("closed"))
    monkeypatch.setattr(world.services.agent._store, step, AsyncMock(side_effect=lost))


# --- A declined offer of a person is over


DECLINES = [
    ("no", "declined"),
    ("nahi rehne do", "declined"),
    ("no, deliver tomorrow morning", "changed"),
    ("parso subah", "changed"),
    ("I want to pay online", "changed"),
    ("ek insaan se baat karni hai", "changed"),
    ("yes, but give it to my neighbour", "changed"),
]


@pytest.mark.parametrize("said_yes_before", [False, True], ids=["open", "agreed"])
@pytest.mark.parametrize(("words", "why"), DECLINES)
async def test_a_declined_offer_can_never_be_executed(
    world: World, chat: Chat, words: str, why: str, said_yes_before: bool
) -> None:
    offered = await offer(world, chat, RETURN)
    if said_yes_before:
        await say(world, chat, "yes")
        assert await agreed(world, offered) is not None
    await say(world, chat, words)
    assert await ended(world, offered) == ("REVOKED", why)
    row = await world.chat_row(chat)
    assert (row.state, row.owner, row.operator_id) == ("NEEDS_HUMAN", "HUMAN", ONE)
    assert (row.unresolved_reason, row.last_question) == ("new_message", None)
    async with world.engine.connect() as connection:
        event = (
            await connection.execute(select(Event).where(Event.type == "offer_declined"))
        ).one()
    assert (event.actor, event.data["code"], event.data["action"]) == ("customer", why, "rto")

    await say(world, chat, "yes")
    await press(world, chat, "yes", offered)
    assert await agreed(world, offered) is None
    assert await refusal(confirm(world, chat, offered)) in {"not_agreed", "not_pending"}
    assert await world.count(Outbox) == 0
    # A new offer starts from the beginning.
    again = await offer(world, chat, world.slot())
    await say(world, chat, "yes")
    assert (await confirm(world, chat, again)).ending == "SUCCEEDED"


async def test_the_no_button_ends_the_offer(world: World, chat: Chat) -> None:
    offered = await offer(world, chat, world.slot())
    await press(world, chat, "no", offered)
    assert await ended(world, offered) == ("REVOKED", "declined")


async def test_a_doubtful_stop_ends_the_offer(world: World, chat: Chat) -> None:
    offered = await offer(world, chat, world.slot())
    await say(world, chat, "don't message me at night")
    assert await ended(world, offered) == ("REVOKED", "declined")
    assert await world.count(OptOut) == 0


@pytest.mark.parametrize("words", ["thank you", "...", "🙏"])
async def test_a_polite_word_changes_nothing(world: World, chat: Chat, words: str) -> None:
    offered = await offer(world, chat, world.slot())
    await say(world, chat, "yes")
    await say(world, chat, words)
    assert await agreed(world, offered) is not None
    assert (await confirm(world, chat, offered)).ending == "SUCCEEDED"


async def test_after_words_we_do_not_understand_only_the_button_is_clear(
    world: World, chat: Chat
) -> None:
    offered = await offer(world, chat, world.slot())
    await say(world, chat, "yes")
    await say(world, chat, "kitna time lagega")
    assert await agreed(world, offered) is None
    assert await ended(world, offered) == ("PENDING", None)
    await say(world, chat, "yes")
    assert await agreed(world, offered) is None, "it can answer something else"
    await press(world, chat, "yes", offered)
    assert await agreed(world, offered) is not None


async def test_a_second_yes_keeps_the_first(world: World, chat: Chat) -> None:
    await restrict(world, chat, "en")
    offered = await offer(world, chat, world.slot())
    for words in ("yes", "ok", "haan"):
        await say(world, chat, words)
        assert await agreed(world, offered) == 2


@pytest.mark.parametrize("no_first", [True, False])
async def test_a_no_and_the_execution_at_the_same_moment(
    world: World, chat: Chat, no_first: bool
) -> None:
    offered = await offer(world, chat, RETURN)
    await say(world, chat, "yes")
    seen = await version(world, chat)
    desk, ids = world.services.desk, (chat.tenant.id, chat.conversation_id, ONE, offered)

    async def execute() -> str:
        try:
            return (await desk.confirm(*ids, version=seen)).ending
        except DeskRefused as refused:
            return refused.code

    async def decline() -> str:
        return str(await say(world, chat, "no, deliver it tomorrow"))

    both = [decline(), execute()] if no_first else [execute(), decline()]
    answers = await asyncio.gather(*both)
    ending = answers[1 if no_first else 0]
    returned = world.traffic(chat.awb).count("rto")
    if await ended(world, offered) == ("REVOKED", "changed"):
        assert returned == 0
        assert ending in {"not_agreed", "not_pending", "changed_meanwhile", "state_changed"}
    else:  # the person was first, so the no came too late or stopped the write
        assert await ended(world, offered) == ("CONFIRMED", None)
        assert ending == ("SUCCEEDED" if returned else "CANCELLED")
        assert await world.count(Event, Event.type == "offer_declined") == 0
    assert (await world.chat_row(chat)).state == "NEEDS_HUMAN", "a person looks at it"


# --- The automation's own offers


@pytest.mark.parametrize(
    ("words", "status", "why"),
    [
        ("no", "REVOKED", "declined"),
        ("wrong address", "REVOKED", "changed"),
        ("I want to talk to a person", "REVOKED", "handed_over"),
        ("parso subah", "SUPERSEDED", "replaced"),
        ("wapas le jao", "SUPERSEDED", "replaced"),
    ],
)
async def test_a_no_or_a_correction_ends_our_own_offer(
    world: World, words: str, status: str, why: str
) -> None:
    chat = await world.open_chat(await world.tenant())
    await say(world, chat, "kal shaam")
    first = await open_offer(world, chat)
    assert first is not None
    await say(world, chat, words)
    assert await ended(world, first) == (status, why)
    await press(world, chat, "yes", first)
    assert await world.count(Outbox) == 0


@pytest.mark.parametrize("words", ["no", "jaisa aapko theek lage waisa"])
async def test_a_yes_after_an_unanswered_no_books_nothing(
    world: World, monkeypatch: pytest.MonkeyPatch, words: str
) -> None:
    """The no was stored, but its answer never came. The next message is a new one."""
    chat = await world.open_chat(await world.tenant())
    await say(world, chat, "kal shaam")
    first = await open_offer(world, chat)
    assert first is not None
    with monkeypatch.context() as patch:
        broken(world, patch)
        with pytest.raises(OperationalError):
            await say(world, chat, words)
    assert await say(world, chat, "yes"), "asked again"
    assert await world.count(Outbox) == 0
    assert await ended(world, first) == ("REVOKED", "changed")
    await say(world, chat, "yes")
    assert world.traffic(chat.awb).count("reattempt") == 1


async def test_a_yes_that_was_interrupted_is_not_asked_again(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    chat = await world.open_chat(await world.tenant())
    await say(world, chat, "kal shaam")
    with monkeypatch.context() as patch:
        broken(world, patch)
        with pytest.raises(OperationalError):
            await say(world, chat, "yes")
    await say(world, chat, "yes")
    assert world.traffic(chat.awb).count("reattempt") == 1


# --- One id, one message


async def test_an_interrupted_no_cannot_come_back_as_a_yes(
    desk: DeskWorld, monkeypatch: pytest.MonkeyPatch
) -> None:
    page = await opened(desk)
    await page.type("tomorrow evening")
    offer_id, client_id = page.view["offer_id"], uuid4().hex
    with monkeypatch.context() as patch:
        lost = AsyncMock(side_effect=OperationalError("made up", {}, Exception("closed")))
        patch.setattr(desk.services.agent._store, "look", lost)
        assert (await page.post(text="no", client_id=client_id)).status == 503
    with captured_logs() as logs:
        for body in (
            {"text": "yes"},
            {"button": "yes", "offer_id": offer_id},
            {"button": "no", "offer_id": offer_id},
        ):
            reply = await page.post(client_id=client_id, **body)
            assert code(reply) == (409, "message_id_reused")
    assert "yes" not in str(reply.body) + logs.getvalue()
    assert desk.bookings(page.awb, DEMO_KEY) == 0
    # The same message goes on, whatever the page has on its screen by now.
    assert (await page.post(text=" no ", client_id=client_id, after=0)).status == 200
    assert (await page.refresh())["offer_id"] is None
    assert await desk.count(Message, Message.client_event_id == client_id) == 1


async def test_a_button_repeated_for_another_offer_is_another_message(world: World) -> None:
    chat = await world.open_chat(await world.tenant())
    await say(world, chat, "kal shaam")
    first = await open_offer(world, chat)
    await press(world, chat, "no", first, client_event_id="tap-0001")
    with pytest.raises(MessageIdReused):
        await press(world, chat, "no", uuid4(), client_event_id="tap-0001")
    with pytest.raises(MessageIdReused):
        await say(world, chat, "No", client_event_id="tap-0001")


async def test_a_repeat_after_midnight_means_the_same_day(
    world: World, fake_clock: FakeClock, monkeypatch: pytest.MonkeyPatch
) -> None:
    chat = await world.open_chat(await world.tenant())
    meant = world.slot(1)
    with monkeypatch.context() as patch:
        broken(world, patch)
        with pytest.raises(OperationalError):
            await say(world, chat, "kal shaam", client_event_id="wish-0001")
    fake_clock.advance(10 * 3600)
    await say(world, chat, "kal shaam", client_event_id="wish-0001")
    await say(world, chat, "yes")
    attempt = world.tms.tenants["fake-key"].shipments[chat.awb].next_attempt
    assert attempt is not None
    assert (attempt["date"], attempt["slot"]) == (meant.date.isoformat(), meant.slot)


async def test_a_repeat_keeps_what_was_seen_and_when(world: World, fake_clock: FakeClock) -> None:
    """Otherwise a repeated yes could reach an offer that was made since."""
    chat = await world.open_chat(await world.tenant())

    async def accept(seen: int | None) -> Turn:
        return await world.services.agent._store.accept(
            chat.conversation_id,
            chat.tenant.source,
            "yes",
            understand("yes"),
            client_event_id="yes-00001",
            ahead=0,
            received=world.clock.now(),
            deadline=world.clock.monotonic() + 15,
            seen=seen,
        )

    await say(world, chat, "kal shaam")
    first = await accept(0)
    fake_clock.advance(3600)
    again = await accept(None)
    assert first.saw < 2, "the offer came with turn 2"
    assert (again.saw, again.received) == (first.saw, first.received)
    assert again.repeats == first.number


async def test_a_message_from_before_the_digests_is_compared_by_its_text(world: World) -> None:
    chat = await world.open_chat(await world.tenant())
    await say(world, chat, "kal shaam")
    async with short_transaction(world.engine) as connection:
        await lock_shipment(connection, chat.tenant.id, chat.shipment_id)
        row = await lock_conversation(connection, chat.tenant.id, chat.conversation_id)
        await add_message(
            connection,
            world.keyring,
            row,
            sender="customer",
            kind="inbound",
            text="no",
            display_text="no",
            delivery_state="received",
            client_event_id="old-00001",
            now=world.clock.now(),
        )
    with pytest.raises(MessageIdReused):
        await say(world, chat, "yes", client_event_id="old-00001")
    await say(world, chat, "no", client_event_id="old-00001")
    assert await world.count(Outbox) == 0


@pytest.mark.parametrize("body", [{"text": "STOP"}, {"button": "stop"}])
async def test_a_stop_under_a_used_id_is_a_stop(desk: DeskWorld, body: dict[str, str]) -> None:
    page = await opened(desk)
    client_id = uuid4().hex
    await page.post(text="tomorrow evening", client_id=client_id)
    stopped = await page.post(client_id=client_id, **body)
    assert (stopped.status, stopped.body["opted_out"]) == (200, True)
    texts = [m["text"] for m in stopped.body["messages"] if m["sender"] != "customer"]
    assert len(texts) == 2, "the offer that this page had not seen, and one acknowledgement"
    stored = await desk.count(Message)
    again = await page.post(client_id=client_id, **body)
    assert (again.status, await desk.count(Message)) == (200, stored)
    assert await desk.count(Message, Message.kind == "stop_ack") == 1
    assert await desk.count(OptOut, OptOut.scope == "shipment") == 1


async def test_a_persons_message_id_stands_for_one_text(world: World, chat: Chat) -> None:
    desk, ids = world.services.desk, (chat.tenant.id, chat.conversation_id, ONE)
    now = await version(world, chat)
    said = await desk.say(*ids, "Hello", version=now, client_id="press-0001")
    assert await desk.say(*ids, " Hello ", version=now, client_id="press-0001") == said
    other = desk.say(*ids, "Good evening", version=said.version, client_id="press-0001")
    assert await refusal(other) == "message_id_reused"
    made = await desk.offer(*ids, world.slot(), version=said.version, client_id="offer-0001")
    same = desk.offer(*ids, world.slot(), version=said.version, client_id="offer-0001")
    assert await same == made
    payloads: list[Payload] = [world.slot(2), RETURN, ADDRESS]
    for payload in payloads:
        work = desk.offer(*ids, payload, version=made.version, client_id="offer-0001")
        assert await refusal(work) == "message_id_reused"
    assert await world.count(Proposal) == 1
    assert [kind for kind, _ in await world.messages(chat)] == ["reply", "reply"]


# --- A button belongs to its offer


@pytest.mark.parametrize("button", ["yes", "no"])
async def test_a_button_without_its_offer_is_refused(desk: DeskWorld, button: str) -> None:
    page = await opened(desk)
    await page.type("tomorrow evening")
    assert (await page.post(button=button)).status == 422


async def test_an_old_no_button_leaves_the_newer_offer_open(desk: DeskWorld) -> None:
    page = await opened(desk)
    await page.type("tomorrow evening")
    old = page.view["offer_id"]
    await page.type("day after tomorrow morning")
    new = page.view["offer_id"]
    assert new not in (None, old)
    (again,) = page._new(await page.post(button="no", offer_id=old))
    assert names(again, 23, "morning")
    assert page.view["offer_id"] == new
    await page.tap("yes")
    assert desk.booked(page.awb, DEMO_KEY) == ("2026-12-23", "morning")


@pytest.mark.parametrize("button", ["yes", "no"])
async def test_an_old_button_leaves_a_persons_offer_alone(
    world: World, chat: Chat, button: str
) -> None:
    first = await offer(world, chat, world.slot(1))
    second = await offer(world, chat, world.slot(2))
    await say(world, chat, "yes")
    for old in (first, uuid4(), None):
        await press(world, chat, button, old)
        assert await agreed(world, second) == 2
    assert (await confirm(world, chat, second)).ending == "SUCCEEDED"
    await press(world, chat, button, second)
    assert (await world.chat_row(chat)).state == "RESOLVED", "a late tap calls nobody"


async def uncertain_booking(world: World) -> tuple[Chat, UUID]:
    """The customer said yes, and we cannot see yet whether it was saved."""
    chat = await world.open_chat(await world.tenant(Source.DEMO))
    await say(world, chat, "kal shaam")
    offered = await open_offer(world, chat)
    assert offered is not None
    world.tms.faults.next("write", Fault.DROP_AFTER)
    world.tms.faults.next("read", None, *[Fault.ERROR_BEFORE] * 40)
    await press(world, chat, "yes", offered)
    assert (await world.chat_row(chat)).state == "WRITING"
    return chat, offered


@pytest.mark.parametrize("bound", [True, False], ids=["its own offer", "another offer"])
async def test_a_no_button_during_a_booking(
    world: World, fake_clock: FakeClock, bound: bool
) -> None:
    chat, offered = await uncertain_booking(world)
    await press(world, chat, "no", offered if bound else uuid4())
    reason = (await world.chat_row(chat)).unresolved_reason
    assert reason == ("customer_changed" if bound else None)
    await let_the_worker_finish(world, fake_clock)
    row = await world.chat_row(chat)
    assert row.state == ("NEEDS_HUMAN" if bound else "RESOLVED")


async def test_a_no_button_that_came_too_late_reaches_a_person(
    world: World, fake_clock: FakeClock
) -> None:
    """The booking is proven while we answer. The no was still meant for exactly that booking."""
    chat, offered = await uncertain_booking(world)
    world.tms.faults = FaultPlan()
    fake_clock.advance(120)
    await press(world, chat, "no", offered, client_event_id="tap-0002")
    row = await world.chat_row(chat)
    assert (row.state, row.unresolved_reason) == ("NEEDS_HUMAN", "change_after_outcome")


async def test_a_typed_yes_without_the_last_number_books_nothing(desk: DeskWorld) -> None:
    page = await opened(desk)
    await page.type("tomorrow evening")
    offer_id = page.view["offer_id"]
    reply = await page.post(text="yes", after=None)
    assert reply.status == 200
    assert desk.bookings(page.awb, DEMO_KEY) == 0
    assert reply.body["offer_id"] == offer_id
    assert names(reply.body["messages"][-1]["text"], 22, "evening")
    page._keep(reply)
    # The button names its offer, so it needs no number.
    assert (await page.post(button="yes", offer_id=offer_id, after=None)).status == 200
    assert desk.bookings(page.awb, DEMO_KEY) == 1
    stopped = await page.post(text="STOP", after=None)
    assert stopped.body["opted_out"] is True


# --- The languages of a brand


async def test_a_yes_in_another_language_does_not_book(world: World) -> None:
    chat = await world.open_chat(await world.tenant())
    await restrict(world, chat, "en")
    (first,) = await say(world, chat, "kal shaam")
    assert first.isascii(), "understood, and offered in the brand's own language"
    (asked,) = await say(world, chat, "haan ji")
    assert "English" in asked
    assert "?" in asked, "the offer once more"
    assert await world.count(Outbox) == 0
    await say(world, chat, "हाँ")
    assert (await world.chat_row(chat)).state == "NEEDS_HUMAN", "the second time a person"
    assert await world.count(Outbox) == 0


@pytest.mark.parametrize("words", ["ok", "yes", "sure", "👍"])
async def test_a_yes_that_everybody_writes_books_in_any_brand(world: World, words: str) -> None:
    chat = await world.open_chat(await world.tenant())
    await restrict(world, chat, "ta")
    await say(world, chat, "kal shaam")
    await say(world, chat, words)
    assert world.traffic(chat.awb).count("reattempt") == 1


async def test_a_button_and_a_stop_work_in_any_brand(world: World) -> None:
    tenant = await world.tenant()
    one, two = await world.open_chat(tenant), await world.open_chat(tenant)
    await restrict(world, one, "en")
    await say(world, one, "kal shaam")
    await press(world, one, "yes", await open_offer(world, one))
    assert world.traffic(one.awb).count("reattempt") == 1
    assert len(await say(world, two, "मैसेज बंद करो")) == 1
    assert (await world.chat_row(two)).state == "OPTED_OUT"


async def test_a_yes_in_another_language_agrees_to_no_offer_of_a_person(
    world: World, chat: Chat
) -> None:
    await restrict(world, chat, "en")
    offered = await offer(world, chat, world.slot())
    await say(world, chat, "haan ji")
    assert await agreed(world, offered) is None
    assert await refusal(confirm(world, chat, offered)) == "not_agreed"
    assert (await last_text(world, chat)).sender == "customer"
    await say(world, chat, "yes")
    assert await agreed(world, offered) is not None


# --- The rules on their own


def test_what_ends_an_offer(fake_clock: FakeClock) -> None:
    now = fake_clock.now()
    booking = Reattempt(date=now.date(), slot=Slot.EVENING)
    back = Return(reason="CUSTOMER REQUESTED RETURN")
    cases: list[tuple[Payload, str, bool, bool]] = [
        (booking, "no", True, True),
        (booking, "no thanks", True, True),
        (booking, "in the morning", True, False),
        (booking, "no, in the morning", True, False),
        (booking, "please return it", True, False),
        (booking, "haan lekin mere bhai ko", True, False),
        (booking, "yes", False, False),
        (booking, "what?", False, False),
        (back, "no, please deliver it", True, False),
        (PaymentChange(), "no online payment", True, True),
    ]
    for payload, words, ends, plain in cases:
        heard = understand(words)
        assert ends_offer(payload, heard, now) is ends, words
        assert only_refuses(payload, heard) is plain, words
