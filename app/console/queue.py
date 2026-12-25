"""The queue: one row for each failed delivery that is the current one of its parcel.

Which tab a row belongs to follows only from what is stored:
- needs_human: a person has to act. The chat was handed over or taken over, a write ended
  without a clear result, or a newer failed delivery could not be proven.
- resolved: verified on the TMS, opted out, or ended politely, and no write is still open.
- active: everything else, so the automation is still on it.

Needs-human rows come escalated first, then the higher attempt number, then the longest wait.
Escalated means that waiting is worst there: the customer asked for a person, may want no more
messages, or changed their mind after a result, or nobody knows what the TMS really did.
"""

from collections.abc import Collection
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel
from sqlalchemy import (
    ColumnElement,
    Row,
    and_,
    case,
    exists,
    func,
    literal,
    null,
    or_,
    select,
    true,
)
from sqlalchemy.ext.asyncio import AsyncConnection

from app.clock import to_ist
from app.console.proof import Proof, Subject, read_proofs
from app.console.scope import Scope, anywhere, visible
from app.core.tenants import Source
from app.crypto import Keyring
from app.db.models import (
    UNSETTLED_STATES,
    Case,
    Conversation,
    Event,
    Message,
    Outbox,
    Shipment,
    Tenant,
)
from app.safety.suppression import covers_shipment
from app.tms.types import Action

Tab = Literal["needs_human", "active", "resolved", "all"]
Owner = Literal["ai", "human", "me"]
NO_CHAT = "NO_CHAT"  # the state filter for cases without a chat

ESCALATED = (
    "wants_human",
    "maybe_opt_out",
    "change_after_outcome",
    "done_after_takeover",
    "recipient_changed",
)
_FINAL = ("RESOLVED", "CLOSED", "OPTED_OUT")
_MAX_FACETS = 500
# These texts only say that a person will look at it, so the customer is still waiting.
_NO_ANSWER_YET = (
    "handover",
    "noted",
    "maybe_stop",
    "change_to_desk",
    "second_change",
    "already_handled",
    "needs_human",
    "confirming",
)

_NEUTRAL = "A person has to look at this chat."
REASONS = {
    "wants_human": "The customer asked for a person.",
    "maybe_opt_out": "The customer may want no more messages, but did not clearly say STOP.",
    "change_after_outcome": "The customer wants a change after the result was already fixed.",
    "done_after_takeover": "A change was made by the courier after a person took the chat over.",
    "proven_late": "A doubtful change is done after all. The customer has not heard of it yet.",
    "asks_refund": "The customer asks about money after a return.",
    "no_reply": "The customer did not reply, not even to the reminder.",
    "unclear": "The automation could not understand the customer.",
    "off_topic": "The customer keeps writing about something else.",
    "courier_instruction": "The customer has an instruction that we cannot pass on by ourselves.",
    "action_not_allowed": "The customer wants something that this brand does not allow here.",
    "second_change": "The customer wants to change the same thing a second time.",
    "too_far": "The customer wants a day that is too far away.",
    "city_unknown": "The new address has no city that we know.",
    "case_not_open": "The customer wrote after this case had ended.",
    "text_blocked": "Our own reply was stopped because it read like an offer of money.",
    "paused": "The customer wrote while the automation is paused.",
    "new_message": "The customer wrote, and nobody has answered it yet.",
    "wrote_in_old_chat": "The customer wrote in the chat of an earlier failed delivery.",
    "not_done": "A change that a person sent was not made by the courier.",
    "customer_changed": "The customer took the yes back,"
    " but nobody knows yet whether the change was already made.",
    "recipient_changed": "The recipient of this parcel changed at the courier."
    " Check who this is before you go on.",
}
_REVIEWS = {
    "conflicting_evidence": "The courier shows something else than what we sent.",
    "unresolved": "The courier gave no clear answer to a change for too long.",
    "in_doubt": "A change may have reached the courier or not. Check the courier’s record first.",
    "not_waiting": "The courier says that this parcel no longer waits for a decision.",
    "already_prepaid": "The courier says that this order is no longer cash on delivery.",
    "not_paid": "The order is not paid yet, so it cannot be left with security.",
    "opted_out": "The courier says that this customer opted out.",
    "unauthorized": "The courier refused our access.",
}
_REVIEW_NEUTRAL = "The courier did not accept a change, and a person has to look at it."
_NEWER_FAILURE = "A newer failed delivery was reported, but the courier did not prove it."
_ACTIVE = {
    "OPENED": "Waiting for the first reply of the customer.",
    "COLLECTING": "The automation is talking with the customer.",
    "AWAITING_CONFIRMATION": "An offer was shown. Waiting for the yes of the customer.",
    "WRITING": "A confirmed change is being sent to the courier or checked with them.",
}
_OUTCOMES = {
    "reattempt": "A new delivery is booked and verified with the courier.",
    "rto": "The return is confirmed and verified with the courier.",
}


