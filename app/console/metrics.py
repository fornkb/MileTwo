"""The numbers of the desk: what became of the deliveries that failed in a range of days.

One read collects one row per parcel, and plain functions count the rows. The rules:

- A parcel counts once, with its latest failed attempt inside the range. A newer attempt
  outside the range belongs to another cohort.
- Success needs evidence. A write counts only when the TMS showed it to us (SUCCEEDED).
- What we do not know is not zero. It is missing, and the missing ones are counted.
- A rearranged delivery is not a delivery. The TMS never told us about one, so the number of
  deliveries stays unavailable.
"""

from collections.abc import Callable, Collection, Iterable, Sequence
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from statistics import median
from typing import Any, Literal, get_args
from uuid import UUID

from pydantic import BaseModel
from sqlalchemy import Select, and_, exists, func, not_, or_, select, true
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.ext.asyncio import AsyncConnection
from sqlalchemy.orm import aliased

from app.clock import IST
from app.console.proof import Proof, Subject, read_proofs
from app.console.scope import Scope, visible
from app.core.tenants import Source
from app.crypto import Keyring
from app.db.models import (
    CLOSED_CONVERSATION_STATES,
    UNSETTLED_STATES,
    Case,
    Conversation,
    Event,
    Message,
    OptOut,
    Outbox,
    Shipment,
    Tenant,
)
from app.ingest.cases import FIRST_CONTACT_TARGET
from app.jobs.quiet import QuietHours
from app.outbox.enqueue import FINAL_ACTIONS
from app.safety.suppression import covers_shipment, suppressed_among
from app.tms.types import Action

MAX_PARCELS = 20_000
MAX_DRAWN = 100  # small bills of one place. The count beside them is always complete
_RESCUES = (Action.REATTEMPT, Action.ADDRESS, Action.PAYMENT_MODE)


Place = Literal["rearranged", "returned", "stopped", "person", "talking", "none", "closed"]


class TooManyParcels(Exception):
    """Counting only a part would show wrong numbers."""


@dataclass(frozen=True, slots=True)
class Parcel:
    """The latest failed attempt of one parcel in the range, and what became of it."""

    shipment_id: UUID
    source: str
    reason: str
    language: str | None
    failed_at: datetime
    seen_at: datetime
    state: str | None = None  # of the chat. None: there is none
    owner: str | None = None
    closed_by_newer: bool = False  # the chat ended because the parcel failed again
    contacted_at: datetime | None = None
    replied: bool = False
    disputed: bool = False  # the customer says that nobody came
    closed_at: datetime | None = None  # when a polite goodbye ended the chat
    opted_out_at: datetime | None = None
    rearranged: bool = False  # a verified new attempt, address or prepaid switch
    final_at: datetime | None = None  # the verified booking or return
    written_at: datetime | None = None  # the last verified change of any kind
    unsettled: bool = False  # a write whose result we do not know
    returned: bool = False  # the parcel's last verified booking or return is a return
    case_id: UUID | None = None
    range_case_ids: Sequence[UUID] = ()  # every failed attempt in the range, this one too
    conversation_id: UUID | None = None
    awb: str = ""
    brand: str = ""
    city: str | None = None

    @property
    def place(self) -> Place:
        """Where the parcel stands. The first that fits, so each one stands exactly once."""
        closed = self.state in CLOSED_CONVERSATION_STATES
        if self.rescued:
            return "rearranged"
        if self.returned:
            return "returned"
        if self.opted_out_at is not None or self.state == "OPTED_OUT":
            return "stopped"
        if self.with_a_person:
            return "person"
        if self.contacted_at is None:
            return "none"
        return "closed" if closed or self.resolved else "talking"

    @property
    def with_a_person(self) -> bool:
        return self.state == "NEEDS_HUMAN" or (
            self.owner == "HUMAN" and self.state not in CLOSED_CONVERSATION_STATES
        )

    @property
    def rescued(self) -> bool:
        return self.contacted_at is not None and self.rearranged and not self.returned

    @property
    def resolved(self) -> bool:
        opted_out = self.opted_out_at is not None  # then nobody may write to them any more
        if self.unsettled or (self.with_a_person and not opted_out):
            return False
        return (
            self.written_at is not None
            or opted_out
            or self.state == "OPTED_OUT"
            or (self.state == "CLOSED" and not self.closed_by_newer)
        )

    @property
    def resolved_at(self) -> datetime | None:
        """None also when it is resolved but nobody recorded when."""
        if not self.resolved:
            return None
        if self.final_at is not None:
            return self.final_at
        if self.opted_out_at is not None or self.state == "OPTED_OUT":
            # A STOP from before this failure says nothing about how long this one took.
            known = self.opted_out_at is not None and self.opted_out_at >= self.seen_at
            return self.opted_out_at if known else None
        if self.state == "CLOSED" and not self.closed_by_newer:
            return self.closed_at
        return self.written_at


