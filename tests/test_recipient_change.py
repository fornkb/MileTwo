"""The TMS names another recipient. Whatever the earlier one agreed to counts no more."""

from typing import Any
from uuid import UUID

import pytest
from sqlalchemy import select, update
from sqlalchemy.engine import URL

from app.agent.desk import DeskRefused
from app.console.queue import ESCALATED, REASONS
from app.core.tenants import Source
from app.db.models import Conversation, Event, Job, Message, OptOut, Outbox, Proposal
from app.ingest.cases import import_rows
from app.outbox.enqueue import Refused
from app.tms.types import NdrRow
from fake_tms.faults import Fault
from tests.conftest import FakeClock
from tests.desk_world import DeskWorld
from tests.test_api_demo import code, link, ready
from tests.test_desk_offers import (
    ADDRESS,
    ONE,
    TWO,
    confirm,
    give_back,
    let_the_worker_finish,
    lose_the_reply,
    offer,
    refusal,
    say,
    take,
    version,
)
from tests.world import Chat, World

CHANGED = "recipient_changed"
NEW_PHONE = "9000000777"


async def change(world: World, chat: Chat, **customer: Any) -> None:
    """The TMS shows other details of the same failed delivery, and we read it again.

    The list hides a parcel that is booked, so the row goes in directly, as a scan would do.
    """
    ndr = world.tms.tenants["fake-key"].shipments[chat.awb].ndr
    ndr["customer"] |= customer
    row = NdrRow.model_validate({**ndr, "status": "open"})
    async with world.engine.begin() as connection:
        await import_rows(
            connection,
            world.keyring,
            chat.tenant,
            [row],
            now=world.clock.now(),
            discovered_by="scan",
        )


async def offers(world: World) -> list[tuple[str, str | None]]:
    async with world.engine.connect() as connection:
        rows = await connection.execute(select(Proposal.status, Proposal.ended_by))
        return [(row.status, row.ended_by) for row in rows]


async def write_of(world: World) -> Any:
    async with world.engine.connect() as connection:
        return (await connection.execute(select(Outbox))).one()


async def our_words(world: World, chat: Chat) -> int:
    return await world.count(
        Message,
        Message.conversation_id == chat.conversation_id,
        Message.sender != "customer",
        Message.delivery_state == "delivered",
    )


async def confirm_recipient(world: World, chat: Chat, operator: str = ONE) -> Any:
    return await world.services.desk.confirm_recipient(
        chat.tenant.id, chat.conversation_id, operator, version=await version(world, chat)
    )


@pytest.fixture(params=[Source.PILOT, Source.DEMO, Source.EVAL])
async def offered(world: World, request: pytest.FixtureRequest) -> Chat:
    """The automation has just shown an offer."""
    chat = await world.open_chat(await world.tenant(request.param))
    assert await say(world, chat, "kal shaam")
    assert (await world.chat_row(chat)).state == "AWAITING_CONFIRMATION"
    return chat


@pytest.fixture
async def agreed_with(world: World) -> Chat:
    """A person owns the chat, and the customer has agreed to their offer."""
    chat = await world.open_chat(await world.tenant())
    await take(world, chat)
    await offer(world, chat, world.slot())
    await say(world, chat, "haan")
    return chat


# --- What counts as another recipient


@pytest.mark.parametrize("new", [NEW_PHONE, None, "not a number"])
async def test_another_phone_ends_the_offer(world: World, offered: Chat, new: str | None) -> None:
    async with world.engine.begin() as connection:
        await connection.execute(update(Conversation).values(chat_token_hash="0" * 64))
    before = await world.chat_row(offered)
    await change(world, offered, phone=new)
    row = await world.chat_row(offered)
    assert (row.state, row.unresolved_reason) == ("NEEDS_HUMAN", CHANGED)
    assert row.recipient_changed_at == world.clock.now()
    assert row.chat_token_hash is None
    assert row.draft is None, "it can hold parts of the earlier person's address"
    assert row.version > before.version
    assert await offers(world) == [("REVOKED", CHANGED)]
    assert (await world.events(offered.shipment_id)).count(CHANGED) == 1

    assert await say(world, offered, "haan") == []
    assert await world.count(Outbox) == 0
    assert "reattempt" not in world.traffic(offered.awb)
    assert (await world.chat_row(offered)).unresolved_reason == CHANGED


