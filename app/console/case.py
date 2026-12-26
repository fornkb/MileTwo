"""One case for the desk: the parcel, the chat, what the AI saw, the writes and the card.

Read in one short transaction and never from the TMS. The cursor of the change feed is taken
first, so a change that happens while we read is delivered once more and never lost.

Decrypted values stay in here: the draft, the payloads and the address of the order are
opened to say which parts are known or changed, and only that leaves this module.
"""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date as Day
from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel
from sqlalchemy import Row, and_, exists, func, or_, select
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.ext.asyncio import AsyncConnection

from app.agent.records import open_draft, payload_of
from app.agent.steps import Draft
from app.clock import to_ist
from app.console.changes import current_cursor
from app.console.handover import HandoverCard, Known, handover_card
from app.console.proof import Proof, Subject, fingerprint, read_proofs
from app.console.queue import QueueRow, read_row
from app.console.scope import Scope, anywhere, visible
from app.console.timeline import (
    NOT_VERIFIED,
    Entry,
    Offer,
    Write,
    describe,
    person,
    timeline,
    uncertain,
    verified,
    why,
    why_ended,
)
from app.core.rules import (
    AddressChange,
    OptOutRequest,
    Payload,
    Reattempt,
    Return,
    parse_payload,
)
from app.core.tenants import Source, load_brand_policy
from app.crypto import Keyring
from app.db.models import (
    Case,
    Conversation,
    Event,
    Message,
    OptOut,
    Outbox,
    Proposal,
    Shipment,
    Tenant,
    TurnUsage,
)
from app.ingest.cases import case_context
from app.language.display import safe_ai_text
from app.safety.suppression import covers_shipment
from app.tms.types import Action

_PARTS = {
    "line1": "house and street",
    "landmark": "landmark",
    "city": "city",
    "pincode": "pincode",
}
_MAX_SAME_FAILURE = 10
_FAILED_STATES = ("UNCERTAIN", "FAILED", "REVIEW")
_SKIPPED = {
    "clear": "Not sent. Our rules understood it.",
    "ai_off": "Not sent. The AI is switched off.",
    "paused": "Not sent. The automation is paused.",
    "not_needed": "Not sent. No automatic answer was needed.",
    "address_talk": "Not sent. It may hold an address, and those never leave the app.",
    "demo_limit": "Not sent. This demo has used up its AI calls.",
    "too_long": "Not sent. The message is too long.",
    "unsupported_script": "Not sent. It uses a script that we cannot mask safely.",
    "contact_unclear": "Not sent. It may hold a contact that we could not mask safely.",
    "number_unclear": "Not sent. It holds a number that we could not mask safely.",
    "name_unclear": "Not sent. It may hold a name that we could not mask safely.",
    "address_unclear": "Not sent. It may hold an address that we could not mask safely.",
    "nothing_left": "Not sent. Nothing was left after masking.",
}


class CaseNotFound(Exception):
    """Unknown, or not visible for this person. Both look the same."""


class ShipmentBlock(BaseModel):
    awb: str
    brand: str
    reason: str
    remark: str | None  # masked when it was stored
    attempt: int
    attempted_at: datetime
    payment_mode: str
    city: str | None
    source: Source


class ChatBlock(BaseModel):
    conversation_id: UUID
    state: str
    owner: Literal["ai", "human"]
    operator: str | None
    version: int  # send it back with every action
    language: str | None
    turns: int
    unresolved_reason: str | None
    check_recipient: bool  # nothing goes on before the owner of the chat has confirmed them
    outcome: str | None
    opened_at: datetime | None
    last_inbound_at: datetime | None


class AiView(BaseModel):
    """What left the app for this message. Never what a model thought about it."""

    sent: bool
    text: str | None  # the masked text, only if it was really sent
    covered: bool = False  # the model saw a few words more. One of them could be a name
    providers: list[str]
    note: str


class MessageView(BaseModel):
    seq: int
    turn: int
    sender: str
    kind: str
    template: str | None
    text: str
    english: str | None  # our own text in English, when the chat is in another language
    at: datetime
    delivery_state: str
    ai_saw: AiView | None  # only for messages of the customer


class Change(BaseModel):
    """The confirmed content, without address values."""

    summary: str
    date: Day | None = None
    slot: str | None = None
    note: str | None = None
    payment_mode: str | None = None
    changed_fields: list[str] | None = None