class Metric(BaseModel):
    """`available` False: we do not measure this. A null value with True: nothing to count."""

    value: float | None
    numerator: int | None = None
    denominator: int | None = None
    unit: str
    label: str
    note: str | None = None
    available: bool = True
    counts: dict[str, int] | None = None


class Breakdown(BaseModel):
    key: str
    shipments: int
    contacted: Metric
    replied: Metric
    rescued: Metric


class SmallBill(BaseModel):
    case_id: UUID
    awb: str
    reason: str
    brand: str
    city: str | None
    proof: Proof


class PlaceCount(BaseModel):
    key: Place
    count: int
    parcels: list[SmallBill]  # the newest, at most MAX_DRAWN


class Metrics(BaseModel):
    shipments: Metric
    contacted: Metric
    replied: Metric
    disputed_attempts: Metric
    resolved: Metric
    rescued: Metric
    time_to_resolve: Metric
    contact_to_resolve: Metric
    time_to_write: Metric
    contact_sla: Metric
    delivered: Metric
    cost: Metric
    by_reason: list[Breakdown]
    by_language: list[Breakdown]


# --- Reading


async def read_parcels(
    connection: AsyncConnection,
    scope: Scope,
    sources: Collection[Source] | None,
    first_day: date,
    last_day: date,
) -> list[Parcel]:
    """Days are those of the failed attempt in India."""
    start = datetime.combine(first_day, time.min, tzinfo=IST)
    end = datetime.combine(last_day + timedelta(days=1), time.min, tzinfo=IST)
    rows = await connection.execute(_query(scope, sources, start, end).limit(MAX_PARCELS + 1))
    parcels = [Parcel(**row._mapping) for row in rows]
    if len(parcels) > MAX_PARCELS:
        raise TooManyParcels
    return parcels


async def read_places(
    connection: AsyncConnection, keyring: Keyring, parcels: Sequence[Parcel]
) -> list[PlaceCount]:
    """Every parcel once, from the same rows as the numbers, so both always agree."""
    groups: dict[Place, list[Parcel]] = {key: [] for key in get_args(Place)}
    for parcel in sorted(parcels, key=lambda each: each.failed_at, reverse=True):
        groups[parcel.place].append(parcel)
    drawn = [
        Subject(parcel.case_id, parcel.shipment_id, parcel.conversation_id)
        for group in groups.values()
        for parcel in group[:MAX_DRAWN]
        if parcel.case_id is not None
    ]
    proofs = await read_proofs(connection, keyring, drawn)
    return [
        PlaceCount(
            key=key,
            count=len(group),
            parcels=[
                SmallBill(
                    case_id=parcel.case_id,
                    awb=parcel.awb,
                    reason=parcel.reason,
                    brand=parcel.brand,
                    city=parcel.city,
                    proof=proofs[parcel.case_id],
                )
                for parcel in group[:MAX_DRAWN]
                if parcel.case_id is not None
            ],
        )
        for key, group in groups.items()
        if group
    ]


async def never_allowed(connection: AsyncConnection, parcels: Iterable[Parcel]) -> set[UUID]:
    """Parcels we did not contact because of a STOP, perhaps one for another parcel."""
    silent = [parcel.shipment_id for parcel in parcels if parcel.contacted_at is None]
    return await suppressed_among(connection, silent) if silent else set()