@dataclass(frozen=True, slots=True)
class Filters:
    state: str | None = None
    reason: str | None = None
    brand: str | None = None
    city: str | None = None
    language: str | None = None
    owner: Owner | None = None
    awb: str | None = None
    needs_slot: bool = False  # True keeps only those, False keeps all
    attempt_disputed: bool = False
    second_attempt: bool = False  # the second or a later one
    sources: Collection[Source] | None = None


class QueueRow(BaseModel):
    """The chat fields are null while nobody has written to the customer yet."""

    case_id: UUID
    conversation_id: UUID | None
    awb: str
    brand: str
    reason: str
    attempt: int
    language: str | None
    city: str | None
    state: str | None
    owner: Literal["ai", "human"] | None
    operator: str | None
    version: int | None
    tab: Literal["needs_human", "active", "resolved"]
    escalated: bool
    opted_out: bool
    needs_slot: bool  # something was changed, but no delivery is booked
    done_so_far: list[str]
    attempt_disputed: bool  # the customer says that nobody came
    waiting_since: datetime | None  # null when nobody waits for us
    waiting_seconds: int | None
    source: Source
    why_here: str
    why_code: str | None  # the same as a code, for a screen with its own words
    proof: Proof


class Counts(BaseModel):
    needs_human: int
    active: int
    resolved: int
    all: int
    needs_slot: int  # over all tabs


class Queue(BaseModel):
    cases: list[QueueRow]
    counts: Counts  # under the same filters, whatever tab is open
    limit: int
    offset: int
    more: bool


class Facets(BaseModel):
    """The values that occur, for the lists of a filter."""

    brands: list[str]
    cities: list[str]


async def read_queue(
    connection: AsyncConnection,
    keyring: Keyring,
    scope: Scope,
    filters: Filters,
    tab: Tab,
    *,
    limit: int,
    offset: int,
    now: datetime,
) -> Queue:
    rows = _rows(scope, filters).subquery("queue")
    column = rows.c
    counted = await connection.execute(
        select(
            column.tab,
            func.count().label("cases"),
            func.count().filter(column.needs_slot).label("without_slot"),
        ).group_by(column.tab)
    )
    tabs = list(counted)
    counts = {row.tab: row.cases for row in tabs}
    done = column.tab == "resolved"
    page = select(rows).order_by(
        case((column.tab == "needs_human", 0), (column.tab == "active", 1), else_=2),
        column.escalated.desc(),
        case((done, 0), else_=column.attempt_no).desc(),
        column.waiting_since.asc().nulls_last(),
        column.changed_at.desc(),
        column.case_id,  # makes the order complete, so no page repeats a row
    )
    if tab != "all":
        page = page.where(column.tab == tab)
    found = list(await connection.execute(page.offset(offset).limit(limit + 1)))
    shown = found[:limit]
    proofs = await _proofs(connection, keyring, shown)
    return Queue(
        cases=[_row(row, proofs[row.case_id], now) for row in shown],
        counts=Counts(
            needs_human=counts.get("needs_human", 0),
            active=counts.get("active", 0),
            resolved=counts.get("resolved", 0),
            all=sum(counts.values()),
            needs_slot=sum(row.without_slot for row in tabs),
        ),
        limit=limit,
        offset=offset,
        more=len(found) > limit,
    )