class WriteView(BaseModel):
    id: UUID
    action: str
    change: Change
    state: str
    actor: str
    tries: int
    http_status: int | None
    failure: str | None
    key_fingerprint: str
    created_at: datetime
    verified_at: datetime | None
    why: str
    verified: str | None
    proven_by: Literal["answer", "read"] | None  # their answer to the change, or a later read
    uncertain: str | None
    can_verify: bool  # a person may let us read the parcel once more. It never sends anything


class OfferView(BaseModel):
    """The open offer. A person executes it by its id, and only after the customer's yes."""

    id: UUID
    action: str
    change: Change
    by_person: bool  # made at the desk, not by the automation
    shown_at: datetime
    agreed: bool
    can_confirm: bool  # by this very person, now


class Difference(BaseModel):
    """`before` and `after` are always null for a part of an address."""

    field: str
    before: str | None
    after: str | None


class PastOffer(BaseModel):
    """One offer in the history of this chat, the open one included."""

    id: UUID
    number: int  # 1 is the first offer of this chat
    action: str
    change: Change
    by_person: bool
    shown_at: datetime
    status: Literal["open", "agreed", "confirmed", "ended"]
    ended_by: str | None  # null also for old rows, where nobody stored it
    ended_why: str | None
    ended_at: datetime | None
    what_changed: list[Difference]  # against the offer before it
    write_id: UUID | None
    result: str | None


class EndedOffer(BaseModel):
    number: int
    action: str
    ended_by: str | None
    ended_why: str | None


class EndedBefore(BaseModel):
    count: int
    offers: list[EndedOffer]


class Receipt(BaseModel):
    """What the customer agreed to in the end, and what became of it."""

    offer_number: int
    write_id: UUID
    action: str
    change: Change
    customer_turn: int | None  # the message with their yes
    executed_by: str | None  # the person who sent it. Null: the automation did
    result: str
    verified: str | None
    verified_at: datetime | None
    after: EndedBefore


class AttemptDispute(BaseModel):
    at: datetime
    turn: int | None
    reason_from_courier: str
    note: str


class SameFailureCase(BaseModel):
    case_id: UUID
    awb: str
    state: str


class SameFailure(BaseModel):
    failure: str
    count: int  # other cases with this failure
    cases: list[SameFailureCase]


class OptOutBlock(BaseModel):
    at: datetime
    origin: str
    another_parcel: bool  # the same customer said it about another parcel
    tms_sync: str


class EarlierCase(BaseModel):
    case_id: UUID
    attempt: int
    attempted_at: datetime


class CaseView(BaseModel):
    case_id: UUID
    status: str
    is_current: bool  # False when a newer failed delivery took its place
    earlier: list[EarlierCase]  # the failed deliveries of this parcel before this one
    row: QueueRow | None  # as in the queue. Null when a newer failed delivery took its place
    proof: Proof
    shipment: ShipmentBlock
    chat: ChatBlock | None
    version: int | None
    can_change: bool
    can_write: bool
    opt_out: OptOutBlock | None
    offer: OfferView | None  # null when no offer waits for an answer
    offers: list[PastOffer]
    receipt: Receipt | None  # of the newest confirmed offer that has a write
    attempt_dispute: AttemptDispute | None  # the customer says that nobody came
    messages: list[MessageView]
    timeline: list[Entry]
    writes: list[WriteView]
    same_failure: SameFailure | None
    handover: HandoverCard
    cursor: str


@dataclass(frozen=True, slots=True)
class _Stored:
    """The rows of one case."""

    case: Row[Any]
    chat: Row[Any] | None
    messages: list[Row[Any]]
    usage: list[Row[Any]]
    proposals: list[Row[Any]]
    writes: list[Row[Any]]
    events: list[Row[Any]]
    opt_out: Row[Any] | None
    newer_failure: bool
    earlier: list[Row[Any]]
    tone: str