def _query(
    scope: Scope, sources: Collection[Source] | None, start: datetime, end: datetime
) -> Select[*tuple[Any, ...]]:
    # Not failures for us to recover: a second one the TMS has not proven, and one that
    # somebody else had already dealt with when we first saw it.
    unproven = or_(
        Case.status.in_(("awaiting_evidence", "closed")),
        and_(
            Case.status == "review",
            Shipment.active_case_id.is_distinct_from(Case.id),
            not_(exists().where(Conversation.case_id == Case.id)),
        ),
    )
    latest = (
        select(
            Case.id,
            Case.tenant_id,
            Case.shipment_id,
            Case.reason_code,
            Case.language,
            Case.attempted_at,
            Case.first_seen_at,
            Case.brand,
            Case.city,
            Shipment.awb,
        )
        .join(
            Shipment,
            and_(Shipment.id == Case.shipment_id, Shipment.tenant_id == Case.tenant_id),
        )
        .where(
            visible(scope, Case.tenant_id, sources),
            Case.attempted_at >= start,
            Case.attempted_at < end,
            not_(unproven),
        )
        .ext(distinct_on(Case.shipment_id))
        .order_by(
            Case.shipment_id,
            Case.attempted_at.desc(),
            Case.attempt_no.desc(),
            Case.first_seen_at.desc(),
            Case.id,
        )
        .cte("latest")
        .prefix_with("MATERIALIZED")
    )
    chat = (
        select(Conversation)
        .where(
            Conversation.tenant_id == latest.c.tenant_id,
            Conversation.shipment_id == latest.c.shipment_id,
            Conversation.case_id == latest.c.id,
        )
        .order_by(Conversation.created_at.desc())
        .limit(1)
        .lateral("chat")
    )
    opener = (
        select(Message.seq, Message.delivered_at)
        .where(
            Message.conversation_id == chat.c.id,
            Message.kind == "opener",
            Message.delivery_state == "delivered",
        )
        .limit(1)
        .lateral("opener")
    )
    proven = Outbox.state == "SUCCEEDED"
    writes = (
        select(
            func.coalesce(func.bool_or(proven & Outbox.action.in_(_RESCUES)), False).label(
                "rearranged"
            ),
            func.min(Outbox.verified_at)
            .filter(proven, Outbox.action.in_(FINAL_ACTIONS))
            .label("final_at"),
            func.max(Outbox.verified_at).filter(proven).label("written_at"),
            func.coalesce(
                func.bool_or(Outbox.state.in_((*UNSETTLED_STATES, "REVIEW"))), False
            ).label("unsettled"),
        )
        .where(Outbox.case_id == latest.c.id, Outbox.action != Action.OPT_OUT)
        .lateral("writes")
    )
    # Over all failures of the parcel, found through their cases because those are indexed.
    any_write, any_case = aliased(Outbox), aliased(Case)
    last_final = (
        select(any_write.action)
        .join(any_case, any_case.id == any_write.case_id)
        .where(
            any_case.tenant_id == latest.c.tenant_id,
            any_case.shipment_id == latest.c.shipment_id,
            any_write.state == "SUCCEEDED",
            any_write.action.in_(FINAL_ACTIONS),
        )
        .order_by(any_write.verified_at.desc())
        .limit(1)
        .scalar_subquery()
    )
    # What a parcel costs is counted over the same attempts (app/console/costs.py).
    in_range = aliased(Case)
    range_case_ids = (
        select(func.array_agg(in_range.id))
        .where(
            in_range.tenant_id == latest.c.tenant_id,
            in_range.shipment_id == latest.c.shipment_id,
            in_range.attempted_at >= start,
            in_range.attempted_at < end,
        )
        .scalar_subquery()
    )
    # A chat can close, open again and close again. Its last way into CLOSED counts, and
    # a later "you are welcome" does not.
    closed_at = (
        select(func.max(Event.at))
        .where(
            Event.conversation_id == chat.c.id,
            Event.type == "reply_sent",
            Event.data["to_state"].astext == "CLOSED",
            Event.data["from_state"].astext != "CLOSED",
        )
        .scalar_subquery()
    )
    opted_out_at = (
        select(func.min(OptOut.recorded_at))
        .join(Shipment, covers_shipment())
        .where(Shipment.id == latest.c.shipment_id)
        .scalar_subquery()
    )
    replied = exists().where(
        Message.conversation_id == chat.c.id,
        Message.sender == "customer",
        Message.seq > opener.c.seq,
    )
    return (
        select(
            latest.c.shipment_id,
            Tenant.source,
            latest.c.reason_code.label("reason"),
            func.coalesce(chat.c.language, latest.c.language).label("language"),
            latest.c.attempted_at.label("failed_at"),
            latest.c.first_seen_at.label("seen_at"),
            chat.c.state,
            chat.c.owner,
            func.coalesce(chat.c.unresolved_reason == "newer_failure", False).label(
                "closed_by_newer"
            ),
            opener.c.delivered_at.label("contacted_at"),
            replied.label("replied"),
            chat.c.attempt_disputed_at.is_not(None).label("disputed"),
            closed_at.label("closed_at"),
            opted_out_at.label("opted_out_at"),
            writes.c.rearranged,
            writes.c.final_at,
            writes.c.written_at,
            writes.c.unsettled,
            func.coalesce(last_final == Action.RTO, False).label("returned"),
            latest.c.id.label("case_id"),
            range_case_ids.label("range_case_ids"),
            chat.c.id.label("conversation_id"),
            latest.c.awb,
            latest.c.brand,
            latest.c.city,
        )
        .select_from(latest)
        .join(Tenant, Tenant.id == latest.c.tenant_id)
        .outerjoin(chat, true())
        .outerjoin(opener, true())
        .join(writes, true())
    )


