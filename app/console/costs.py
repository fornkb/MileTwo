"""What a rescue costs: counted from our own rows, priced with what the operator told us.

- The cost of all chats is divided by the rescued parcels, so failed chats count too.
- Chats and rescues belong to the failed attempts in the range. Another attempt adds neither.
- A price that nobody gave us is unknown and not zero, and then the total is unknown as well.
- What we are charged today is something else. It stands apart from the estimate.
- Everything is a Decimal and nothing is rounded here. Only the page rounds.
"""

from collections.abc import Collection, Sequence
from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Final, Literal

from pydantic import BaseModel
from sqlalchemy import (
    Integer,
    Select,
    String,
    Uuid,
    any_,
    case,
    distinct,
    func,
    literal,
    null,
    or_,
    select,
    union_all,
)
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.ext.asyncio import AsyncConnection

from app.config import CostAssumptions
from app.console.metrics import Metric, Parcel
from app.db.models import Conversation, Event, Message, TurnUsage

NEEDS_A_REASON: Final = Decimal(10)  # ₹ for each rescue
_MILLION: Final = Decimal(1_000_000)
_ZERO: Final = Decimal(0)
# The provider turned these calls away before it read anything.
_NOT_ANSWERED: Final = ("quota", "rejected")

STAND_IN: Final = "A rescue is a stand-in. It is not a delivered parcel."
_CHARGES: Final = (
    "Our web chat has no fee for messages and we use only the free AI quotas, so both cost ₹0 "
    "today. The time of our staff is not free, and nobody bills it here."
)


@dataclass(frozen=True, slots=True)
class Usage:
    """What was used in all chats of the parcels."""

    openers: int = 0
    reminders: int = 0
    replies: int = 0
    staff_chats: int = 0
    models: tuple["ModelUsage", ...] = ()


class ModelUsage(BaseModel):
    provider: str
    model: str
    calls: int
    input_tokens: int
    output_tokens: int
    calls_without_tokens: int  # they may have cost something, but nobody told us how much


class Measured(BaseModel):
    """Messages count when our chat delivered them. Those of customers do not count."""

    openers: int
    reminders: int
    replies: int  # also results, acknowledgements and what a person wrote
    staff_chats: int  # chats that a person took over
    models: list[ModelUsage]


class Charges(BaseModel):
    """What we really pay for messages and models."""

    messaging: Decimal = _ZERO
    models: Decimal = _ZERO
    note: str = _CHARGES


class Part(BaseModel):
    key: Literal["messaging", "models", "staff"]
    amount: Decimal | None  # in ₹. None: unknown
    unknown: list[str]


class CostDetail(BaseModel):
    contacted: int
    rescued: int
    measured: Measured
    actual: Charges
    parts: list[Part]  # the estimate
    allowance_used: Decimal | None
    total: Decimal | None
    per_rescue: Decimal | None  # None: unknown, or nothing is rescued
    unknown: list[str]
    assumptions: CostAssumptions | None
    note: str = STAND_IN


# --- Reading


async def read_usage(connection: AsyncConnection, parcels: Collection[Parcel]) -> Usage:
    """All chats about the failed attempts of these parcels in the range, not only the latest."""
    ids = [case_id for parcel in parcels for case_id in parcel.range_case_ids]
    if not ids:
        return Usage()
    rows = (await connection.execute(_query(ids))).all()
    counts = {row.what: row.calls for row in rows if row.provider is None}
    models = sorted(
        (
            ModelUsage(
                provider=row.provider,
                model=row.model or "unknown",
                calls=row.calls,
                input_tokens=row.input_tokens,
                output_tokens=row.output_tokens,
                calls_without_tokens=row.calls_without_tokens,
            )
            for row in rows
            if row.provider is not None
        ),
        key=lambda used: (used.provider, used.model),
    )
    return Usage(
        openers=counts.get("opener", 0),
        reminders=counts.get("reminder", 0),
        replies=counts.get("reply", 0),
        staff_chats=counts.get("staff", 0),
        models=tuple(models),
    )


def _query(ids: Sequence[Any]) -> Select[Any]:
    chats = (
        select(Conversation.id)
        .where(Conversation.case_id == any_(literal(ids, ARRAY(Uuid()))))
        .cte("chats")
        .prefix_with("MATERIALIZED")
    )
    no_model = (
        null().cast(String).label("provider"),
        null().cast(String).label("model"),
        literal(0, Integer).label("input_tokens"),
        literal(0, Integer).label("output_tokens"),
        literal(0, Integer).label("calls_without_tokens"),
    )
    kind = case((Message.kind.in_(("opener", "reminder")), Message.kind), else_="reply")
    sent = (
        select(kind.label("what"), func.count().label("calls"), *no_model)
        .join(chats, chats.c.id == Message.conversation_id)
        .where(Message.sender != "customer", Message.delivery_state == "delivered")
        .group_by(kind)
    )
    staff = (
        select(
            literal("staff", String).label("what"),
            func.count(distinct(Event.conversation_id)).label("calls"),
            *no_model,
        )
        .join(chats, chats.c.id == Event.conversation_id)
        .where(Event.type == "taken_over")
    )
    no_tokens = or_(TurnUsage.input_tokens.is_(None), TurnUsage.output_tokens.is_(None))
    turned_away = func.coalesce(TurnUsage.error_category.in_(_NOT_ANSWERED), False)
    models = (
        select(
            literal("model", String).label("what"),
            func.count().label("calls"),
            TurnUsage.provider,
            TurnUsage.model,
            func.coalesce(func.sum(TurnUsage.input_tokens).filter(~no_tokens), 0),
            func.coalesce(func.sum(TurnUsage.output_tokens).filter(~no_tokens), 0),
            func.count().filter(no_tokens, ~turned_away),
        )
        .join(chats, chats.c.id == TurnUsage.conversation_id)
        .where(TurnUsage.provider.is_not(None))
        .group_by(TurnUsage.provider, TurnUsage.model)
    )
    return select(union_all(sent, staff, models).subquery())


