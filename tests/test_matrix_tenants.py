"""Tenants and people side by side: a pause, a STOP and a shared number stay where they belong.

Customers use their own link, judges their own key, and people the desk. What was booked and who
is opted out comes from the fake TMS, what was heard from the pages and replies themselves.
"""

from collections import Counter
from collections.abc import AsyncIterator, Callable
from uuid import UUID

import pytest
from sqlalchemy import update
from sqlalchemy.engine import URL

from app.core.tenants import TenantContext
from app.crypto import SessionKeys
from app.db.models import Case, Conversation, Message, Shipment
from app.tms.types import Lane
from fake_tms.app import PLACEHOLDER_PHONE
from fake_tms.faults import Fault
from tests.desk_world import DEMO_KEY, PILOT_KEY, Browser, DeskWorld
from tests.eval_world import KEY, names
from tests.test_api_demo import eventually, wake
from tests.test_api_demo import link as demo_link
from tests.test_api_demo import ready as demo_ready
from tests.test_desk_races import Customer
from tests.world import secret_settings

SETTINGS = "/api/desk/settings"
TOMORROW = ("2026-12-22", "evening")
OTHER_JUDGE = "SENTINEL_KEY_TWO"


@pytest.fixture
async def desk(database: URL) -> AsyncIterator[DeskWorld]:
    async with DeskWorld.running(database) as world:
        yield world


async def with_link(desk: DeskWorld, tenant: TenantContext, awb: str) -> Customer:
    """A customer of our own tenant. A real channel would send this link."""
    started = await desk.services.agent.start(tenant, awb)
    return await linked(desk, started.conversation_id)


async def linked(desk: DeskWorld, chat: UUID) -> Customer:
    secret = desk.services.settings.demo_session_secret
    assert secret is not None
    keys = SessionKeys(secret)
    token = keys.new_token()
    async with desk.engine.begin() as connection:
        await connection.execute(
            update(Conversation)
            .where(Conversation.id == chat)
            .values(chat_token_hash=keys.chat_digest(token))
        )
    customer = Customer(await desk.browser(), token)
    await customer.look()
    return customer


async def of_visitor(desk: DeskWorld, visitor: Browser) -> tuple[Customer, str]:
    """The phone beside a visitor's first demo case, and its AWB."""
    chat = (await demo_ready(desk, visitor))["CUSTOMER_NOT_REACHABLE"]
    path = await demo_link(visitor, chat)
    customer = Customer(await desk.browser(), path.rsplit("/", 1)[1])
    await customer.look()
    async with desk.engine.connect() as connection:
        awb = await connection.scalar(
            Shipment.__table__.select()
            .with_only_columns(Shipment.awb)
            .join(Conversation, Conversation.shipment_id == Shipment.id)
            .where(Conversation.id == chat)
        )
    return customer, str(awb)


# --- Pause


@pytest.mark.parametrize("paused", ["pilot", "demo"])
async def test_a_pause_silences_one_tenant_and_no_other(desk: DeskWorld, paused: str) -> None:
    """STOP still works in the paused one, and the others book as if nothing happened."""
    pilot, staff, visitor = await desk.pilot(), await desk.staff(), await desk.visitor()
    our_awb = desk.new_parcel(PILOT_KEY, phone="9000000011")
    ours = await with_link(desk, pilot, our_awb)
    theirs, their_awb = await of_visitor(desk, visitor)
    judge_awb = desk.new_parcel()
    chat = (await desk.judge.start(judge_awb)).conversation_id

    who = staff if paused == "pilot" else visitor
    assert (await who.patch(SETTINGS, {"mode": "paused"})).status == 200
    silent, silent_awb, silent_key = (
        (ours, our_awb, PILOT_KEY) if paused == "pilot" else (theirs, their_awb, DEMO_KEY)
    )
    working, working_awb, working_key = (
        (theirs, their_awb, DEMO_KEY) if paused == "pilot" else (ours, our_awb, PILOT_KEY)
    )

    assert await silent.say("kal shaam") == []
    assert await silent.say("haan") == []
    assert desk.bookings(silent_awb, silent_key) == 0

    assert await working.say("kal shaam")
    assert len(await working.say("haan")) == 1
    assert desk.booked(working_awb, working_key) == TOMORROW
    assert (await desk.judge.say(chat, "kal shaam")).texts
    assert names((await desk.judge.say(chat, "haan")).text, 22, "evening")
    assert desk.booked(judge_awb) == TOMORROW

    assert len(await silent.say("STOP")) == 1
    for words in ("haan", "STOP", "kal shaam"):
        assert await silent.say(words) == []
    assert desk.parcel(silent_awb, silent_key).opted_out, "the TMS hears of it during a pause"
    assert (await who.patch(SETTINGS, {"mode": "autonomous"})).status == 200
    assert await silent.say("kal shaam") == [], "and the end of the pause changes nothing"
    assert not desk.parcel(working_awb, working_key).opted_out


