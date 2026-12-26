"""What a rescue costs, against small sets that were counted by hand. All prices are made up."""

import json
from collections.abc import AsyncIterator
from datetime import date
from decimal import Decimal
from typing import Any

import pytest
from sqlalchemy import insert, update
from sqlalchemy.engine import URL

from app.config import CostAssumptions
from app.console.costs import CostDetail, ModelUsage, Usage, cost_metric, price, read_usage
from app.console.metrics import Metric, Parcel, read_parcels
from app.core.locks import lock_conversation
from app.core.messages import add_message
from app.core.rules import AddressChange, Return
from app.core.tenants import Source
from app.db.engine import short_transaction
from app.db.models import Event, Outbox, TurnUsage
from app.tms.types import Action
from tests.conftest import FakeClock
from tests.desk_world import DeskWorld
from tests.test_console_metrics import booked, failed_again, parcel, say, staff_of, talked
from tests.world import Chat, World

SOURCE = {"source": "Made-up test prices", "as_of": "2026-12-01"}
MESSAGES = {"inr_per_opener": "0.115", "inr_per_reminder": "0.115", "inr_per_reply": "0.115"}
STAFF = {"staff_minutes_per_chat": "3", "staff_inr_per_minute": "2.5"}
MODELS = {
    "model_prices": [{"model": "model-a", "input_per_million": "2", "output_per_million": "10"}],
    "currency": "USD",
    "inr_per_unit": "50",
}


def assumed(**values: Any) -> CostAssumptions:
    return CostAssumptions.model_validate_json(json.dumps({**SOURCE, **values}))


def rescues(count: int, failures: int = 0) -> list[Parcel]:
    return [parcel(5, rearranged=True, final_at=9) for _ in range(count)] + [
        parcel(5) for _ in range(failures)
    ]


def calls(model: str = "model-a", *, silent: int = 0, tokens: int = 1000) -> ModelUsage:
    return ModelUsage(
        provider="made-up",
        model=model,
        calls=1 + silent,
        input_tokens=tokens,
        output_tokens=tokens,
        calls_without_tokens=silent,
    )


def amounts(detail: CostDetail) -> dict[str, Decimal | None]:
    return {part.key: part.amount for part in detail.parts}


# --- Pricing


def test_the_example_of_the_phase_exactly() -> None:
    usage = Usage(openers=2000, reminders=800, replies=2600)
    detail = price(rescues(800, 1200), usage, assumed(**MESSAGES, allowance_left_inr="0"))
    assert detail.total == Decimal(621)
    assert detail.per_rescue == Decimal("0.77625")
    metric = cost_metric(detail)
    assert (metric.value, metric.numerator, metric.denominator) == (0.77625, 800, 2000)
    assert metric.available


def test_json_numbers_are_as_exact_as_text() -> None:
    given = assumed(inr_per_opener=0.115, allowance_left_inr=0)
    assert price(rescues(1), Usage(openers=2000), given).total == Decimal(230)


@pytest.mark.parametrize(
    ("left", "total"), [("0", "621"), ("21", "600"), ("621", "0"), ("9999", "0")]
)
def test_the_allowance_is_shared_and_never_goes_below_zero(left: str, total: str) -> None:
    usage = Usage(openers=2000, reminders=800, replies=2600, staff_chats=2)
    detail = price(rescues(1), usage, assumed(**MESSAGES, **STAFF, allowance_left_inr=left))
    assert amounts(detail)["messaging"] == Decimal(total)
    assert detail.allowance_used == 621 - Decimal(total)
    assert amounts(detail)["staff"] == 15, "the allowance pays for messages only"


def test_nothing_is_known_without_assumptions() -> None:
    usage = Usage(openers=2, reminders=1, replies=3, staff_chats=1, models=(calls(silent=2),))
    detail = price(rescues(1), usage, None)
    assert amounts(detail) == {"messaging": None, "models": None, "staff": None}
    assert (detail.total, detail.per_rescue, detail.assumptions) == (None, None, None)
    assert detail.unknown == [
        "the price of an opener",
        "the price of a reminder",
        "the price of a reply",
        "the free allowance that is left for messages",
        "the tokens of 2 calls to model-a",
        "the price of model-a",
        "the minutes of staff for a chat",
        "the price of a minute",
    ]
    metric = cost_metric(detail)
    assert (metric.value, metric.available, metric.label) == (None, False, "Unavailable")
    assert metric.note is not None
    assert all(name in metric.note for name in detail.unknown)
    assert detail.actual.messaging == detail.actual.models == 0
    assert "staff is not free" in detail.actual.note


