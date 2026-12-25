"""One change in three copies: what the customer chose, what we sent, what the courier shows.

The chat, the queue and the case all draw the same bill, so its rules stand only here:
- The courier's copy "shows" the change only when the write is SUCCEEDED. That needs evidence:
  the parcel as the courier returned it, with exactly the confirmed fields.
- "differs" needs a read that showed something else. No answer, or an old one, is "unknown".
- A change that was refused or never sent leaves no copy behind.
- After a STOP the bill is about the STOP and nothing else.

Of an address it says only that there is a new one. Reads only, with a few queries for a whole
page of cases.
"""

from collections import defaultdict
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import date as Day
from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel
from sqlalchemy import Row, and_, or_, select, tuple_
from sqlalchemy.ext.asyncio import AsyncConnection

from app.agent.records import payload_of
from app.clock import to_ist
from app.core.proposals import Ended
from app.core.rules import Payload, Reattempt, parse_payload
from app.crypto import Keyring
from app.db.models import Message, OptOut, Outbox, Proposal, Shipment
from app.outbox.effects import OTHER
from app.safety.suppression import covers_shipment
from app.tms.types import Action


class Choice(BaseModel):
    action: str
    date: Day | None = None
    slot: str | None = None


class CustomerCopy(BaseModel):
    state: Literal["none", "asked", "agreed", "stopped"] = "none"
    value: Choice | None = None
    before: Choice | None = None  # the offer that this one replaced
    words: str | None = None  # their own yes or STOP
    at: datetime | None = None


class BookingCopy(BaseModel):
    state: Literal["none", "ready", "sending", "sent"] = "none"
    value: Choice | None = None
    tries: int = 0
    key: str | None = None  # a short mark of the request, never the key itself
    at: datetime | None = None


class CourierCopy(BaseModel):
    state: Literal["none", "waiting", "unknown", "shows", "differs"] = "none"
    value: Choice | None = None  # null also when it shows something that we cannot name
    at: datetime | None = None


class Proof(BaseModel):
    customer: CustomerCopy = CustomerCopy()
    booking: BookingCopy = BookingCopy()
    courier: CourierCopy = CourierCopy()


@dataclass(frozen=True, slots=True)
class Subject:
    """Whose bill it is. `conversation_id` is None while nobody has written yet."""

    case_id: UUID
    shipment_id: UUID
    conversation_id: UUID | None


Words = Callable[[Row[Any]], str]
_STOP = Choice(action=Action.OPT_OUT.value)
_REPLACED = (Ended.REPLACED, Ended.CHANGED)
_NOT_DONE = ("FAILED", "CANCELLED")
_OPEN = ("PENDING", "IN_FLIGHT", "UNCERTAIN")


def masked(message: Row[Any]) -> str:
    return str(message.display_text)


def fingerprint(keyring: Keyring, write: Row[Any]) -> str:
    """A keyed digest, because a plain hash of a key would let others test a guess."""
    key = write.idempotency_key.encode()
    return f"…{keyring.payload_digest(write.tenant_id, 'key-fingerprint', key)[:6]}"