# --- Isolation


async def test_a_key_reaches_only_its_own_parcels(desk: DeskWorld) -> None:
    """Two judges, our own tenant and a demo. Nobody starts or continues a foreign chat."""
    # Count every courier call from the requests below, without unrelated pilot polling.
    await desk.app.state.worker.stop()
    own, foreign = desk.new_parcel(), desk.new_parcel(OTHER_JUDGE)
    pilot_awb, demo_awb = desk.new_parcel(PILOT_KEY), desk.new_parcel(DEMO_KEY)
    for awb in (foreign, pilot_awb, demo_awb):
        refused = await desk.judge.start(awb)
        assert refused.status == 404, awb
    for key in (PILOT_KEY, DEMO_KEY):
        assert (await desk.judge.start(pilot_awb, key)).status in (401, 403)
    assert await desk.count(Conversation) == 0

    chat = (await desk.judge.start(own)).conversation_id
    ours = await with_link(desk, await desk.pilot(), pilot_awb)
    foreign_chat = await _chat_of(desk, pilot_awb)
    before = len(desk.tms.calls_log)
    assert (await desk.judge.say(str(foreign_chat), "kal shaam")).status == 404
    assert (await desk.judge.say(str(foreign_chat), "STOP")).status == 404
    assert len(desk.tms.calls_log) == before
    assert await ours.say("kal shaam"), "the foreign STOP silenced nobody"
    assert (await desk.judge.say(chat, "kal shaam")).texts
    assert (await desk.judge.say(chat, "haan")).texts
    booked = Counter(write.awb for write in desk.sent)
    assert booked == {own: 1}


async def _chat_of(desk: DeskWorld, awb: str) -> UUID:
    async with desk.engine.connect() as connection:
        found = await connection.scalar(
            Conversation.__table__.select()
            .with_only_columns(Conversation.id)
            .join(Shipment, Shipment.id == Conversation.shipment_id)
            .where(Shipment.awb == awb)
        )
    assert isinstance(found, UUID)
    return found


# --- STOP and shared numbers


async def test_a_real_customer_stops_every_parcel_and_only_their_own(
    database: URL, record_property: Callable[[str, object], None]
) -> None:
    """One person with four parcels, one of them not written to yet, and one other customer."""
    async with DeskWorld.running(database, openers_enabled=True) as desk:
        pilot = await desk.pilot()
        spellings = ("9000000021", "+91 90000-00021", "09000000021")
        parcels = [desk.new_parcel(PILOT_KEY, phone=phone) for phone in spellings]
        one, two, three = [await with_link(desk, pilot, awb) for awb in parcels]
        stranger_awb = desk.new_parcel(PILOT_KEY, phone="9000000022")
        await with_link(desk, pilot, stranger_awb)
        assert await two.say("kal shaam"), "an offer is open here"

        assert len(await one.say("STOP")) == 1
        heard = 0
        for customer in (one, two, three):
            for words in ("haan", "kal shaam", "STOP"):
                heard += len(await customer.say(words))
        # A parcel that fails after the STOP. Its first message must never go out.
        fourth = desk.new_parcel(PILOT_KEY, phone="9000000021")
        await desk.services.hints.read_parcel(pilot.id, fourth, lane=Lane.START, by="direct")
        assert (await desk.services.agent.start(pilot, fourth)).texts == []
        await desk.restart()
        for _ in range(3):  # hours later, with every reminder due
            desk.clock.advance(3600)
            await desk.work()
        openers = await desk.count(
            Message,
            Message.conversation_id == Conversation.id,
            Conversation.shipment_id == Shipment.id,
            Shipment.awb == fourth,
        )
        record_property("messages_after_stop", heard + openers)
        assert (heard, openers) == (0, 0)
        assert [desk.bookings(awb, PILOT_KEY) for awb in (*parcels, fourth)] == [0, 0, 0, 0]
        assert {write.action for write in desk.sent} == {"opt-out"}
        assert desk.parcel(parcels[0], PILOT_KEY).opted_out

        again = await linked(desk, await _chat_of(desk, stranger_awb))
        assert await again.say("parso subah")
        assert len(await again.say("haan")) == 1
        assert desk.bookings(stranger_awb, PILOT_KEY) == 1