async def read_case(
    connection: AsyncConnection, keyring: Keyring, scope: Scope, case_id: UUID, *, now: datetime
) -> CaseView:
    cursor = await current_cursor(connection)
    stored = await _load(connection, scope, case_id)
    case, chat = stored.case, stored.chat
    read_by = _readers(stored.usage)
    changed = _address_parts(keyring, case)
    offers = {row.id: _offer(keyring, row, stored, read_by, changed) for row in stored.proposals}
    writes = [_write(keyring, row, offers, changed) for row in stored.writes]
    silent = stored.opt_out is not None or (chat is not None and chat.state == "OPTED_OUT")
    may_change = scope.may_change(case.tenant_id)
    offer = next((each for each in offers.values() if each.status == "PENDING"), None)
    mine = chat is not None and chat.owner == "HUMAN" and chat.operator_id == scope.operator
    history = _history(list(offers.values()), writes)
    entries = timeline(
        case,
        stored.events,
        stored.messages,
        {offer.shown_message_id: offer for offer in offers.values()},
        {write.id: write for write in writes},
        read_by,
        stopped_elsewhere=stored.opt_out.recorded_at
        if stored.opt_out is not None and stored.opt_out.shipment_id != case.shipment_id
        else None,
    )
    # The desk refuses every step here, see Desk._open.
    over = silent or case.active_case_id != case.id
    row = await read_row(connection, keyring, scope, case.id, now=now)
    return CaseView(
        case_id=case.id,
        status=case.status,
        is_current=case.active_case_id == case.id,
        earlier=[
            EarlierCase(
                case_id=row.id, attempt=row.attempt_no, attempted_at=to_ist(row.attempted_at)
            )
            for row in stored.earlier
        ],
        row=row,
        proof=row.proof if row is not None else await _proof(connection, keyring, stored),
        shipment=ShipmentBlock(
            awb=case.awb,
            brand=case.brand,
            reason=case.reason_code,
            remark=case.remark_masked,
            attempt=case.attempt_no,
            attempted_at=to_ist(case.attempted_at),
            payment_mode=case.payment_mode,
            city=case.city,
            source=case.source,
        ),
        chat=None if chat is None else _chat(chat, over=over),
        version=None if chat is None else chat.version,
        can_change=may_change,
        can_write=may_change
        and chat is not None
        and not over
        and chat.recipient_changed_at is None,
        opt_out=None if stored.opt_out is None else _opt_out(stored.opt_out, case.shipment_id),
        offer=None
        if offer is None
        else _offer_view(offer, may_confirm=may_change and mine and not silent),
        offers=history,
        receipt=_receipt(history, writes),
        attempt_dispute=_dispute(stored),
        messages=[_message(row, stored.usage) for row in stored.messages],
        timeline=entries,
        writes=[_write_view(write, may_change=may_change) for write in writes],
        same_failure=await _same_failure(connection, scope, case, writes),
        handover=handover_card(
            Known(
                case=case,
                chat=chat,
                needs_person=_needs_person(stored, silent),
                newer_failure=stored.newer_failure,
                opted_out=silent,
                draft=Draft() if chat is None else open_draft(keyring, chat),
                offer=offer,
                last_offer=next(reversed(offers.values()), None),
                writes=writes,
                late_wish=_late_wish(stored.events),
                tone=stored.tone,
                now=now,
            )
        ),
        cursor=str(cursor),
    )


def _late_wish(events: list[Row[Any]]) -> tuple[Day | None, str | None]:
    """The time that the customer named after the result. We only noted it for a person."""
    for event in reversed(events):
        if event.type == "reply_sent" and event.data.get("reason") == "change_after_outcome":
            day = event.data.get("wish_day")
            return None if day is None else Day.fromisoformat(day), event.data.get("wish_slot")
    return None, None


# --- Reading


