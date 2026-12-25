"""A person changes a parcel only with the customer's own yes to exactly that offer."""

import asyncio
from datetime import date, timedelta
from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy import insert, select, update

from app.agent.desk import DeskRefused, Executed, Standing
from app.clock import ist_date
from app.core.rules import AddressChange, Payload, PaymentChange, Reattempt, Return, Slot
from app.core.tenants import Source
from app.db.models import Conversation, Event, Message, Outbox, Proposal, Tenant, TurnUsage
from fake_tms.faults import Fault, FaultPlan
from tests.conftest import FakeClock
from tests.world import Chat, World

ONE, TWO = "agent-one", "agent-two"
RETURN = Return(reason="CUSTOMER REQUESTED RETURN")
ADDRESS = AddressChange(
    line1="Flat 12B", landmark="near Clock Tower", city="Testville", pincode="999001"
)


async def say(world: World, chat: Chat, words: str, **more: Any) -> list[str]:
    return await world.services.agent.receive(
        chat.conversation_id, words, source=chat.tenant.source, **more
    )


async def version(world: World, chat: Chat) -> int:
    return int((await world.chat_row(chat)).version)


async def take(world: World, chat: Chat, operator: str = ONE) -> Standing:
    return await world.services.desk.take_over(
        chat.tenant.id, chat.conversation_id, operator, version=await version(world, chat)
    )


async def offer(world: World, chat: Chat, payload: Payload, operator: str = ONE) -> UUID:
    await world.services.desk.offer(
        chat.tenant.id,
        chat.conversation_id,
        operator,
        payload,
        version=await version(world, chat),
    )
    async with world.engine.connect() as connection:
        found = await connection.scalar(select(Proposal.id).where(Proposal.status == "PENDING"))
    assert found is not None
    return found


async def confirm(world: World, chat: Chat, offer_id: UUID, operator: str = ONE) -> Executed:
    return await world.services.desk.confirm(
        chat.tenant.id,
        chat.conversation_id,
        operator,
        offer_id,
        version=await version(world, chat),
    )


async def give_back(world: World, chat: Chat, operator: str = ONE) -> Standing:
    return await world.services.desk.give_back(
        chat.tenant.id, chat.conversation_id, operator, version=await version(world, chat)
    )


async def refusal(work: Any) -> str:
    with pytest.raises(DeskRefused) as caught:
        await work
    return caught.value.code


async def agreed(world: World, offer_id: UUID) -> int | None:
    async with world.engine.connect() as connection:
        found: int | None = await connection.scalar(
            select(Proposal.agreed_turn).where(Proposal.id == offer_id)
        )
        return found


async def last_text(world: World, chat: Chat) -> Any:
    async with world.engine.connect() as connection:
        return (
            await connection.execute(
                select(Message.sender, Message.kind, Message.template, Message.display_text)
                .where(Message.conversation_id == chat.conversation_id)
                .order_by(Message.seq.desc())
                .limit(1)
            )
        ).one()


@pytest.fixture
async def chat(world: World) -> Chat:
    """Taken over by the first person."""
    chat = await world.open_chat(await world.tenant())
    await take(world, chat)
    return chat


# --- The whole way


async def test_an_offer_needs_the_customers_yes_and_books_exactly_that(
    world: World, chat: Chat
) -> None:
    wanted = world.slot()
    offered = await offer(world, chat, wanted)
    row = await last_text(world, chat)
    assert (row.sender, row.kind, row.template) == ("operator", "reply", "confirm_slot")
    assert await refusal(confirm(world, chat, offered)) == "not_agreed"
    assert await say(world, chat, "haan") == [], "a person answers here, not the automation"
    assert await world.count(Outbox) == 0, "a yes alone books nothing"
    done = await confirm(world, chat, offered)
    assert (done.ending, done.standing.state) == ("SUCCEEDED", "RESOLVED")
    assert world.traffic(chat.awb).count("reattempt") == 1
    async with world.engine.connect() as connection:
        write = (await connection.execute(select(Outbox))).one()
        proposal = (await connection.execute(select(Proposal))).one()
        actors = {
            row.type: row.actor
            for row in await connection.execute(
                select(Event.type, Event.actor).where(Event.shipment_id == chat.shipment_id)
            )
        }
    assert write.actor == proposal.confirmed_by == f"operator:{ONE}"
    assert proposal.confirmed_turn == proposal.agreed_turn == 2
    assert actors["taken_over"] == actors["offer_made"] == f"operator:{ONE}"
    assert actors["write_enqueued"] == actors["outcome_delivered"] == f"operator:{ONE}"
    assert actors["offer_agreed"] == "customer"
    told = await last_text(world, chat)
    assert (told.sender, told.kind, told.template) == ("operator", "outcome", "booked")


