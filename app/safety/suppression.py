"""STOP: one resolver that everything asks, and one place that records it.

Scope:
- Always the shipment, (tenant, AWB), across every failed delivery and every restart.
- For real traffic also the customer, by TMS customer ID or by phone digest, across parcels.
- Sandbox and evaluation tenants: a phone never identifies a person there. The sandbox gives
  every NDR it creates the same phone (E16), so one STOP would silence unrelated customers.
  A customer ID, if the TMS ever sends one, still counts.

The server picks the scope from the traffic source when the shipment is imported. The
database refuses a pilot tenant with the narrower scope. No client input can change it.
"""

from dataclasses import dataclass
from datetime import datetime
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import ColumnElement, Row, String, case, cast, exists, or_, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncConnection

from app.core.events import record_event
from app.core.proposals import Ended
from app.core.rules import OptOutRequest, canonical_payload
from app.crypto import Keyring, normalize_phone
from app.db.models import (
    CLOSED_CONVERSATION_STATES,
    Case,
    Conversation,
    Job,
    Message,
    OptOut,
    Outbox,
    Proposal,
    Shipment,
)
from app.tms.types import Action, Customer, ShipmentView


@dataclass(frozen=True, slots=True)
class Identity:
    """Digests that prove who the customer is. None means unproven."""

    customer: str | None
    phone: str | None


@dataclass(frozen=True, slots=True)
class Stopped:
    acknowledge: bool  # True exactly once. The caller sends the one acknowledgement
    opt_out_id: UUID | None  # the TMS write to send now. None if the TMS already knew


def identify(
    keyring: Keyring, tenant_id: UUID, customer: Customer, *, phone_is_proof: bool
) -> Identity:
    phone = normalize_phone(customer.phone) if phone_is_proof else None
    return Identity(
        customer=keyring.contact_subject(tenant_id, "customer", customer.customer_id)
        if customer.customer_id
        else None,
        phone=keyring.contact_subject(tenant_id, "phone", phone) if phone else None,
    )


async def is_suppressed(connection: AsyncConnection, shipment: Row[Any]) -> bool:
    """The only question to ask before contacting a customer or starting an action."""
    return shipment.id in await suppressed_among(connection, [shipment.id])


def covers_shipment() -> ColumnElement[bool]:
    """Does this OptOut row silence this Shipment row? The whole STOP policy, for any query."""
    return (OptOut.tenant_id == Shipment.tenant_id) & or_(
        (OptOut.scope == "shipment") & (OptOut.subject == cast(Shipment.id, String)),
        (OptOut.scope == "customer") & (OptOut.subject == Shipment.customer_subject),
        (OptOut.scope == "phone") & (OptOut.subject == Shipment.phone_subject),
    )


async def suppressed_among(connection: AsyncConnection, shipment_ids: list[UUID]) -> set[UUID]:
    """The same question for many shipments."""
    rows = await connection.execute(
        select(Shipment.id)
        .join(OptOut, covers_shipment())
        .where(Shipment.id.in_(shipment_ids))
        .distinct()
    )
    return set(rows.scalars())


async def record_stop(
    connection: AsyncConnection,
    keyring: Keyring,
    now: datetime,
    shipment: Row[Any],
    *,
    origin: str,
    conversation_id: UUID | None = None,
) -> Stopped:
    """Suppress first, then cancel everything unstarted. The caller holds lock_shipment.

    A request that is already on its way cannot be recalled. It is checked silently later.
    """
    already = await is_suppressed(connection, shipment)
    acknowledge = origin == "customer" and not already
    told_by_tms = origin == "tms"
    scopes = [("shipment", str(shipment.id))]
    scopes += [("customer", shipment.customer_subject)] if shipment.customer_subject else []
    scopes += [("phone", shipment.phone_subject)] if shipment.phone_subject else []
    created = (
        await connection.execute(
            insert(OptOut)
            .values(
                [
                    {
                        "tenant_id": shipment.tenant_id,
                        "scope": scope,
                        "subject": subject,
                        "shipment_id": shipment.id,
                        "origin": origin,
                        "recorded_at": now,
                        "ack_reserved_at": now if acknowledge and scope == "shipment" else None,
                        "tms_sync": "queued" if scope == "shipment" and not told_by_tms else "none",
                    }
                    for scope, subject in scopes
                ]
            )
            .on_conflict_do_nothing()
            .returning(OptOut.scope)
        )
    ).all()
    if created:
        await record_event(
            connection,
            "opt_out_recorded",
            tenant_id=shipment.tenant_id,
            shipment_id=shipment.id,
            case_id=shipment.active_case_id,
            conversation_id=conversation_id,
            actor=origin,
            at=now,
            count=len(created),
        )
    await _cancel_unstarted(connection, now, shipment, conversation_id)
    opt_out_id = None
    if not told_by_tms:
        opt_out_id = await _queue_opt_out(connection, keyring, now, shipment, origin)
    return Stopped(acknowledge, opt_out_id)