async def _load(connection: AsyncConnection, scope: Scope, case_id: UUID) -> _Stored:
    async def rows(query: Any) -> list[Row[Any]]:
        return list(await connection.execute(query))

    found = await rows(
        select(
            Case,
            Shipment.awb,
            Shipment.active_case_id,
            Tenant.source,
        )
        .join(Shipment, Shipment.id == Case.shipment_id)
        .join(Tenant, Tenant.id == Case.tenant_id)
        .where(Case.id == case_id, anywhere(scope, Case.tenant_id))
    )
    if not found:
        raise CaseNotFound
    case = found[0]
    chats = await rows(
        select(Conversation)
        .where(Conversation.tenant_id == case.tenant_id, Conversation.case_id == case.id)
        .order_by(Conversation.created_at.desc(), Conversation.id)
    )
    chat = chats[0] if chats else None
    chat_id = None if chat is None else chat.id
    mine = or_(
        Outbox.case_id == case.id,
        and_(Outbox.shipment_id == case.shipment_id, Outbox.action == Action.OPT_OUT),
    )
    writes = await rows(
        select(Outbox)
        .where(Outbox.tenant_id == case.tenant_id, mine)
        .order_by(Outbox.created_at, Outbox.id)
    )
    return _Stored(
        case=case,
        chat=chat,
        messages=await rows(
            select(Message).where(Message.conversation_id == chat_id).order_by(Message.seq)
        ),
        usage=await rows(
            select(TurnUsage).where(TurnUsage.conversation_id == chat_id).order_by(TurnUsage.id)
        ),
        proposals=await rows(
            select(Proposal)
            .join(Message, Message.id == Proposal.shown_message_id)
            .where(Proposal.conversation_id == chat_id)
            .order_by(Message.seq)
        ),
        writes=writes,
        events=await rows(
            select(Event)
            .where(
                Event.tenant_id == case.tenant_id,
                Event.shipment_id == case.shipment_id,
                or_(
                    Event.case_id == case.id,
                    Event.conversation_id.in_([] if chat is None else [chat.id]),
                    Event.outbox_id.in_([write.id for write in writes]),
                ),
            )
            .order_by(Event.id)
        ),
        opt_out=await _find_opt_out(connection, case),
        newer_failure=bool(
            await connection.scalar(
                select(
                    exists().where(
                        Case.tenant_id == case.tenant_id,
                        Case.shipment_id == case.shipment_id,
                        Case.status == "review",
                        Case.attempted_at > case.attempted_at,
                    )
                )
            )
        ),
        earlier=await rows(
            select(Case.id, Case.attempt_no, Case.attempted_at)
            .where(
                Case.tenant_id == case.tenant_id,
                Case.shipment_id == case.shipment_id,
                Case.attempted_at < case.attempted_at,
            )
            .order_by(Case.attempted_at.desc())
        ),
        tone=(await load_brand_policy(connection, case.tenant_id, case.brand)).tone,
    )


async def _proof(connection: AsyncConnection, keyring: Keyring, stored: _Stored) -> Proof:
    case, chat = stored.case, stored.chat
    subject = Subject(case.id, case.shipment_id, None if chat is None else chat.id)
    return (await read_proofs(connection, keyring, [subject]))[case.id]


async def _find_opt_out(connection: AsyncConnection, case: Row[Any]) -> Row[Any] | None:
    """Our own parcel first, then the same customer on another one."""
    own = OptOut.shipment_id == case.shipment_id
    return (
        await connection.execute(
            select(OptOut)
            .join(Shipment, covers_shipment())
            .where(Shipment.id == case.shipment_id)
            .order_by(own.desc(), (OptOut.scope == "shipment").desc(), OptOut.recorded_at)
            .limit(1)
        )
    ).one_or_none()


async def _same_failure(
    connection: AsyncConnection, scope: Scope, case: Row[Any], writes: Iterable[Write]
) -> SameFailure | None:
    """Is this one parcel, or is the TMS in trouble for many? Only within the same source."""
    troubled = [w for w in writes if w.state in _FAILED_STATES and w.failure is not None]
    if not troubled:
        return None
    failure = troubled[-1].failure
    assert failure is not None  # noqa: S101 - filtered above
    latest = (
        select(Outbox.case_id, Outbox.state, Outbox.updated_at)
        .where(
            visible(scope, Outbox.tenant_id, [Source(case.source)]),
            Outbox.failure == failure,
            Outbox.state.in_(_FAILED_STATES),
            Outbox.case_id != case.id,
        )
        .ext(distinct_on(Outbox.case_id))
        .order_by(Outbox.case_id, Outbox.updated_at.desc())
        .subquery()
    )
    found = list(
        await connection.execute(
            select(latest.c.case_id, latest.c.state, Shipment.awb, func.count().over().label("all"))
            .join(Case, Case.id == latest.c.case_id)
            .join(Shipment, Shipment.id == Case.shipment_id)
            .order_by(latest.c.updated_at.desc(), latest.c.case_id)
            .limit(_MAX_SAME_FAILURE)
        )
    )
    return SameFailure(
        failure=failure,
        count=found[0].all if found else 0,
        cases=[SameFailureCase(case_id=r.case_id, awb=r.awb, state=r.state) for r in found],
    )