@pytest.mark.parametrize(
    ("payload", "call"),
    [(ADDRESS, "address"), (PaymentChange(), "payment-mode"), (RETURN, "rto")],
)
async def test_every_kind_of_change_goes_the_same_way(
    world: World, chat: Chat, payload: Payload, call: str
) -> None:
    offered = await offer(world, chat, payload)
    shown = (await last_text(world, chat)).display_text
    assert "Clock Tower" not in shown
    assert "999001" not in shown
    await say(world, chat, "yes")
    done = await confirm(world, chat, offered)
    assert done.ending == "SUCCEEDED"
    assert world.traffic(chat.awb).count(call) == 1
    # Only a booking or a return ends the case. After the others the person carries on.
    assert done.standing.state == ("RESOLVED" if call == "rto" else "NEEDS_HUMAN")
    assert done.standing.owner == "HUMAN"


async def test_pressing_execute_twice_books_once(world: World, chat: Chat) -> None:
    offered = await offer(world, chat, world.slot())
    await say(world, chat, "haan")
    now = await version(world, chat)
    desk = world.services.desk
    ids = (chat.tenant.id, chat.conversation_id, ONE, offered)
    both = await asyncio.gather(*(desk.confirm(*ids, version=now) for _ in range(2)))
    assert [done.ending for done in both] == ["SUCCEEDED"] * 2
    assert (await confirm(world, chat, offered)).ending == "SUCCEEDED"
    assert world.traffic(chat.awb).count("reattempt") == 1
    assert await world.count(Message, Message.kind == "outcome") == 1


# --- What counts as a yes


@pytest.mark.parametrize("words", ["nahi", "parso subah", "haan lekin parso", "kitna time lagega"])
async def test_only_a_plain_yes_agrees(world: World, chat: Chat, words: str) -> None:
    offered = await offer(world, chat, world.slot())
    await say(world, chat, words)
    assert await agreed(world, offered) is None
    assert await refusal(confirm(world, chat, offered)) == "not_agreed"


@pytest.mark.parametrize("words", ["nahi rehne do", "parso", "ek insaan se baat karni hai"])
async def test_a_later_wish_takes_the_yes_back(world: World, chat: Chat, words: str) -> None:
    offered = await offer(world, chat, world.slot())
    await say(world, chat, "haan")
    before = await version(world, chat)
    await say(world, chat, words)
    late = world.services.desk.confirm(
        chat.tenant.id, chat.conversation_id, ONE, offered, version=before
    )
    assert await refusal(late) == "not_agreed"
    assert await world.count(Outbox) == 0


async def test_thanks_changes_nothing_but_the_screen_must_be_current(
    world: World, chat: Chat
) -> None:
    offered = await offer(world, chat, world.slot())
    await say(world, chat, "haan")
    before = await version(world, chat)
    await say(world, chat, "thank you")
    stale = world.services.desk.confirm(
        chat.tenant.id, chat.conversation_id, ONE, offered, version=before
    )
    assert await refusal(stale) == "changed_meanwhile"
    assert (await confirm(world, chat, offered)).ending == "SUCCEEDED"


async def test_a_yes_to_something_else_is_no_yes_to_the_offer(world: World, chat: Chat) -> None:
    """The person asked another question below the offer, so the word could mean either."""
    offered = await offer(world, chat, RETURN)
    await world.services.desk.say(
        chat.tenant.id,
        chat.conversation_id,
        ONE,
        "Or shall the courier try again?",
        version=await version(world, chat),
    )
    await say(world, chat, "haan")
    assert await agreed(world, offered) is None
    # A button names its offer, so there it is clear.
    await world.services.agent.press(
        chat.conversation_id, "yes", source=chat.tenant.source, offer_id=offered
    )
    assert await agreed(world, offered) is not None


async def test_a_yes_that_crossed_the_offer_on_its_way_is_no_yes(world: World, chat: Chat) -> None:
    await world.services.desk.say(
        chat.tenant.id,
        chat.conversation_id,
        ONE,
        "Are you at home these days?",
        version=await version(world, chat),
    )
    on_screen = len(await world.messages(chat))
    offered = await offer(world, chat, RETURN)
    await say(world, chat, "yes", seen=on_screen)
    assert await agreed(world, offered) is None
    await say(world, chat, "yes", seen=on_screen + 2)
    assert await agreed(world, offered) is not None