async def read_proofs(
    connection: AsyncConnection,
    keyring: Keyring,
    subjects: Iterable[Subject],
    *,
    words: Words = masked,
) -> dict[UUID, Proof]:
    """By case. `words` reads a message of the customer: masked for the desk, in full for them."""
    wanted = list(subjects)
    chats = [each.conversation_id for each in wanted if each.conversation_id is not None]
    shipments = [each.shipment_id for each in wanted]
    offers: dict[UUID, list[Row[Any]]] = defaultdict(list)
    query = select(Proposal).where(Proposal.conversation_id.in_(chats))
    for offer in await connection.execute(query.order_by(Proposal.created_at, Proposal.revision)):
        offers[offer.conversation_id].append(offer)
    writes: dict[UUID, list[Row[Any]]] = defaultdict(list)
    stops: dict[UUID, Row[Any]] = {}
    mine = or_(
        and_(Outbox.case_id.in_([each.case_id for each in wanted]), Outbox.action != "opt_out"),
        and_(Outbox.shipment_id.in_(shipments), Outbox.action == "opt_out"),
    )
    for row in await connection.execute(select(Outbox).where(mine).order_by(Outbox.created_at)):
        if row.action == Action.OPT_OUT:
            stops[row.shipment_id] = row
        else:
            writes[row.case_id].append(row)
    silent = await _opt_outs(connection, shipments)
    said = await _said(connection, chats, offers)

    proofs = {}
    for each in wanted:
        opt_out = silent.get(each.shipment_id)
        if opt_out is not None:
            stop, sent = said.get((each.conversation_id, "stop")), stops.get(each.shipment_id)
            own = opt_out.shipment_id == each.shipment_id
            proofs[each.case_id] = _stopped(keyring, opt_out, sent, stop, words, own=own)
            continue
        shown = offers[each.conversation_id] if each.conversation_id is not None else []
        proofs[each.case_id] = _change(keyring, shown, writes[each.case_id], said, words)
    return proofs


async def _opt_outs(connection: AsyncConnection, shipments: list[UUID]) -> dict[UUID, Row[Any]]:
    """The parcel's own opt-out first, then the one of the same customer on another parcel."""
    own = OptOut.shipment_id == Shipment.id
    rows = await connection.execute(
        select(OptOut, Shipment.id.label("silent_id"))
        .join(Shipment, covers_shipment())
        .where(Shipment.id.in_(shipments))
        .order_by(own, (OptOut.scope == "shipment"), OptOut.recorded_at.desc())
    )
    return {row.silent_id: row for row in rows}  # the last one wins


async def _said(
    connection: AsyncConnection, chats: list[UUID], offers: dict[UUID, list[Row[Any]]]
) -> dict[tuple[Any, Any], Row[Any]]:
    """The customer's messages with a yes, by chat and turn, and the one with the STOP."""
    turns = {
        (chat, turn)
        for chat, rows in offers.items()
        for row in rows
        if (turn := row.agreed_turn or row.confirmed_turn) is not None
    }
    acknowledged = await connection.execute(
        select(Message.conversation_id, Message.turn).where(
            Message.conversation_id.in_(chats), Message.kind == "stop_ack"
        )
    )
    stops = {(row.conversation_id, row.turn) for row in acknowledged}
    if not turns | stops:
        return {}
    found = await connection.execute(
        select(Message).where(
            Message.sender == "customer",
            tuple_(Message.conversation_id, Message.turn).in_(turns | stops),
        )
    )
    said: dict[tuple[Any, Any], Row[Any]] = {}
    for row in found:
        said[row.conversation_id, row.turn] = row
        if (row.conversation_id, row.turn) in stops:
            said[row.conversation_id, "stop"] = row
    return said


def _change(
    keyring: Keyring,
    offers: list[Row[Any]],
    writes: list[Row[Any]],
    said: dict[tuple[Any, Any], Row[Any]],
    words: Words,
) -> Proof:
    """The open offer, or else the newest change that was sent and not refused."""
    offer = next((row for row in offers if row.status == "PENDING"), None)
    write = None
    if offer is None:
        write = next((row for row in reversed(writes) if row.state not in _NOT_DONE), None)
        if write is None:
            return Proof()
        offer = next((row for row in offers if row.id == write.proposal_id), None)
    value = _offered(keyring, offer) if offer is not None else _sent(keyring, write)
    customer = CustomerCopy(state="asked", value=value)
    if offer is not None:
        customer.at = to_ist(offer.created_at)
        customer.before = _before(keyring, offers, offer, value)
        turn = offer.agreed_turn or offer.confirmed_turn
        yes = said.get((offer.conversation_id, turn))
        if yes is not None:
            customer.words, customer.at = words(yes), to_ist(yes.created_at)
        if turn is not None:
            customer.state = "agreed"
    if write is None:
        ready = customer.state == "agreed"  # a person made it, so a person has to send it
        booking = BookingCopy(state="ready", value=value) if ready else BookingCopy()
        return Proof(customer=customer, booking=booking)
    customer.state = "agreed"  # nothing is ever sent without a yes
    return Proof(
        customer=customer,
        booking=_booking(keyring, write, value),
        courier=_courier(write, value),
    )