# --- From rows to what a person may see


def _needs_person(stored: _Stored, silent: bool) -> bool:
    """The same rule as the needs_human tab in app/console/queue.py."""
    chat = stored.chat
    if stored.newer_failure or any(write.state == "REVIEW" for write in stored.writes):
        return True
    if chat is None:
        return bool(stored.case.status == "review")
    if silent or chat.state in ("RESOLVED", "CLOSED"):
        return False
    asked = chat.state == "NEEDS_HUMAN" or chat.unresolved_reason == "paused"
    return bool(asked or chat.owner == "HUMAN")


def _readers(usage: list[Row[Any]]) -> dict[int, str]:
    """Who read each turn. The first row of a turn says rules or buttons."""
    readers: dict[int, str] = {}
    for row in usage:
        if row.provider is None:
            readers.setdefault(row.turn, row.understood_by)
    return readers


def _address_parts(keyring: Keyring, case: Row[Any]) -> dict[str, str]:
    """The address of the order, to compare with. It never leaves this module."""
    private = keyring.open_json(case.pii, case_context(case.id))
    return {part: (private["address"].get(part) or "").strip() for part in _PARTS}


def _changed(payload: Payload, before: dict[str, str]) -> list[str]:
    """Which parts differ from the order. If the order was updated since, all that were sent."""
    if not isinstance(payload, AddressChange):
        return []
    sent = payload.model_dump()
    return [name for part, name in _PARTS.items() if sent[part].strip() != before[part]] or list(
        _PARTS.values()
    )


def _offer(
    keyring: Keyring,
    row: Row[Any],
    stored: _Stored,
    read_by: dict[int, str],
    before: dict[str, str],
) -> Offer:
    action = Action(row.action)
    payload = parse_payload(action, keyring.open(row.payload, f"proposals.payload:{row.id}"))
    shown = next((each for each in stored.messages if each.id == row.shown_message_id), None)
    said = [
        each.display_text
        for each in stored.messages
        if each.sender == "customer" and each.turn <= row.shown_turn
    ]
    event = next(
        (
            each
            for each in stored.events
            if each.type in ("offer_shown", "offer_made") and each.correlation_id == row.id
        ),
        None,
    )
    if event is None:  # Earlier offers did not record the proposal id or changed parts.
        event = next(
            (
                each
                for each in stored.events
                if each.type == "offer_shown"
                and each.correlation_id is None
                and each.data.get("turn") == row.shown_turn
            ),
            None,
        )
    parts = event.data.get("changed_parts") if event is not None else None
    if isinstance(payload, AddressChange) and parts is not None:
        fields = parts.split(".")
        changed = [name for key, name in _PARTS.items() if key in fields]
    else:
        changed = _changed(payload, before)
    by_ai = event is not None and event.data.get("via") == "ai"
    return Offer(
        id=row.id,
        action=action,
        what=describe(action, payload, changed),
        changed=tuple(changed),
        payload=payload,
        shown_at=row.created_at,
        shown_message_id=row.shown_message_id,
        shown_turn=row.shown_turn,
        agreed_turn=row.agreed_turn,
        confirmed_turn=row.confirmed_turn,
        status=row.status,
        by_person=shown is not None and shown.sender == "operator",
        said=said[-1] if said else None,
        read_by="ai" if by_ai else read_by.get(row.shown_turn, "rules"),
        ended_by=row.ended_by,
        decided_at=row.decided_at,
    )


def _write(
    keyring: Keyring, row: Row[Any], offers: dict[UUID, Offer], before: dict[str, str]
) -> Write:
    action = Action(row.action)
    payload = payload_of(keyring, row) or OptOutRequest()
    offer = offers.get(row.proposal_id)
    changed = list(offer.changed) if offer is not None else _changed(payload, before)
    return Write(
        id=row.id,
        action=action,
        what=describe(action, payload, changed),
        changed=tuple(changed),
        payload=payload,
        state=row.state,
        actor=row.actor,
        dispatches=row.dispatches,
        ever_uncertain=row.ever_uncertain,
        http_status=row.http_status,
        failure=row.failure,
        via=(row.receipt or {}).get("via"),
        fingerprint=fingerprint(keyring, row),
        created_at=row.created_at,
        updated_at=row.updated_at,
        last_dispatched_at=row.last_dispatched_at,
        verified_at=row.verified_at,
        offer=offer,
    )