# --- Counting


def summarize(
    parcels: Sequence[Parcel],
    now: datetime,
    *,
    quiet: QuietHours | None = None,
    suppressed: Collection[UUID] = frozenset(),
    cost: Metric | None = None,
) -> Metrics:
    """`cost` comes from app/console/costs.py, because it needs more than the parcels."""
    contacted = [parcel for parcel in parcels if parcel.contacted_at is not None]
    resolved = [parcel for parcel in parcels if parcel.resolved]
    written = [parcel for parcel in resolved if parcel.written_at is not None]
    return Metrics(
        shipments=Metric(
            value=len(parcels),
            unit="shipments",
            label="Failed deliveries",
            note="Each parcel counts once, with its latest failed attempt in the range.",
        ),
        contacted=_contacted(parcels),
        replied=_replied(contacted),
        disputed_attempts=_disputed(contacted),
        resolved=_share(
            len(resolved),
            len(parcels),
            "Resolved",
            "A verified change, an opt-out or a polite end. Not chats that wait for a person "
            "and not writes with an unknown result.",
        ),
        rescued=_rescued(contacted),
        time_to_resolve=_minutes(
            [(parcel.failed_at, parcel.resolved_at) for parcel in resolved],
            "Failed attempt to resolution",
        ),
        contact_to_resolve=_minutes(
            [
                (parcel.contacted_at, parcel.resolved_at)
                for parcel in resolved
                if parcel.contacted_at is not None
            ],
            "First contact to resolution",
        ),
        time_to_write=_minutes(
            [(parcel.failed_at, parcel.final_at or parcel.written_at) for parcel in written],
            "Failed attempt to verified change",
            "Only parcels that a verified change resolved.",
        ),
        contact_sla=_contact_sla(parcels, now, quiet, suppressed),
        delivered=_unavailable(
            "shipments",
            "The courier has not reported a delivery. We do not guess it from bookings.",
        ),
        cost=cost or _unavailable("INR", "Not measured yet. Above ₹10 it needs a reason."),
        by_reason=_breakdown(parcels, lambda parcel: parcel.reason),
        by_language=_breakdown(parcels, lambda parcel: parcel.language or "unknown"),
    )


def _contacted(parcels: Sequence[Parcel]) -> Metric:
    count = sum(parcel.contacted_at is not None for parcel in parcels)
    note = "The first message was posted to the chat. That does not prove that anybody read it."
    return _share(count, len(parcels), "Contacted", note)


def _replied(contacted: Sequence[Parcel]) -> Metric:
    return _share(sum(parcel.replied for parcel in contacted), len(contacted), "Replied")