async def read_row(
    connection: AsyncConnection, keyring: Keyring, scope: Scope, case_id: UUID, *, now: datetime
) -> QueueRow | None:
    """One case exactly as the queue shows it. None when a newer failed delivery replaced it.

    The caller has checked that this person may open the case, also outside of their queue.
    """
    rows = _rows(scope, Filters(), case_id=case_id).subquery("queue")
    row = (await connection.execute(select(rows))).one_or_none()
    if row is None:
        return None
    return _row(row, (await _proofs(connection, keyring, [row]))[case_id], now)


async def read_facets(
    connection: AsyncConnection, scope: Scope, sources: Collection[Source] | None
) -> Facets:
    current = select(Case.brand, Case.city).join(Shipment, Shipment.active_case_id == Case.id)
    rows = list(
        await connection.execute(
            current.where(visible(scope, Case.tenant_id, sources)).distinct().limit(_MAX_FACETS)
        )
    )
    return Facets(
        brands=sorted({row.brand for row in rows}),
        cities=sorted({row.city for row in rows if row.city}),
    )


async def _proofs(
    connection: AsyncConnection, keyring: Keyring, rows: list[Row[Any]]
) -> dict[UUID, Proof]:
    subjects = [Subject(row.case_id, row.shipment_id, row.conversation_id) for row in rows]
    return await read_proofs(connection, keyring, subjects)


def _rows(scope: Scope, filters: Filters, *, case_id: UUID | None = None) -> Any:
    """Every visible case with its place in the queue, as one query."""
    chat = (
        select(Conversation)
        .where(
            Conversation.tenant_id == Case.tenant_id,
            Conversation.shipment_id == Case.shipment_id,
            Conversation.case_id == Case.id,
        )
        .order_by(Conversation.created_at.desc(), Conversation.id)
        .limit(1)
        .lateral("chat")
    )
    in_review = (
        select(func.coalesce(Outbox.failure, "unresolved"))
        .where(
            Outbox.state == "REVIEW",
            or_(
                Outbox.case_id == Case.id,
                # The TMS has to learn of a STOP, whichever failed delivery it came with.
                and_(Outbox.shipment_id == Case.shipment_id, Outbox.action == "opt_out"),
            ),
        )
        .order_by(Outbox.updated_at.desc(), Outbox.id)
        .limit(1)
        .correlate(Case)
        .scalar_subquery()
    )
    writing = exists().where(
        Outbox.case_id == Case.id,
        Outbox.action != "opt_out",  # our own silence does not wait for the courier
        Outbox.state.in_(UNSETTLED_STATES),
    )
    later = Case.__table__.alias("later")
    newer_failure = exists().where(
        later.c.tenant_id == Case.tenant_id,
        later.c.shipment_id == Case.shipment_id,
        later.c.status == "review",
        later.c.attempted_at > Case.attempted_at,
    )
    silent = exists().where(covers_shipment())
    asked_for = and_(
        chat.c.state.not_in(_FINAL),
        ~silent,
        or_(
            chat.c.state == "NEEDS_HUMAN",
            chat.c.owner == "HUMAN",
            chat.c.unresolved_reason == "paused",
        ),
    )
    over = or_(
        silent,
        chat.c.state.in_(_FINAL),
        and_(chat.c.id.is_(None), Case.status.in_(("resolved", "closed"))),
    )
    stuck_without_chat = and_(chat.c.id.is_(None), Case.status == "review")
    tab: ColumnElement[str] = case(
        (or_(in_review.is_not(None), newer_failure, asked_for, stuck_without_chat), "needs_human"),
        (writing, "active"),
        (over, "resolved"),
        else_="active",
    )
    escalated = and_(
        tab == "needs_human",
        or_(
            in_review.is_not(None),
            func.coalesce(chat.c.unresolved_reason.in_(ESCALATED), False),
        ),
    )
    query = (
        select(
            Case.id.label("case_id"),
            Case.shipment_id,
            Case.brand,
            Case.reason_code,
            Case.attempt_no,
            Case.city,
            func.coalesce(chat.c.language, Case.language).label("language"),
            Shipment.awb,
            Tenant.source,
            chat.c.id.label("conversation_id"),
            chat.c.state,
            chat.c.owner,
            chat.c.operator_id,
            chat.c.version,
            chat.c.unresolved_reason,
            chat.c.outcome,
            func.coalesce(chat.c.updated_at, Case.updated_at).label("changed_at"),
            tab.label("tab"),
            escalated.label("escalated"),
            silent.label("opted_out"),
            _needs_slot(chat, silent).label("needs_slot"),
            _write_exists((Action.ADDRESS,), "SUCCEEDED").label("address_changed"),
            _write_exists((Action.PAYMENT_MODE,), "SUCCEEDED").label("link_sent"),
            Case.payment_mode,
            chat.c.attempt_disputed_at.is_not(None).label("attempt_disputed"),
            in_review.label("in_review"),
            newer_failure.label("newer_failure"),
            _waiting_since(chat, tab).label("waiting_since"),
        )
        .select_from(Case)
        .join(Shipment, Shipment.active_case_id == Case.id)
        .join(Tenant, Tenant.id == Case.tenant_id)
        .outerjoin(chat, true())
        .where(
            visible(scope, Case.tenant_id, filters.sources)
            if case_id is None
            else and_(Case.id == case_id, anywhere(scope, Case.tenant_id))
        )
    )
    return query.where(*_conditions(scope, filters, chat, _needs_slot(chat, silent)))