async def test_another_customer_id_ends_the_offer(world: World) -> None:
    chat = await world.open_chat(await world.tenant())
    await change(world, chat, customer_id="customer-one")
    assert (await world.chat_row(chat)).recipient_changed_at is None, "the first id is only news"
    await say(world, chat, "kal shaam")
    await change(world, chat, customer_id="customer-two")
    assert (await world.chat_row(chat)).recipient_changed_at is not None
    assert await offers(world) == [("REVOKED", CHANGED)]
    assert await say(world, chat, "haan") == []
    assert await world.count(Outbox) == 0


async def test_a_customer_id_that_disappears_counts_too(world: World) -> None:
    chat = await world.open_chat(await world.tenant())
    await change(world, chat, customer_id="customer-one")
    await change(world, chat, customer_id=None)
    assert (await world.chat_row(chat)).recipient_changed_at is not None


@pytest.mark.parametrize(
    "customer",
    [{}, {"name": "Test Two"}, {"preferred_language": "ta"}, {"phone": "+91 {phone}"}],
    ids=["nothing", "name", "language", "same number"],
)
async def test_other_details_change_nothing(
    world: World, offered: Chat, customer: dict[str, str]
) -> None:
    ndr = world.tms.tenants["fake-key"].shipments[offered.awb].ndr
    more = {name: text.format(phone=ndr["customer"]["phone"]) for name, text in customer.items()}
    ndr["address"]["line1"] = "Flat 9, Synthetic Lane"
    before = await world.chat_row(offered)
    await change(world, offered, **more)
    assert await world.chat_row(offered) == before
    assert "case_updated" in await world.events(offered.shipment_id)
    assert await say(world, offered, "haan")
    assert world.tms.bookings(offered.awb) == 1


async def test_an_unchanged_row_changes_nothing(world: World, offered: Chat) -> None:
    before = await world.chat_row(offered)
    await world.read(offered.tenant, offered.awb)
    assert await world.chat_row(offered) == before


async def test_an_older_failure_of_the_parcel_does_not_count(
    world: World, fake_clock: FakeClock
) -> None:
    """Only the current failed delivery says who the recipient is."""
    tenant = await world.tenant()
    awb = world.new_ndr(tenant)
    await world.read(tenant, awb)
    old = dict(world.tms.tenants["fake-key"].shipments[awb].ndr)
    fake_clock.advance(3600)
    await world.tms.fail_again(awb, at=fake_clock.now())
    chat = await world.open_chat(tenant, awb)
    old["customer"] = {**old["customer"], "phone": NEW_PHONE}
    row = NdrRow.model_validate({**old, "status": "open"})
    async with world.engine.begin() as connection:
        await import_rows(
            connection, world.keyring, tenant, [row], now=fake_clock.now(), discovered_by="scan"
        )
    assert (await world.chat_row(chat)).recipient_changed_at is None


# --- While a write is open


async def test_a_yes_that_was_not_sent_yet_is_cancelled(world: World) -> None:
    chat = await world.open_chat(await world.tenant())
    write = await world.enqueue(chat, world.slot())
    await change(world, chat, phone=NEW_PHONE)
    row = await world.chat_row(chat)
    assert (row.state, row.unresolved_reason) == ("WRITING", CHANGED)
    done = await world.dispatch(write)
    assert (done.state, done.reason) == ("CANCELLED", CHANGED)
    assert "reattempt" not in world.traffic(chat.awb)
    row = await world.chat_row(chat)
    assert (row.state, row.unresolved_reason) == ("NEEDS_HUMAN", CHANGED)
    assert await world.outcome(write) is None
    assert not await world.count(Message, Message.kind == "outcome")