async def test_a_button_beside_an_older_offer_agrees_to_nothing(world: World, chat: Chat) -> None:
    first = await offer(world, chat, world.slot(1))
    second = await offer(world, chat, world.slot(2))
    await world.services.agent.press(
        chat.conversation_id, "yes", source=chat.tenant.source, offer_id=first
    )
    assert await agreed(world, second) is None
    assert await refusal(confirm(world, chat, first)) == "not_agreed"


# --- What may be offered


def _day(world: World, days: int) -> date:
    return ist_date(world.clock.now()) + timedelta(days=days)


async def test_an_impossible_offer_is_refused_before_the_customer_sees_it(
    world: World, chat: Chat
) -> None:
    # The clock stands at 17:30 on a Tuesday, so Sunday is five days away.
    impossible = {
        "slot_over": Reattempt(date=_day(world, 0), slot=Slot.MORNING),
        "date_past": Reattempt(date=_day(world, -1), slot=Slot.EVENING),
        "date_too_far": Reattempt(date=_day(world, 5), slot=Slot.EVENING),
        "not_paid": Reattempt(date=_day(world, 1), slot=Slot.EVENING, note="LEAVE WITH SECURITY"),
        "pincode_unserved": ADDRESS.model_copy(update={"pincode": "888888"}),
    }
    before = await world.messages(chat)
    for reason, payload in impossible.items():
        assert await refusal(offer(world, chat, payload)) == reason
    assert await world.messages(chat) == before
    assert await world.count(Proposal) == 0


async def test_an_offer_that_cannot_count_costs_no_lookup(world: World, chat: Chat) -> None:
    calls = len(world.tms.calls_log)
    desk, now = world.services.desk, await version(world, chat)
    ids = (chat.tenant.id, chat.conversation_id)
    assert await refusal(desk.offer(*ids, TWO, ADDRESS, version=now)) == "not_owner"
    assert await refusal(desk.offer(*ids, ONE, ADDRESS, version=now - 1)) == "changed_meanwhile"
    assert await refusal(desk.offer(uuid4(), ids[1], ONE, ADDRESS, version=now)) == "unknown_chat"
    assert len(world.tms.calls_log) == calls