def _write_exists(actions: Collection[Action], *states: str) -> ColumnElement[bool]:
    return exists().where(
        Outbox.case_id == Case.id, Outbox.action.in_(actions), Outbox.state.in_(states)
    )


def _needs_slot(chat: Any, silent: ColumnElement[bool]) -> ColumnElement[bool]:
    """A verified new address or payment link books no delivery, so the parcel looks half done.

    A booking or return whose result is open or unknown may still count, so it is not missing.
    """
    final = (Action.REATTEMPT, Action.RTO)
    return and_(
        _write_exists((Action.ADDRESS, Action.PAYMENT_MODE), "SUCCEEDED"),
        ~_write_exists(final, "SUCCEEDED", "REVIEW", *UNSETTLED_STATES),
        ~silent,
        Case.status.not_in(("closed", "superseded")),
        chat.c.state.is_distinct_from("RESOLVED"),
    )


def _conditions(
    scope: Scope, filters: Filters, chat: Any, needs_slot: ColumnElement[bool]
) -> list[ColumnElement[bool]]:
    wanted: list[ColumnElement[bool]] = []
    if filters.state == NO_CHAT:
        wanted.append(chat.c.id.is_(None))
    elif filters.state is not None:
        wanted.append(chat.c.state == filters.state)
    if filters.reason is not None:
        wanted.append(Case.reason_code == filters.reason)
    if filters.brand is not None:
        wanted.append(Case.brand == filters.brand)
    if filters.city is not None:
        wanted.append(func.lower(Case.city) == filters.city.lower())
    if filters.language is not None:
        wanted.append(func.coalesce(chat.c.language, Case.language) == filters.language)
    if filters.owner == "ai":  # a case without a chat still belongs to the automation
        wanted.append(func.coalesce(chat.c.owner, "AI") == "AI")
    elif filters.owner is not None:
        wanted.append(chat.c.owner == "HUMAN")
    if filters.owner == "me":
        wanted.append(chat.c.operator_id == scope.operator)
    if filters.awb is not None:
        # People read out the beginning or the last digits.
        wanted.append(
            or_(
                Shipment.awb.istartswith(filters.awb, autoescape=True),
                Shipment.awb.iendswith(filters.awb, autoescape=True),
            )
        )
    if filters.needs_slot:
        wanted.append(needs_slot)
    if filters.attempt_disputed:
        wanted.append(chat.c.attempt_disputed_at.is_not(None))
    if filters.second_attempt:
        wanted.append(Case.attempt_no >= 2)
    return wanted