def _write_view(write: Write, *, may_change: bool) -> WriteView:
    return WriteView(
        id=write.id,
        action=write.action.value,
        change=_change(write),
        state=write.state,
        actor=write.actor,
        tries=write.dispatches,
        http_status=write.http_status,
        failure=write.failure,
        key_fingerprint=write.fingerprint,
        created_at=to_ist(write.created_at),
        verified_at=_ist(write.verified_at),
        why=why(write),
        verified=verified(write),
        proven_by=_proven_by(write),
        uncertain=uncertain(write),
        can_verify=may_change and write.state == "REVIEW" and write.dispatches > 0,
    )


def _proven_by(write: Write) -> Literal["answer", "read"] | None:
    if write.state != "SUCCEEDED":
        return None
    return "answer" if write.via == "reply" else "read"


def _offer_view(offer: Offer, *, may_confirm: bool) -> OfferView:
    agreed = offer.agreed_turn is not None
    return OfferView(
        id=offer.id,
        action=offer.action.value,
        change=_change(offer),
        by_person=offer.by_person,
        shown_at=to_ist(offer.shown_at),
        agreed=agreed,
        can_confirm=offer.by_person and agreed and may_confirm,
    )


def _history(offers: list[Offer], writes: list[Write]) -> list[PastOffer]:
    """`offers` in the order in which they were shown."""
    written = {write.offer.id: write for write in writes if write.offer is not None}
    history = []
    before: Offer | None = None
    for number, offer in enumerate(offers, 1):
        write = written.get(offer.id)
        history.append(
            PastOffer(
                id=offer.id,
                number=number,
                action=offer.action.value,
                change=_change(offer),
                by_person=offer.by_person,
                shown_at=to_ist(offer.shown_at),
                status=_status(offer),
                ended_by=offer.ended_by,
                ended_why=why_ended(offer),
                ended_at=_ist(offer.decided_at) if offer.ended else None,
                what_changed=[] if before is None else _differences(before, offer),
                write_id=None if write is None else write.id,
                result=None if write is None else _result(write),
            )
        )
        before = offer
    return history


def _status(offer: Offer) -> Literal["open", "agreed", "confirmed", "ended"]:
    if offer.ended:
        return "ended"
    if offer.status == "CONFIRMED":
        return "confirmed"
    return "open" if offer.agreed_turn is None else "agreed"


def _differences(before: Offer, after: Offer) -> list[Difference]:
    """Of an address only which parts differ, never what they say."""
    if before.action is not after.action:
        return [Difference(field="action", before=before.action.value, after=after.action.value)]
    old, new = before.payload, after.payload
    if isinstance(old, AddressChange) and isinstance(new, AddressChange):
        return [
            Difference(field=name, before=None, after=None)
            for part, name in _PARTS.items()
            if getattr(old, part) != getattr(new, part)
        ]
    values: list[tuple[str, str | None, str | None]] = []
    if isinstance(old, Reattempt) and isinstance(new, Reattempt):
        values = [
            ("day", old.date.isoformat(), new.date.isoformat()),
            ("slot", old.slot.value, new.slot.value),
            ("note", old.note or None, new.note or None),
        ]
    elif isinstance(old, Return) and isinstance(new, Return):
        values = [("reason", _in_words(old.reason), _in_words(new.reason))]
    return [Difference(field=name, before=a, after=b) for name, a, b in values if a != b]


def _in_words(code: str) -> str:
    return code.lower().replace("_", " ")


def _result(write: Write) -> str:
    """The state of a write in plain words. Never a success without evidence."""
    if write.state == "REVIEW":
        known = "not done" if uncertain(write) is None else "result unknown"
        return f"{known}, a person has to check it"
    if write.state == "SUCCEEDED" and write.action is Action.PAYMENT_MODE:
        return "payment link sent, verified with the courier. That is no proof of a payment"
    return {
        "PENDING": "waiting to be sent",
        "IN_FLIGHT": "sent, waiting for the answer",
        "UNCERTAIN": "sent, but the result is not known yet",
        "SUCCEEDED": "verified with the courier",
        "FAILED": "not done",
        "CANCELLED": "not done, it was cancelled",
    }.get(write.state, "the result is open")