def _stopped(
    keyring: Keyring,
    opt_out: Row[Any],
    write: Row[Any] | None,
    stop: Row[Any] | None,
    words: Words,
    *,
    own: bool,
) -> Proof:
    said = opt_out.recorded_at if stop is None else stop.created_at
    customer = CustomerCopy(
        state="stopped", value=_STOP, words=None if stop is None else words(stop), at=to_ist(said)
    )
    if not own:  # said about another parcel. The courier knows nothing about this one
        return Proof(customer=customer)
    if opt_out.origin == "tms":  # we learned it from the courier, so we sent nothing
        shows = CourierCopy(state="shows", value=_STOP, at=to_ist(opt_out.recorded_at))
        return Proof(customer=customer, courier=shows)
    if write is None:
        return Proof(customer=customer)
    return Proof(
        customer=customer,
        booking=_booking(keyring, write, _STOP),
        courier=_courier(write, _STOP),
    )


def _booking(keyring: Keyring, write: Row[Any], value: Choice | None) -> BookingCopy:
    if write.state not in _OPEN and not write.dispatches:
        return BookingCopy()  # it ended before it left
    return BookingCopy(
        state="sending" if write.state in _OPEN else "sent",
        value=value,
        tries=write.dispatches,
        key=fingerprint(keyring, write),
        at=to_ist(write.last_dispatched_at or write.created_at),
    )


def _courier(write: Row[Any], value: Choice | None) -> CourierCopy:
    if write.state == "SUCCEEDED":
        return CourierCopy(state="shows", value=value, at=to_ist(write.verified_at))
    if write.state == "REVIEW" and (seen := write.receipt) is not None:
        other = _other(seen)
        if seen.get("finding") == OTHER and (other is None or other != value):
            at = to_ist(datetime.fromisoformat(seen["read_at"]))
            return CourierCopy(state="differs", value=other, at=at)
        return CourierCopy(state="unknown")
    if write.ever_uncertain:
        return CourierCopy(state="unknown")
    if write.state == "REVIEW" and write.dispatches and write.failure in ("unresolved", "in_doubt"):
        return CourierCopy(state="unknown")
    return CourierCopy(state="waiting" if write.state == "IN_FLIGHT" else "none")


def _other(seen: dict[str, Any]) -> Choice | None:
    """What the courier has instead, when we can say it in one line."""
    if seen["status"] == "RTO_CONFIRMED":
        return Choice(action=Action.RTO.value)
    if seen["status"] == "REATTEMPT_SCHEDULED" and seen["next_attempt"] is not None:
        return Choice(action=Action.REATTEMPT.value, **seen["next_attempt"])
    return None


def _before(
    keyring: Keyring, offers: list[Row[Any]], offer: Row[Any], value: Choice
) -> Choice | None:
    """The offer right before, if the customer changed exactly this. It gets a pen stroke."""
    earlier = offers[: offers.index(offer)]
    if not earlier or earlier[-1].action != offer.action or earlier[-1].ended_by not in _REPLACED:
        return None
    before = _offered(keyring, earlier[-1])
    return before if before != value else None


def _offered(keyring: Keyring, offer: Row[Any]) -> Choice:
    action = Action(offer.action)
    raw = keyring.open(offer.payload, f"proposals.payload:{offer.id}")
    return choice_of(action, parse_payload(action, raw))


def _sent(keyring: Keyring, write: Row[Any] | None) -> Choice:
    payload = payload_of(keyring, write)
    assert write is not None and payload is not None  # noqa: S101, PT018 - no opt-out comes here
    return choice_of(Action(write.action), payload)


def choice_of(action: Action, payload: Payload) -> Choice:
    if isinstance(payload, Reattempt):
        return Choice(action=action.value, date=payload.date, slot=payload.slot.value)
    return Choice(action=action.value)