@pytest.mark.parametrize(
    ("missing", "part", "named"),
    [
        ("inr_per_reply", "messaging", "the price of a reply"),
        ("allowance_left_inr", "messaging", "the free allowance that is left for messages"),
        ("model_prices", "models", "the price of model-a"),
        ("inr_per_unit", "models", "the rate from USD to ₹"),
        ("staff_inr_per_minute", "staff", "the price of a minute"),
    ],
)
def test_one_missing_price_makes_the_total_unknown(missing: str, part: str, named: str) -> None:
    values = {**MESSAGES, **STAFF, **MODELS, "allowance_left_inr": "0"}
    del values[missing]
    usage = Usage(openers=1, replies=1, staff_chats=1, models=(calls(),))
    detail = price(rescues(1), usage, assumed(**values))
    assert [key for key, amount in amounts(detail).items() if amount is None] == [part]
    assert (detail.total, detail.unknown) == (None, [named])
    assert named in str(cost_metric(detail).note)


def test_what_was_not_used_needs_no_price() -> None:
    detail = price(rescues(1), Usage(), None)
    assert detail.total == 0
    assert detail.unknown == []


def test_a_call_without_tokens_is_not_free() -> None:
    usage = Usage(models=(calls(silent=2),))
    assert price(rescues(1), usage, assumed(**MODELS)).total is None
    given = assumed(**MODELS, input_tokens_if_not_reported=500, output_tokens_if_not_reported=100)
    # (2000 x 2 + 1200 x 10) / 1,000,000 x 50
    assert price(rescues(1), usage, given).total == Decimal("0.8")


def test_assumed_counts_replace_the_counted_ones() -> None:
    given = assumed(**MESSAGES, allowance_left_inr="0", openers=100, reminders=0)
    detail = price(rescues(1), Usage(openers=1, reminders=5, replies=10), given)
    assert detail.total == Decimal("12.65")
    assert detail.measured.openers == 1, "what we counted stays visible"
    assert "assumed and not counted" in str(cost_metric(detail).note)


@pytest.mark.parametrize(("rate", "flagged"), [("10", False), ("10.01", True)])
def test_above_ten_rupees_it_needs_a_reason(rate: str, flagged: bool) -> None:
    given = assumed(inr_per_opener=rate, allowance_left_inr="0")
    note = str(cost_metric(price(rescues(1), Usage(openers=1), given)).note)
    assert ("needs a reason" in note) is flagged
    assert "Made-up test prices, 1 Dec 2026." in note
    assert "not a delivered parcel" in note


@pytest.mark.parametrize("given", [None, assumed(**MESSAGES, allowance_left_inr="0")])
def test_without_a_rescue_there_is_nothing_to_divide_by(given: CostAssumptions | None) -> None:
    detail = price([parcel(5), parcel()], Usage(openers=1), given)
    metric: Metric = cost_metric(detail)
    assert detail.per_rescue is None
    assert (metric.value, metric.label, metric.available) == (None, "N/A", True)
    assert (metric.numerator, metric.denominator) == (0, 1)


# --- Reading


async def used(world: World, chat: Chat, tokens: tuple[int, int] | None, error: str | None) -> None:
    given, answered = tokens or (None, None)
    async with world.engine.begin() as connection:
        await connection.execute(
            insert(TurnUsage).values(
                tenant_id=chat.tenant.id,
                conversation_id=chat.conversation_id,
                turn=1,
                understood_by="ai",
                provider="made-up",
                model="model-a",
                input_tokens=given,
                output_tokens=answered,
                latency_ms=5,
                error_category=error,
                at=world.clock.now(),
            )
        )


async def taken_over(world: World, chat: Chat) -> None:
    async with world.engine.begin() as connection:
        await connection.execute(
            insert(Event).values(
                tenant_id=chat.tenant.id,
                shipment_id=chat.shipment_id,
                conversation_id=chat.conversation_id,
                actor="operator:agent-one",
                type="taken_over",
                data={},
                at=world.clock.now(),
            )
        )


async def not_sent(world: World, chat: Chat, state: str) -> None:
    async with short_transaction(world.engine) as connection:
        locked = await lock_conversation(connection, chat.tenant.id, chat.conversation_id)
        await add_message(
            connection,
            world.keyring,
            locked,
            sender="ai",
            kind="reply",
            text="hello",
            display_text="hello",
            delivery_state=state,
            now=world.clock.now(),
        )


async def settled(world: World, chat: Chat, payload: Any, action: Action, state: str) -> None:
    """The stored end of a write, without the TMS."""
    write = await world.enqueue(chat, payload, action)
    values: dict[str, Any] = {"state": state, "verified_at": world.clock.now()}
    if state == "UNCERTAIN":
        values = {"state": state, "ever_uncertain": True}
    async with world.engine.begin() as connection:
        await connection.execute(update(Outbox).where(Outbox.id == write).values(**values))