def _waiting_since(chat: Any, tab: ColumnElement[str]) -> ColumnElement[Any]:
    """The oldest customer message without a real answer, else when the desk was asked.

    Null when the last word was ours. Then we wait for the customer, not they for us.
    """
    answers = Message.__table__.alias("answers")
    answered = (
        select(func.max(answers.c.seq))
        .where(
            answers.c.conversation_id == chat.c.id,
            answers.c.delivery_state == "delivered",
            or_(
                answers.c.sender == "operator",
                and_(
                    answers.c.sender != "customer",
                    func.coalesce(answers.c.template, "").not_in(_NO_ANSWER_YET),
                ),
            ),
        )
        .correlate(chat)
        .scalar_subquery()
    )
    unanswered = (
        select(func.min(Message.created_at))
        .where(
            Message.conversation_id == chat.c.id,
            Message.sender == "customer",
            Message.seq > func.coalesce(answered, 0),
        )
        .correlate(chat)
        .scalar_subquery()
    )
    person_spoke = exists().where(
        Message.conversation_id == chat.c.id, Message.sender == "operator"
    )
    handed_over = (
        select(func.max(Event.at))
        .where(Event.conversation_id == chat.c.id, Event.type == "handed_over")
        .correlate(chat)
        .scalar_subquery()
    )
    return case(
        (tab == "resolved", null()),
        (unanswered.is_not(None), unanswered),
        (chat.c.id.is_(None), Case.first_seen_at),
        (
            and_(tab == literal("needs_human"), ~person_spoke),
            func.coalesce(handed_over, chat.c.updated_at),
        ),
        else_=null(),
    )


def _row(row: Row[Any], proof: Proof, now: datetime) -> QueueRow:
    since = row.waiting_since
    return QueueRow(
        case_id=row.case_id,
        conversation_id=row.conversation_id,
        awb=row.awb,
        brand=row.brand,
        reason=row.reason_code,
        attempt=row.attempt_no,
        language=row.language,
        city=row.city,
        state=row.state,
        owner=row.owner.lower() if row.owner else None,
        operator=row.operator_id,
        version=row.version,
        tab=row.tab,
        escalated=row.escalated,
        opted_out=row.opted_out,
        needs_slot=row.needs_slot,
        done_so_far=_done_so_far(row),
        attempt_disputed=row.attempt_disputed,
        waiting_since=to_ist(since) if since else None,
        waiting_seconds=max(0, int((now - since).total_seconds())) if since else None,
        source=row.source,
        why_here=_why_here(row),
        why_code=_why_code(row),
        proof=proof,
    )


def _done_so_far(row: Row[Any]) -> list[str]:
    """Verified on the TMS. A link that was sent is no payment, so only PREPAID counts (E7)."""
    done = ["address changed"] if row.address_changed else []
    if row.link_sent:
        done.append("order paid" if row.payment_mode == "PREPAID" else "payment link sent")
    return done


def _why_code(row: Row[Any]) -> str | None:
    if row.tab != "needs_human":
        return None
    newer = "newer_failure" if row.newer_failure else None
    return row.in_review or row.unresolved_reason or newer


def _why_here(row: Row[Any]) -> str:
    if row.tab == "needs_human":
        return why_a_person(
            row.unresolved_reason,
            in_review=row.in_review,
            newer_failure=row.newer_failure,
            operator=row.operator_id if row.owner == "HUMAN" else None,
        )
    if row.tab == "active":
        if row.state is None:
            return "No message was sent to the customer yet."
        return _ACTIVE.get(row.state, _ACTIVE["WRITING"])
    if row.opted_out or row.state == "OPTED_OUT":
        return "The customer wants no messages. Nothing more is sent."
    if row.state == "RESOLVED":
        return _OUTCOMES.get(row.outcome, "Done and verified with the courier.")
    if row.needs_slot:
        return "The chat ended, but no delivery is booked."
    return "The chat ended without a change."


def why_a_person(
    reason: str | None, *, in_review: str | None, newer_failure: bool, operator: str | None
) -> str:
    """One line for the desk. A code that we do not know gets a neutral one."""
    if in_review is not None:
        return _REVIEWS.get(in_review, _REVIEW_NEUTRAL)
    if reason in REASONS:
        return REASONS[reason]
    if newer_failure:
        return _NEWER_FAILURE
    if operator is not None:
        return f"{operator} has taken this chat over."
    return _NEUTRAL