async def test_a_shared_dummy_phone_never_silences_somebody_else(desk: DeskWorld) -> None:
    """All sandbox parcels carry one number (E16), for judges and for demo visitors."""
    one, two = (desk.new_parcel(phone=PLACEHOLDER_PHONE) for _ in range(2))
    other = desk.new_parcel(OTHER_JUDGE, phone=PLACEHOLDER_PHONE)
    chats = [
        (await desk.judge.start(awb, key)).conversation_id
        for awb, key in ((one, KEY), (two, KEY), (other, OTHER_JUDGE))
    ]
    assert len((await desk.judge.say(chats[0], "STOP")).texts) == 1
    visitor = await desk.visitor()
    guest, guest_awb = await of_visitor(desk, visitor)
    for chat in chats[1:]:
        assert (await desk.judge.say(chat, "kal shaam")).texts
        assert names((await desk.judge.say(chat, "haan")).text, 22, "evening")
    assert await guest.say("kal shaam")
    assert await guest.say("haan")
    assert (await desk.judge.say(chats[0], "haan")).texts == []
    assert [desk.bookings(one), desk.bookings(two)] == [0, 1]
    assert desk.bookings(other, OTHER_JUDGE) == desk.bookings(guest_awb, DEMO_KEY) == 1
    opted_out = [
        awb
        for tenant in desk.tms.tenants.values()
        for awb, parcel in tenant.shipments.items()
        if parcel.opted_out
    ]
    assert opted_out == [one]


# --- T3 as the customer sees it


async def test_t3_five_webhooks_and_the_scan_write_to_the_customer_once(database: URL) -> None:
    async with DeskWorld.running(database, openers_enabled=True) as desk:
        await desk.pilot()
        owner, secret = desk.tms.tenants[PILOT_KEY], secret_settings()["webhook_secret"]
        owner.webhook_url = f"/hooks/tms/{secret}"

        async def deliver(url: str, payload: object) -> None:
            assert (await desk.judge.http.post(url, json=payload)).status_code == 202

        desk.tms._deliver = deliver
        desk.tms.faults.next("webhook", Fault.WEBHOOK_DUP)
        awb = desk.new_parcel(PILOT_KEY, phone="9000000031")
        await desk.tms.announce(owner, desk.parcel(awb, PILOT_KEY).ndr)
        assert len(desk.tms.deliveries) == 5

        async def opened() -> bool:
            return await desk.count(Message, Message.kind == "opener") > 0

        await eventually(desk, opened, "nobody wrote to the customer")
        scanner, pilot = desk.services.scanner, await desk.pilot()
        await scanner.sync_now(pilot.id)
        await desk.restart()
        await desk.tms.announce(owner, desk.parcel(awb, PILOT_KEY).ndr)
        for _ in range(3):
            await desk.work()
            wake(desk)
        customer = await linked(desk, await _chat_of(desk, awb))
        page = await customer.phone.get(f"/api/chat/{customer.token}", after=0)
        assert len(page.body["messages"]) == 1, "one case, one first message"
        assert await desk.count(Case) == 1
        assert await desk.count(Conversation) == 1