# --- Pricing


def price(
    parcels: Collection[Parcel], usage: Usage, assumptions: CostAssumptions | None
) -> CostDetail:
    given = assumptions or CostAssumptions()
    messaging, allowance_used = _messaging(usage, given)
    parts = [messaging, _models(usage, given), _staff(usage, given)]
    amounts = [part.amount for part in parts if part.amount is not None]
    total = sum(amounts, _ZERO) if len(amounts) == len(parts) else None
    rescued = sum(parcel.rescued for parcel in parcels)
    return CostDetail(
        contacted=sum(parcel.contacted_at is not None for parcel in parcels),
        rescued=rescued,
        measured=Measured(
            openers=usage.openers,
            reminders=usage.reminders,
            replies=usage.replies,
            staff_chats=usage.staff_chats,
            models=list(usage.models),
        ),
        actual=Charges(),
        parts=parts,
        allowance_used=allowance_used,
        total=total,
        per_rescue=total / rescued if total is not None and rescued else None,
        unknown=[each for part in parts for each in part.unknown],
        assumptions=assumptions,
    )


def _messaging(usage: Usage, given: CostAssumptions) -> tuple[Part, Decimal | None]:
    """The part, and how much of the free allowance it used up."""
    kinds = (
        ("an opener", usage.openers, given.openers, given.inr_per_opener),
        ("a reminder", usage.reminders, given.reminders, given.inr_per_reminder),
        ("a reply", usage.replies, given.replies, given.inr_per_reply),
    )
    cost, unknown = _ZERO, []
    for name, counted, assumed, rate in kinds:
        count = counted if assumed is None else assumed
        if count and rate is None:
            unknown.append(f"the price of {name}")
        elif rate is not None:
            cost += count * rate
    if (cost or unknown) and given.allowance_left_inr is None:
        unknown.append("the free allowance that is left for messages")
    if unknown:
        return Part(key="messaging", amount=None, unknown=unknown), None
    # One allowance for all kinds together, so it is taken off the sum and only once.
    free = min(cost, given.allowance_left_inr or _ZERO)
    return Part(key="messaging", amount=cost - free, unknown=[]), free


def _models(usage: Usage, given: CostAssumptions) -> Part:
    prices = {each.model: each for each in given.model_prices}
    cost, unknown = _ZERO, []
    for used in usage.models:
        silent = used.calls_without_tokens
        if not (used.input_tokens or used.output_tokens or silent):
            continue
        tokens_in, tokens_out = used.input_tokens, used.output_tokens
        if silent:
            each_in = given.input_tokens_if_not_reported
            each_out = given.output_tokens_if_not_reported
            if each_in is None or each_out is None:
                unknown.append(f"the tokens of {silent} calls to {used.model}")
            else:
                tokens_in += silent * each_in
                tokens_out += silent * each_out
        rate = prices.get(used.model)
        if rate is None:
            unknown.append(f"the price of {used.model}")
        else:
            cost += tokens_in * rate.input_per_million + tokens_out * rate.output_per_million
    if cost and given.inr_per_unit is None:
        unknown.append(f"the rate from {given.currency} to ₹")
    amount = None if unknown else cost / _MILLION * (given.inr_per_unit or _ZERO)
    return Part(key="models", amount=amount, unknown=unknown)


def _staff(usage: Usage, given: CostAssumptions) -> Part:
    minutes, rate = given.staff_minutes_per_chat, given.staff_inr_per_minute
    if not usage.staff_chats:
        return Part(key="staff", amount=_ZERO, unknown=[])
    if minutes is None or rate is None:
        names = (("the minutes of staff for a chat", minutes), ("the price of a minute", rate))
        unknown = [name for name, value in names if value is None]
        return Part(key="staff", amount=None, unknown=unknown)
    return Part(key="staff", amount=usage.staff_chats * minutes * rate, unknown=[])


# --- One line for the page


def cost_metric(detail: CostDetail) -> Metric:
    """The counts are rescued and contacted parcels. The cost of all chats is in the value."""
    known = detail.per_rescue is not None
    return Metric(
        value=None if detail.per_rescue is None else float(detail.per_rescue),
        numerator=detail.rescued,
        denominator=detail.contacted,
        unit="INR",
        label="Estimated cost for each rescue"
        if known
        else ("Unavailable" if detail.rescued else "N/A"),
        note=_note(detail),
        available=known or not detail.rescued,
    )


def _note(detail: CostDetail) -> str:
    if not detail.rescued:
        return "Nothing is rescued in these days, so there is nothing to divide by."
    if detail.per_rescue is None:
        return (
            f"We do not know {_listed(detail.unknown)}. Messages and AI cost us ₹0 today, but "
            "the time of staff is not free. Above ₹10 it needs a reason."
        )
    given = detail.assumptions
    parts = ["An estimate for WhatsApp, paid AI and staff over all chats. No bill."]
    if given is not None and given.source is not None and given.as_of is not None:
        day = f"{given.as_of.day} {given.as_of:%b %Y}"
        parts.append(f"Prices: {given.source.rstrip('.')}, {day}.")
    if given is not None and {given.openers, given.reminders, given.replies} != {None}:
        parts.append("The number of messages is assumed and not counted.")
    parts.append(STAND_IN)
    if detail.per_rescue > NEEDS_A_REASON:
        parts.append("This is above ₹10, so it needs a reason.")
    return " ".join(parts)


def _listed(names: Sequence[str]) -> str:
    *others, last = names
    return f"{', '.join(others)} and {last}" if others else last