async def test_the_cost_of_a_small_day_counted_by_hand(world: World, fake_clock: FakeClock) -> None:
    # parcel              rescued  openers  reminders  replies                 staff
    # booked              yes      1                   2 (offer, result)
    # returned            no       1                   1
    # result unknown      no       1                   1
    # failed chat         no       1        1          1 (2 more never sent)   1, taken twice
    # two attempts        once     2                   2
    # never contacted     no
    # total 6             2        6        1          7                       1
    tenant = await world.tenant()
    first = await talked(world, tenant)
    await world.outcome(await booked(world, first))

    back = await talked(world, tenant)
    await settled(world, back, Return(reason="CUSTOMER REFUSED"), Action.RTO, "SUCCEEDED")
    unknown = await talked(world, tenant)
    await settled(world, unknown, world.slot(), Action.REATTEMPT, "UNCERTAIN")

    failed = await talked(world, tenant)
    await say(world, failed, "ai", "reminder")
    await say(world, failed, "ai", "handover")
    for state in ("queued", "cancelled"):
        await not_sent(world, failed, state)
    for _ in range(2):
        await taken_over(world, failed)
    await used(world, failed, (1000, 200), None)
    await used(world, failed, (500, 100), "bad_reply")
    await used(world, failed, None, "timeout")
    await used(world, failed, None, "quota")  # turned away, so it cost nothing

    twice = await talked(world, tenant)
    await booked(world, twice)
    await world.open_chat(tenant)
    other = await world.tenant(Source.DEMO, key="demo-key")  # somebody else's numbers
    await used(world, await talked(world, other), (9999, 9999), None)

    fake_clock.advance(86400)
    again = await failed_again(world, twice, fake_clock.now())
    await say(world, again, "ai", "opener")
    fix = AddressChange(
        line1="2 Synthetic Road", landmark="Test Gate", city="Testville", pincode="999001"
    )
    await settled(world, again, fix, Action.ADDRESS, "SUCCEEDED")

    async with short_transaction(world.engine) as connection:
        parcels = await read_parcels(
            connection, staff_of(tenant), None, date(2026, 12, 22), date(2026, 12, 23)
        )
        usage = await read_usage(connection, parcels)
        assert await read_usage(connection, []) == Usage()
    assert usage == Usage(
        openers=6,
        reminders=1,
        replies=7,
        staff_chats=1,
        models=(
            ModelUsage(
                provider="made-up",
                model="model-a",
                calls=4,
                input_tokens=1500,
                output_tokens=300,
                calls_without_tokens=1,
            ),
        ),
    )
    given = assumed(
        **MESSAGES,
        **STAFF,
        **MODELS,
        allowance_left_inr="0.61",
        input_tokens_if_not_reported=1000,
        output_tokens_if_not_reported=100,
    )
    detail = price(parcels, usage, given)
    # 14 x 0.115 - 0.61, (2500 x 2 + 400 x 10) / 1,000,000 x 50, 1 x 3 x 2.5
    assert amounts(detail) == {
        "messaging": Decimal(1),
        "models": Decimal("0.45"),
        "staff": Decimal("7.5"),
    }
    assert (detail.contacted, detail.rescued) == (5, 2)
    assert detail.per_rescue == Decimal("4.475")


async def test_another_attempt_adds_its_cost_and_its_rescue_only_to_its_own_day(
    world: World, fake_clock: FakeClock
) -> None:
    async def day(first: int, last: int) -> tuple[int, int, int, int]:
        async with short_transaction(world.engine) as connection:
            parcels = await read_parcels(
                connection, staff_of(tenant), None, date(2026, 12, first), date(2026, 12, last)
            )
            usage = await read_usage(connection, parcels)
        detail = price(parcels, usage, None)
        tokens = sum(model.input_tokens for model in usage.models)
        return detail.rescued, usage.openers, usage.staff_chats, tokens

    tenant = await world.tenant()
    chat = await talked(world, tenant)
    await booked(world, chat)
    await used(world, chat, (1000, 200), None)
    before = await day(22, 22)
    assert before == (1, 1, 0, 1000)

    fake_clock.advance(86400)
    again = await failed_again(world, chat, fake_clock.now())
    await say(world, again, "ai", "opener")
    await used(world, again, (30, 5), None)
    await taken_over(world, again)
    assert await day(22, 22) == before, "a later attempt"
    assert await day(23, 23) == (0, 1, 1, 30), "and an earlier one"
    assert await day(22, 23) == (0, 2, 1, 1030), "all chats, and the latest attempt decides"


# --- Over HTTP


@pytest.fixture
async def desk(database: URL) -> AsyncIterator[DeskWorld]:
    async with DeskWorld.running(database, cost_assumptions=assumed(**MESSAGES)) as world:
        yield world


async def test_the_reply_holds_the_parts_and_where_the_prices_come_from(desk: DeskWorld) -> None:
    reply = await (await desk.staff()).get("/api/desk/metrics")
    assert reply.status == 200, reply.body
    assert reply.body["metrics"]["cost"]["label"] == "N/A"
    detail = reply.body["cost_detail"]
    assert detail["assumptions"]["source"] == SOURCE["source"]
    assert detail["assumptions"]["as_of"] == SOURCE["as_of"]
    assert detail["assumptions"]["inr_per_opener"] == "0.115", "money is exact text"
    assert [part["key"] for part in detail["parts"]] == ["messaging", "models", "staff"]
    assert detail["actual"]["messaging"] == "0"
    assert "not a delivered parcel" in detail["note"]