async def test_a_change_during_the_last_wait_still_holds_the_booking_back(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    chat = await world.open_chat(await world.tenant())
    write, client = await world.enqueue(chat, world.slot()), world.services.client
    reserve = client.reserve
    reads = 0

    async def then_change(*args: Any, **options: Any) -> Any:
        nonlocal reads
        slot, reads = await reserve(*args, **options), reads + 1
        if reads == 2:  # the read of the parcel had the first one
            await change(world, chat, phone=NEW_PHONE)
        return slot

    monkeypatch.setattr(client, "reserve", then_change)
    assert (await world.dispatch(write)).reason == CHANGED
    assert "reattempt" not in world.traffic(chat.awb)


@pytest.mark.parametrize("saved", [True, False])
async def test_a_booking_that_may_have_been_sent_is_checked_but_never_repeated(
    world: World, fake_clock: FakeClock, saved: bool
) -> None:
    chat = await world.open_chat(await world.tenant(Source.DEMO))
    await say(world, chat, "kal shaam")
    world.tms.faults.next("write", Fault.DROP_AFTER if saved else Fault.ERROR_BEFORE)
    world.tms.faults.next("read", None, *[Fault.ERROR_BEFORE] * 40)
    await say(world, chat, "haan")
    assert (await write_of(world)).state == "UNCERTAIN"
    words = await our_words(world, chat)
    await change(world, chat, phone=NEW_PHONE)
    assert (await world.chat_row(chat)).state == "WRITING"
    assert await say(world, chat, "ho gaya kya?") == []
    await let_the_worker_finish(world, fake_clock)
    assert world.traffic(chat.awb).count("reattempt") == 1
    assert (await write_of(world)).state == ("SUCCEEDED" if saved else "REVIEW")
    row = await world.chat_row(chat)
    assert (row.state, row.unresolved_reason) == ("NEEDS_HUMAN", CHANGED)
    assert row.outcome == ("reattempt" if saved else None)
    assert await our_words(world, chat) == words, "nobody hears of it"
    again = await world.confirm(await world.propose(chat, world.slot(2)))
    assert isinstance(again, Refused)


async def test_a_booked_chat_is_closed_to_the_earlier_recipient(world: World) -> None:
    chat = await world.open_chat(await world.tenant())
    write = await world.enqueue(chat, world.slot())
    assert (await world.dispatch(write)).state == "SUCCEEDED"
    await change(world, chat, phone=NEW_PHONE)
    row = await world.chat_row(chat)
    assert (row.state, row.unresolved_reason) == ("NEEDS_HUMAN", CHANGED)
    assert await world.outcome(write) is None, "the result still waited for its delivery"
    assert await world.messages(chat) == [("reply", "delivered"), ("outcome", "cancelled")]
    assert await say(world, chat, "kab aayega?") == []


async def test_a_politely_ended_chat_cannot_be_opened_again_by_the_earlier_recipient(
    world: World,
) -> None:
    chat = await world.open_chat(await world.tenant(), state="CLOSED")
    await change(world, chat, phone=NEW_PHONE)
    assert (await world.chat_row(chat)).state == "CLOSED", "nobody has to act yet"
    assert await say(world, chat, "kal shaam") == []
    row = await world.chat_row(chat)
    assert (row.state, row.unresolved_reason) == ("NEEDS_HUMAN", CHANGED)
    assert await offers(world) == []


# --- What still happens in the chat


async def test_stop_works_in_a_suspended_chat(world: World, offered: Chat) -> None:
    await change(world, offered, phone=NEW_PHONE)
    assert len(await say(world, offered, "STOP")) == 1
    assert await say(world, offered, "STOP") == []
    assert (await world.chat_row(offered)).state == "OPTED_OUT"
    assert world.traffic(offered.awb).count("opt-out") == 1
    assert await world.count(OptOut, OptOut.scope == "shipment") == 1


async def test_a_new_start_shows_nothing_of_the_earlier_talk(world: World) -> None:
    tenant = await world.tenant(Source.EVAL)
    awb = world.new_ndr(tenant)
    started = await world.services.agent.start(tenant, awb)
    chat = Chat(tenant, await world.read(tenant, awb), started.conversation_id, awb)
    await say(world, chat, "kal shaam")
    assert len((await world.services.agent.start(tenant, awb)).texts) == 2
    world.tms.tenants["fake-key"].shipments[awb].ndr["customer"]["phone"] = NEW_PHONE
    again = await world.services.agent.start(tenant, awb)
    assert (again.conversation_id, again.texts) == (started.conversation_id, [])


async def test_no_reminder_goes_to_the_earlier_recipient(
    world: World, fake_clock: FakeClock
) -> None:
    tenant, leader = await world.tenant(openers=True), await world.lead()
    awb = world.new_ndr(tenant)
    shipment_id = await world.read(tenant, awb)
    await world.services.jobs.run_due(leader)
    async with world.engine.connect() as connection:
        chat_id = (await connection.execute(select(Conversation.id))).scalar_one()
    chat = Chat(tenant, shipment_id, chat_id, awb)
    await change(world, chat, phone=NEW_PHONE)
    async with world.engine.begin() as connection:  # as if it had been claimed just before
        await connection.execute(
            update(Job).where(Job.kind == "reminder").values(done_at=None, result=None)
        )
        await connection.execute(update(Conversation).values(state="OPENED"))
    fake_clock.advance(3600)
    await world.services.jobs.run_due(leader)
    assert await world.messages(chat) == [("opener", "delivered")]


async def test_an_opener_that_was_not_sent_goes_to_the_new_recipient(world: World) -> None:
    tenant, leader = await world.tenant(openers=True), await world.lead()
    awb = world.new_ndr(tenant)
    await world.read(tenant, awb)
    world.tms.tenants["fake-key"].shipments[awb].ndr["customer"]["phone"] = NEW_PHONE
    await world.read(tenant, awb)
    await world.services.jobs.run_due(leader)
    async with world.engine.connect() as connection:
        chat = (await connection.execute(select(Conversation))).one()
    assert (chat.state, chat.recipient_changed_at) == ("OPENED", None)
    assert await world.count(Message, Message.kind == "opener") == 1


# --- At the desk


async def test_an_agreement_with_a_person_ends_too(world: World, agreed_with: Chat) -> None:
    async with world.engine.connect() as connection:
        old = (await connection.execute(select(Proposal.id))).scalar_one()
    await change(world, agreed_with, phone=NEW_PHONE)
    desk, ids = world.services.desk, (agreed_with.tenant.id, agreed_with.conversation_id, ONE)
    now = await version(world, agreed_with)
    assert await refusal(confirm(world, agreed_with, old)) == CHANGED
    assert await refusal(offer(world, agreed_with, world.slot(2))) == CHANGED
    assert await refusal(offer(world, agreed_with, ADDRESS)) == CHANGED
    assert await refusal(desk.say(*ids, "Hello", version=now)) == CHANGED
    assert await refusal(give_back(world, agreed_with)) == CHANGED
    assert await world.count(Outbox) == 0


async def test_a_person_checks_the_recipient_and_starts_anew(world: World, offered: Chat) -> None:
    await change(world, offered, phone=NEW_PHONE)
    assert await refusal(confirm_recipient(world, offered)) == "not_owner"
    taken = await take(world, offered)
    assert (taken.owner, taken.state) == ("HUMAN", "NEEDS_HUMAN")
    assert await refusal(confirm_recipient(world, offered, TWO)) == "not_owner"
    stale = world.services.desk.confirm_recipient(
        offered.tenant.id, offered.conversation_id, ONE, version=taken.version - 1
    )
    assert await refusal(stale) == "changed_meanwhile"

    done = await confirm_recipient(world, offered)
    assert (done.owner, done.state) == ("HUMAN", "NEEDS_HUMAN")
    assert await confirm_recipient(world, offered) == done, "a second press changes nothing"
    row = await world.chat_row(offered)
    assert (row.recipient_changed_at, row.unresolved_reason) == (None, None)
    assert (await world.events(offered.shipment_id)).count("recipient_confirmed") == 1
    await say(world, offered, "haan")
    assert await offers(world) == [("REVOKED", CHANGED)], "the old agreement stays dead"

    new = await offer(world, offered, world.slot(2))
    await say(world, offered, "haan")
    assert (await confirm(world, offered, new)).ending == "SUCCEEDED"
    assert world.tms.bookings(offered.awb) == 1


async def test_a_change_that_is_still_open_ends_before_the_recipient_is_confirmed(
    world: World, fake_clock: FakeClock
) -> None:
    """Otherwise the old yes could be sent once more."""
    chat = await world.open_chat(await world.tenant())
    await take(world, chat)
    offered = await offer(world, chat, world.slot())
    await say(world, chat, "haan")
    await lose_the_reply(world)
    assert (await confirm(world, chat, offered)).ending == "UNRESOLVED"
    await change(world, chat, phone=NEW_PHONE)
    with pytest.raises(DeskRefused) as caught:
        await confirm_recipient(world, chat)
    assert caught.value.code == "write_running"
    await let_the_worker_finish(world, fake_clock)
    assert (await confirm_recipient(world, chat)).state == "NEEDS_HUMAN"
    assert world.traffic(chat.awb).count("reattempt") == 1


async def test_a_second_change_suspends_the_chat_again(world: World, agreed_with: Chat) -> None:
    await change(world, agreed_with, phone=NEW_PHONE)
    await confirm_recipient(world, agreed_with)
    await change(world, agreed_with, phone="9000000778")
    assert await refusal(offer(world, agreed_with, world.slot())) == CHANGED


def test_the_desk_reads_why() -> None:
    assert "recipient" in REASONS[CHANGED]
    assert CHANGED in ESCALATED


async def test_the_routes_and_the_customer_link(database: URL) -> None:
    async with DeskWorld.running(database) as desk:
        visitor = await desk.visitor()
        chat: UUID = (await ready(desk, visitor))["COD_NOT_READY"]
        phone, old = await desk.browser(), await link(visitor, chat)
        async with desk.engine.begin() as connection:
            await connection.execute(
                update(Conversation)
                .where(Conversation.id == chat)
                .values(recipient_changed_at=desk.clock.now())
            )
        assert code(await visitor.post(f"/api/demo/chats/{chat}/link")) == (409, CHANGED)
        assert (await phone.get(old)).status == 200, "a refused link does not replace the old one"

        async def act(action: str, **body: Any) -> Any:
            async with desk.engine.connect() as connection:
                row = await connection.execute(
                    select(Conversation.version).where(Conversation.id == chat)
                )
            body = {"version": row.scalar_one(), **body}
            return await visitor.post(f"/api/desk/chats/{chat}/{action}", body)

        assert (await act("take-over")).status == 200
        refused = await act("messages", text="Hello", client_id="press-0001")
        assert code(refused) == (409, CHANGED)
        assert "Check who this is first" in refused.body["error"]["message"]
        confirmed = await act("confirm-recipient")
        assert (confirmed.status, confirmed.body["owner"]) == (200, "human")
        assert (await act("messages", text="Hello", client_id="press-0001")).status == 200
        assert (await visitor.post(f"/api/demo/chats/{chat}/link")).status == 200
        async with desk.engine.connect() as connection:
            event = (
                await connection.execute(select(Event).where(Event.type == "recipient_confirmed"))
            ).one()
        assert event.actor.startswith("operator:")