async def heed_tms_stop(
    connection: AsyncConnection,
    keyring: Keyring,
    now: datetime,
    shipment: Row[Any],
    view: ShipmentView,
) -> bool:
    """For everybody who has just read a parcel, whatever for. The caller holds lock_shipment.

    True: the TMS knows an opt-out that we did not have for this parcel. From now on we are
    silent too. A STOP of the same customer elsewhere is not enough, because the recipient of
    this parcel can change.
    """
    known = exists().where(
        OptOut.tenant_id == shipment.tenant_id,
        OptOut.scope == "shipment",
        OptOut.subject == str(shipment.id),
    )
    if not view.opted_out or await connection.scalar(select(known)):
        return False
    await record_stop(connection, keyring, now, shipment, origin="tms")
    return True


async def _cancel_unstarted(
    connection: AsyncConnection, now: datetime, shipment: Row[Any], conversation_id: UUID | None
) -> None:
    await connection.execute(
        update(Outbox)
        .where(
            Outbox.shipment_id == shipment.id,
            Outbox.action != Action.OPT_OUT,
            Outbox.state == "PENDING",
        )
        .values(state="CANCELLED", failure="suppressed", updated_at=now)
    )
    await connection.execute(
        update(Proposal)
        .where(Proposal.shipment_id == shipment.id, Proposal.status == "PENDING")
        .values(status="REVOKED", decided_at=now, ended_by=Ended.STOPPED)
    )
    await connection.execute(
        update(Conversation)
        .where(
            Conversation.shipment_id == shipment.id,
            Conversation.state != "OPTED_OUT",
            or_(
                Conversation.state.not_in(CLOSED_CONVERSATION_STATES),
                Conversation.id == conversation_id,
            ),
        )
        .values(
            state="OPTED_OUT",
            # A booking that was already verified stays on record.
            outcome=case((Conversation.outcome.is_(None), "opted_out"), else_=Conversation.outcome),
            draft=None,
            version=Conversation.version + 1,
            updated_at=now,
        )
    )
    mine = select(Conversation.id).where(Conversation.shipment_id == shipment.id)
    await connection.execute(
        update(Message)
        .where(
            Message.conversation_id.in_(mine),
            Message.delivery_state == "queued",
            Message.kind != "stop_ack",  # promised by the first STOP, wherever the next is from
        )
        .values(delivery_state="cancelled")
    )
    await connection.execute(
        update(Job)
        .where(Job.shipment_id == shipment.id, Job.done_at.is_(None))
        .values(done_at=now, result="suppressed")
    )


async def _queue_opt_out(
    connection: AsyncConnection,
    keyring: Keyring,
    now: datetime,
    shipment: Row[Any],
    origin: str,
) -> UUID:
    ndr_id = await connection.scalar(select(Case.ndr_id).where(Case.id == shipment.active_case_id))
    if ndr_id is None:
        raise RuntimeError("a shipment without a case cannot be opted out")
    new_id, payload = uuid4(), canonical_payload(OptOutRequest())
    await connection.execute(
        insert(Outbox)
        .values(
            id=new_id,
            tenant_id=shipment.tenant_id,
            shipment_id=shipment.id,
            case_id=shipment.active_case_id,
            conversation_id=None,
            proposal_id=None,
            actor=origin,
            action=Action.OPT_OUT,
            revision=1,
            payload=keyring.seal(payload, f"outbox.payload:{new_id}"),
            digest=keyring.payload_digest(shipment.tenant_id, Action.OPT_OUT, payload),
            idempotency_key=keyring.idempotency_key(shipment.tenant_id, ndr_id, Action.OPT_OUT, 1),
            state="PENDING",
            passes=0,
            dispatches=0,
            ever_uncertain=False,
            created_at=now,
            updated_at=now,
            next_attempt_at=now,
            lease_fence=0,
        )
        .on_conflict_do_nothing()
    )
    existing = await connection.scalar(
        select(Outbox.id).where(Outbox.shipment_id == shipment.id, Outbox.action == Action.OPT_OUT)
    )
    if existing is None:
        raise RuntimeError("the opt-out write was not stored")
    return existing