def _disputed(contacted: Sequence[Parcel]) -> Metric:
    replied = [parcel for parcel in contacted if parcel.replied]
    return _share(
        sum(parcel.disputed for parcel in replied),
        len(replied),
        "Customer says that nobody came",
        "Out of the parcels whose customer replied. It is a claim and not a finding. "
        "We did not verify it.",
    )


def _rescued(contacted: Sequence[Parcel]) -> Metric:
    return _share(
        sum(parcel.rescued for parcel in contacted),
        len(contacted),
        "Rearranged, delivery unconfirmed",
        "Contacted parcels with a verified new attempt, address or prepaid switch. "
        "Returns do not count.",
    )


def _breakdown(parcels: Sequence[Parcel], key: Callable[[Parcel], str]) -> list[Breakdown]:
    groups: dict[str, list[Parcel]] = {}
    for parcel in parcels:
        groups.setdefault(key(parcel), []).append(parcel)
    rows = []
    for name, members in sorted(groups.items(), key=lambda item: (-len(item[1]), item[0])):
        contacted = [parcel for parcel in members if parcel.contacted_at is not None]
        rows.append(
            Breakdown(
                key=name,
                shipments=len(members),
                contacted=_contacted(members),
                replied=_replied(contacted),
                rescued=_rescued(contacted),
            )
        )
    return rows


def _contact_sla(
    parcels: Sequence[Parcel],
    now: datetime,
    quiet: QuietHours | None,
    suppressed: Collection[UUID],
) -> Metric:
    """A quiet hour excuses nothing: those parcels stay late or missing, and are named."""
    counts = dict.fromkeys(
        ("late", "missing", "quiet_hours", "too_new", "opted_out", "clock_errors"), 0
    )
    in_time = 0
    for parcel in parcels:
        if parcel.contacted_at is None and parcel.shipment_id in suppressed:
            counts["opted_out"] += 1
        elif parcel.contacted_at is not None and parcel.contacted_at < parcel.failed_at:
            counts["clock_errors"] += 1
        elif now - parcel.failed_at < FIRST_CONTACT_TARGET:
            counts["too_new"] += 1
        elif (
            parcel.contacted_at is not None
            and parcel.contacted_at - parcel.failed_at <= FIRST_CONTACT_TARGET
        ):
            in_time += 1
        else:
            counts["missing" if parcel.contacted_at is None else "late"] += 1
            # Only openers to real customers wait for the end of the quiet hours.
            waits = quiet is not None and parcel.source == Source.PILOT
            if waits and quiet is not None and quiet.ends_after(parcel.seen_at) is not None:
                counts["quiet_hours"] += 1
    metric = _share(
        in_time,
        in_time + counts["late"] + counts["missing"],
        "Contacted within 30 minutes",
        "Quiet hours are part of late and missing. Not included: failures younger than 30 "
        "minutes, customers who had opted out and times that cannot be right.",
    )
    return metric.model_copy(update={"counts": counts})


def _share(numerator: int, denominator: int, label: str, note: str | None = None) -> Metric:
    return Metric(
        value=round(100 * numerator / denominator, 1) if denominator else None,
        numerator=numerator,
        denominator=denominator,
        unit="percent",
        label=label if denominator else "N/A",
        note=note,
    )


def _minutes(
    spans: Iterable[tuple[datetime | None, datetime | None]], label: str, note: str | None = None
) -> Metric:
    """The median. `numerator` of `denominator` parcels had two times that make sense."""
    measured, missing, wrong = [], 0, 0
    for begin, end in spans:
        if begin is None or end is None:
            missing += 1
        elif end < begin:
            wrong += 1
        else:
            measured.append((end - begin).total_seconds() / 60)
    return Metric(
        value=round(median(measured), 1) if measured else None,
        numerator=len(measured),
        denominator=len(measured) + missing + wrong,
        unit="minutes",
        label=label if measured else "N/A",
        note=note,
        counts={"missing_times": missing, "clock_errors": wrong},
    )


def _unavailable(unit: str, note: str) -> Metric:
    return Metric(value=None, unit=unit, label="Unavailable", note=note, available=False)