async def test_a_full_demo_takes_no_more_words_of_a_person(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    visitor, staff = await world.tenant(Source.DEMO), await world.tenant(key="another-key")
    chats = [await world.open_chat(visitor), await world.open_chat(staff)]
    for chat in chats:
        await take(world, chat)
        await say(world, chat, "hello")
    monkeypatch.setattr("app.agent.demo_limits.MESSAGES", 1)
    demo, ours = chats
    assert await refusal(offer(world, demo, world.slot())) == "demo_limit"
    assert await world.count(Proposal, Proposal.status == "PENDING") == 0
    await offer(world, ours, world.slot())


async def test_after_a_booking_nothing_more_is_offered(world: World, chat: Chat) -> None:
    offered = await offer(world, chat, world.slot())
    await say(world, chat, "haan")
    await confirm(world, chat, offered)
    assert await refusal(offer(world, chat, world.slot(2))) == "already_done"
    assert await refusal(offer(world, chat, RETURN)) == "already_done"


# --- Who may act


async def test_only_the_owner_acts(world: World, chat: Chat) -> None:
    offered = await offer(world, chat, world.slot())
    await say(world, chat, "haan")
    assert await refusal(offer(world, chat, world.slot(2), TWO)) == "not_owner"
    assert await refusal(confirm(world, chat, offered, TWO)) == "not_owner"
    assert await refusal(give_back(world, chat, TWO)) == "not_owner"
    assert await refusal(take(world, chat, TWO)) == "already_taken"
    assert await world.count(Outbox) == 0


async def test_an_offer_and_its_yes_end_when_the_chat_is_given_back(
    world: World, chat: Chat
) -> None:
    offered = await offer(world, chat, world.slot())
    await say(world, chat, "haan")
    back = await give_back(world, chat)
    assert (back.owner, back.state, back.operator) == ("AI", "COLLECTING", None)
    assert await refusal(confirm(world, chat, offered)) in {"not_pending", "not_owner"}
    assert await say(world, chat, "haan"), "the automation answers again"
    assert await world.count(Outbox) == 0, "but books nothing that was agreed before"


async def test_a_repeated_press_changes_nothing(world: World) -> None:
    chat = await world.open_chat(await world.tenant())
    seen = await version(world, chat)
    desk, ids = world.services.desk, (chat.tenant.id, chat.conversation_id, ONE)
    first = await desk.take_over(*ids, version=seen)
    assert await desk.take_over(*ids, version=seen) == first
    said = await desk.say(*ids, "Hello", version=first.version, client_id="press-0001")
    assert await desk.say(*ids, "Hello", version=first.version, client_id="press-0001") == said
    assert await world.messages(chat) == [("reply", "delivered")]


# --- Results that arrive around a take-over


async def lose_the_reply(world: World) -> None:
    """The TMS saves the booking, but we cannot see it for a while."""
    world.tms.faults.next("write", Fault.DROP_AFTER)
    world.tms.faults.next("read", None, *[Fault.ERROR_BEFORE] * 40)


async def let_the_worker_finish(world: World, fake_clock: FakeClock) -> None:
    world.tms.faults = FaultPlan()
    leader = await world.lead()
    for _ in range(5):
        fake_clock.advance(300)
        await world.services._writes(leader)


async def test_a_booking_that_lands_after_the_take_over_waits_for_that_person(
    world: World, fake_clock: FakeClock
) -> None:
    chat = await world.open_chat(await world.tenant(Source.DEMO))
    await say(world, chat, "kal shaam")
    await lose_the_reply(world)
    await say(world, chat, "haan")
    assert (await take(world, chat)).state == "WRITING"
    assert await refusal(give_back(world, chat)) == "write_running"
    assert await refusal(offer(world, chat, world.slot(2))) == "write_running"
    said = await world.messages(chat)
    await let_the_worker_finish(world, fake_clock)
    row = await world.chat_row(chat)
    assert (row.state, row.unresolved_reason) == ("NEEDS_HUMAN", "done_after_takeover")
    assert (row.owner, row.outcome) == ("HUMAN", "reattempt")
    assert await world.messages(chat) == said, "the automation said nothing more"
    assert world.traffic(chat.awb).count("reattempt") == 1
    assert (await give_back(world, chat)).state == "RESOLVED"


async def test_an_own_uncertain_write_is_told_when_it_is_proven(
    world: World, chat: Chat, fake_clock: FakeClock
) -> None:
    offered = await offer(world, chat, world.slot())
    await say(world, chat, "haan")
    await lose_the_reply(world)
    done = await confirm(world, chat, offered)
    assert (done.ending, done.standing.state) == ("UNRESOLVED", "WRITING")
    assert ("outcome", "delivered") not in await world.messages(chat), "no success before proof"
    await let_the_worker_finish(world, fake_clock)
    assert (await world.messages(chat))[-1] == ("outcome", "delivered")
    assert (await world.chat_row(chat)).state == "RESOLVED"
    assert world.traffic(chat.awb).count("reattempt") == 1


async def test_a_change_that_the_tms_refuses_comes_back_to_the_person(
    world: World, chat: Chat, monkeypatch: pytest.MonkeyPatch
) -> None:
    offered = await offer(world, chat, ADDRESS)
    await say(world, chat, "yes")
    monkeypatch.setattr("fake_tms.app.SERVICEABLE", frozenset())
    done = await confirm(world, chat, offered)
    assert (done.ending, done.standing.state) == ("FAILED", "NEEDS_HUMAN")
    assert (await world.chat_row(chat)).unresolved_reason == "not_done"


async def test_a_customer_who_opted_out_at_the_tms_ends_the_chat(world: World, chat: Chat) -> None:
    offered = await offer(world, chat, world.slot())
    await say(world, chat, "haan")
    world.tms.tenants["fake-key"].shipments[chat.awb].opted_out = True
    done = await confirm(world, chat, offered)
    assert (done.ending, done.standing.state) == ("CANCELLED", "OPTED_OUT")
    assert ("outcome", "delivered") not in await world.messages(chat)


async def test_stop_beats_an_agreed_offer(world: World, chat: Chat) -> None:
    offered = await offer(world, chat, world.slot())
    await say(world, chat, "haan")
    assert len(await say(world, chat, "STOP")) == 1
    assert await refusal(confirm(world, chat, offered)) == "suppressed"
    assert "reattempt" not in world.traffic(chat.awb)


async def test_a_message_after_the_result_calls_the_person_again(world: World, chat: Chat) -> None:
    offered = await offer(world, chat, world.slot())
    await say(world, chat, "haan")
    await confirm(world, chat, offered)
    await say(world, chat, "thank you")
    assert (await world.chat_row(chat)).state == "RESOLVED"
    await say(world, chat, "parso kar do")
    row = await world.chat_row(chat)
    assert (row.state, row.unresolved_reason) == ("NEEDS_HUMAN", "new_message")


# --- Pause, and the switch for the model


async def switch(world: World, chat: Chat, **values: Any) -> None:
    async with world.engine.begin() as connection:
        await connection.execute(update(Tenant).where(Tenant.id == chat.tenant.id).values(**values))


async def test_a_message_during_a_pause_reaches_the_desk(world: World) -> None:
    chat = await world.open_chat(await world.tenant())
    await say(world, chat, "kal shaam")
    await switch(world, chat, mode="paused")
    assert await say(world, chat, "haan") == []
    row = await world.chat_row(chat)
    assert (row.state, row.unresolved_reason) == ("NEEDS_HUMAN", "paused")
    await switch(world, chat, mode="autonomous")
    assert await say(world, chat, "haan"), "answered again"
    assert await world.count(Outbox) == 0, "but the offer from before the pause is gone"
    assert "?" in (await say(world, chat, "kal shaam"))[0]


async def test_a_person_still_works_during_a_pause(world: World, chat: Chat) -> None:
    await switch(world, chat, mode="paused")
    offered = await offer(world, chat, world.slot())
    await say(world, chat, "haan")
    assert (await confirm(world, chat, offered)).ending == "SUCCEEDED"


async def skip_reason(world: World, chat: Chat) -> str | None:
    async with world.engine.connect() as connection:
        found: str | None = await connection.scalar(
            select(Message.classifier_skip_reason)
            .where(Message.conversation_id == chat.conversation_id, Message.sender == "customer")
            .order_by(Message.seq.desc())
            .limit(1)
        )
        return found


async def test_a_visitor_can_switch_the_model_off_and_not_use_it_up(world: World) -> None:
    world.services.agent._store._ai_enabled = True
    chat = await world.open_chat(await world.tenant(Source.DEMO))
    odd = "jaisa aapko theek lage waisa"
    await say(world, chat, odd)
    assert await skip_reason(world, chat) is None, "a model may see the masked copy"
    await switch(world, chat, ai_enabled=False)
    await say(world, chat, odd)
    assert await skip_reason(world, chat) == "ai_off"
    await switch(world, chat, ai_enabled=True)
    async with world.engine.begin() as connection:
        await connection.execute(
            update(Conversation)
            .where(Conversation.id == chat.conversation_id)
            .values(state="COLLECTING", unresolved_reason=None, unclear_turns=0)
        )
        await connection.execute(
            insert(TurnUsage),
            [
                {
                    "tenant_id": chat.tenant.id,
                    "conversation_id": chat.conversation_id,
                    "turn": 1,
                    "understood_by": "ai",
                    "provider": "gemini",
                    "latency_ms": 1,
                    "at": world.clock.now(),
                }
            ]
            * 20,
        )
    await say(world, chat, odd)
    assert await skip_reason(world, chat) == "demo_limit"


async def test_all_demos_together_leave_some_of_the_model_quota(
    world: World, fake_clock: FakeClock
) -> None:
    world.services.agent._store._ai_enabled = True
    greedy = await world.open_chat(await world.tenant(Source.DEMO))
    used = {
        "tenant_id": greedy.tenant.id,
        "conversation_id": greedy.conversation_id,
        "turn": 1,
        "understood_by": "ai",
        "provider": "gemini",
        "latency_ms": 1,
        "at": world.clock.now(),
    }
    async with world.engine.begin() as connection:
        await connection.execute(insert(TurnUsage), [used] * 100)
    other = await world.open_chat(await world.tenant(Source.DEMO, key="second-demo"))
    ours = await world.open_chat(await world.tenant(key="another-key"))
    odd = "jaisa aapko theek lage waisa"
    await say(world, other, odd)
    assert await skip_reason(world, other) == "demo_limit"
    await say(world, ours, odd)
    assert await skip_reason(world, ours) is None
    fake_clock.advance(86400)
    new = await world.open_chat(await world.tenant(Source.DEMO, key="third-demo"))
    await say(world, new, odd)
    assert await skip_reason(world, new) is None, "a new day"