def _receipt(history: list[PastOffer], writes: list[Write]) -> Receipt | None:
    offer = next((each for each in reversed(history) if each.write_id is not None), None)
    if offer is None:
        return None
    write = next(each for each in writes if each.id == offer.write_id)
    ended = [each for each in history[: offer.number - 1] if each.status == "ended"]
    return Receipt(
        offer_number=offer.number,
        write_id=write.id,
        action=offer.action,
        change=offer.change,
        customer_turn=None if write.offer is None else write.offer.confirmed_turn,
        executed_by=None if write.actor == "ai" else person(write.actor),
        result=_result(write),
        verified=verified(write),
        verified_at=_ist(write.verified_at),
        after=EndedBefore(
            count=len(ended),
            offers=[
                EndedOffer(
                    number=each.number,
                    action=each.action,
                    ended_by=each.ended_by,
                    ended_why=each.ended_why,
                )
                for each in ended
            ],
        ),
    )


def _dispute(stored: _Stored) -> AttemptDispute | None:
    chat = stored.chat
    if chat is None or chat.attempt_disputed_at is None:
        return None
    event = next((each for each in stored.events if each.type == "attempt_disputed"), None)
    return AttemptDispute(
        at=to_ist(chat.attempt_disputed_at),
        turn=None if event is None else event.data.get("turn"),
        reason_from_courier=stored.case.reason_code,
        note=f"This is what the customer says. {NOT_VERIFIED}",
    )


def _change(source: Offer | Write) -> Change:
    payload = source.payload
    change = Change(summary=source.what)
    if isinstance(payload, Reattempt):
        change.date, change.slot, change.note = payload.date, payload.slot, payload.note or None
    elif isinstance(payload, AddressChange):
        change.changed_fields = list(source.changed)
    elif source.action is Action.PAYMENT_MODE:
        change.payment_mode = "payment_link"
    return change


def _chat(chat: Row[Any], *, over: bool) -> ChatBlock:
    return ChatBlock(
        conversation_id=chat.id,
        state=chat.state,
        owner="human" if chat.owner == "HUMAN" else "ai",
        operator=chat.operator_id,
        version=chat.version,
        language=chat.language,
        turns=chat.turns,
        unresolved_reason=chat.unresolved_reason,
        check_recipient=chat.recipient_changed_at is not None and not over,
        outcome=chat.outcome,
        opened_at=_ist(chat.opened_at),
        last_inbound_at=_ist(chat.last_inbound_at),
    )


def _opt_out(row: Row[Any], shipment_id: UUID) -> OptOutBlock:
    return OptOutBlock(
        at=to_ist(row.recorded_at),
        origin=row.origin,
        another_parcel=row.shipment_id != shipment_id,
        tms_sync=row.tms_sync,
    )


def _message(row: Row[Any], usage: list[Row[Any]]) -> MessageView:
    return MessageView(
        seq=row.seq,
        turn=row.turn,
        sender=row.sender,
        kind=row.kind,
        template=row.template,
        text=row.display_text,
        english=row.english if row.english != row.display_text else None,
        at=to_ist(row.created_at),
        delivery_state=row.delivery_state,
        ai_saw=_ai_saw(row, usage) if row.sender == "customer" else None,
    )


def _ai_saw(row: Row[Any], usage: list[Row[Any]]) -> AiView:
    """A masked copy is stored before we know if a model is needed. A call proves that it left."""
    if row.classifier_input is None:
        reason = row.classifier_skip_reason or ""
        note = _SKIPPED.get(reason, "Not sent.")
        return AiView(sent=False, text=None, providers=[], note=note)
    asked = [each for each in usage if each.turn == row.turn and each.provider is not None]
    if not asked:
        note = "Not sent. A masked copy was ready, but no model was asked."
        return AiView(sent=False, text=None, providers=[], note=note)
    used = any(each.error_category is None for each in asked)
    note = "This masked text was sent." if used else "This masked text was sent, without a result."
    providers = [each.provider for each in asked]
    text = safe_ai_text(row.classifier_input)
    covered = "[hidden]" in text
    return AiView(sent=True, text=text, covered=covered, providers=providers, note=note)


def _ist(moment: datetime | None) -> datetime | None:
    return None if moment is None else to_ist(moment)
