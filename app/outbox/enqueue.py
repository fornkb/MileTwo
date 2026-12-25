"""Turn a confirmed proposal into exactly one stored write.

This is the only way to create a business write. The database backs it up: an outbox row
must point to a proposal with the same payload digest, and a second booking, return or
unsettled write for the shipment violates a unique index.
"""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import Row, and_, insert, or_, select, update
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from app.clock import Clock
from app.core.events import record_event
from app.core.locks import current_actor, lock_conversation, lock_shipment
from app.core.rules import (
    PayloadRefused,
    canonical_payload,
    is_unpaid_handover,
    parse_payload,
    why_not_now,
)
from app.core.tenants import load_brand_policy, load_tenant
from app.crypto import Keyring
from app.db.engine import short_transaction
from app.db.models import BLOCKING_STATES, UNSETTLED_STATES, Case, Conversation, Outbox, Proposal
from app.safety.suppression import is_suppressed
from app.tms.types import Action

FINAL_ACTIONS = (Action.REATTEMPT, Action.RTO)

RECIPIENT_CHANGED = "recipient_changed"
"""The TMS names another recipient since. The chat is suspended until a person has checked it."""


@dataclass(frozen=True, slots=True)
class Confirmation:
    """The customer's yes. The digest ties it to the exact text they were shown."""

    tenant_id: UUID
    conversation_id: UUID
    proposal_id: UUID
    digest: str
    turn: int
    actor: str = "ai"
    correlation_id: UUID | None = None


@dataclass(frozen=True, slots=True)
class GateFacts:
    """Everything locked and checked so far, for the caller's own last word."""

    connection: AsyncConnection
    shipment: Row[Any]
    conversation: Row[Any]
    case: Row[Any]
    proposal: Row[Any]


Gate = Callable[[GateFacts], Awaitable[str | None]]
"""Returns a reason code to refuse, or None. Runs inside the shipment transaction."""


@dataclass(frozen=True, slots=True)
class Enqueued:
    outbox_id: UUID
    created: bool  # False when this confirmation joined a write that already exists


@dataclass(frozen=True, slots=True)
class Refused:
    reason: str


async def enqueue_confirmed(
    engine: AsyncEngine, keyring: Keyring, clock: Clock, confirmation: Confirmation, gate: Gate
) -> Enqueued | Refused:
    async with short_transaction(engine) as connection:
        shipment_id = await connection.scalar(
            select(Conversation.shipment_id).where(
                Conversation.tenant_id == confirmation.tenant_id,
                Conversation.id == confirmation.conversation_id,
            )
        )
        if shipment_id is None:
            return Refused("unknown_conversation")
        shipment = await lock_shipment(connection, confirmation.tenant_id, shipment_id)
        conversation = await lock_conversation(
            connection, confirmation.tenant_id, confirmation.conversation_id
        )
        answer = await _decide(
            connection, keyring, clock, confirmation, shipment, conversation, gate
        )
        if isinstance(answer, Refused):
            await record_event(
                connection,
                "write_refused",
                tenant_id=confirmation.tenant_id,
                shipment_id=shipment_id,
                case_id=conversation.case_id,
                conversation_id=conversation.id,
                correlation_id=confirmation.correlation_id,
                actor=confirmation.actor,
                at=clock.now(),
                reason=answer.reason,
            )
        return answer


async def _decide(
    connection: AsyncConnection,
    keyring: Keyring,
    clock: Clock,
    confirmation: Confirmation,
    shipment: Row[Any],
    conversation: Row[Any],
    gate: Gate,
) -> Enqueued | Refused:
    now = clock.now()
    if await is_suppressed(connection, shipment):
        return Refused("suppressed")
    if conversation.recipient_changed_at is not None:
        return Refused(RECIPIENT_CHANGED)
    proposal = (
        await connection.execute(
            select(Proposal)
            .where(
                Proposal.id == confirmation.proposal_id,
                Proposal.conversation_id == conversation.id,
            )
            .with_for_update()
        )
    ).one_or_none()
    if proposal is None:
        return Refused("unknown_proposal")
    if proposal.digest != confirmation.digest:
        return Refused("digest_mismatch")
    if proposal.status == "CONFIRMED":
        # The same yes again: a lost reply, a double tap or two requests at once.
        existing = await connection.scalar(
            select(Outbox.id).where(Outbox.proposal_id == proposal.id)
        )
        return Enqueued(existing, created=False) if existing else Refused("not_pending")
    if proposal.status != "PENDING":
        return Refused("not_pending")
    if confirmation.turn <= proposal.shown_turn:
        return Refused("confirmed_before_shown")

    tenant = await load_tenant(connection, keyring, confirmation.tenant_id)
    case = (await connection.execute(select(Case).where(Case.id == proposal.case_id))).one()
    action = Action(proposal.action)
    if confirmation.actor != current_actor(conversation):
        return Refused("not_owner")
    if tenant.expired(now):
        return Refused("tenant_expired")
    if tenant.mode == "paused" and confirmation.actor == "ai":
        return Refused("paused")
    if shipment.active_case_id != proposal.case_id or case.status != "open":
        return Refused("case_not_active")
    if action not in (await load_brand_policy(connection, tenant.id, case.brand)).actions:
        return Refused("action_not_allowed")

    raw = keyring.open(proposal.payload, f"proposals.payload:{proposal.id}")
    if keyring.payload_digest(tenant.id, action, raw) != proposal.digest:
        return Refused("digest_mismatch")
    try:
        payload = parse_payload(action, raw)
    except PayloadRefused:
        return Refused("payload_invalid")
    if canonical_payload(payload) != raw:
        return Refused("payload_invalid")
    if (expired := why_not_now(payload, now)) is not None:
        return Refused(expired)
    if is_unpaid_handover(payload, case.payment_mode):
        return Refused("not_paid")
    if await blocking_write(connection, shipment.id, case.id, action) is not None:
        return Refused("conflicting_write")
    facts = GateFacts(connection, shipment, conversation, case, proposal)
    if (reason := await gate(facts)) is not None:
        return Refused(reason)
    return await _store(connection, keyring, confirmation, facts, raw, now=now)


async def blocking_write(
    connection: AsyncConnection, shipment_id: UUID, case_id: UUID, action: Action
) -> UUID | None:
    """An earlier write that makes this one unsafe. The unique indexes enforce the same."""
    rules = [
        and_(Outbox.state.in_(UNSETTLED_STATES), Outbox.action != Action.OPT_OUT),
        and_(Outbox.state.in_(BLOCKING_STATES), Outbox.case_id == case_id, Outbox.action == action),
    ]
    if action in FINAL_ACTIONS:
        rules.append(
            and_(
                Outbox.state.in_(BLOCKING_STATES),
                Outbox.action.in_(FINAL_ACTIONS),
                Outbox.guard_released_at.is_(None),
            )
        )
    return await connection.scalar(
        select(Outbox.id).where(Outbox.shipment_id == shipment_id, or_(*rules)).limit(1)
    )


async def _store(
    connection: AsyncConnection,
    keyring: Keyring,
    confirmation: Confirmation,
    facts: GateFacts,
    raw: bytes,
    *,
    now: Any,
) -> Enqueued:
    proposal, case = facts.proposal, facts.case
    outbox_id = uuid4()
    await connection.execute(
        update(Proposal)
        .where(Proposal.id == proposal.id)
        .values(
            status="CONFIRMED",
            confirmed_turn=confirmation.turn,
            confirmed_by=confirmation.actor,
            decided_at=now,
        )
    )
    await connection.execute(
        insert(Outbox).values(
            id=outbox_id,
            tenant_id=proposal.tenant_id,
            shipment_id=proposal.shipment_id,
            case_id=proposal.case_id,
            conversation_id=proposal.conversation_id,
            proposal_id=proposal.id,
            actor=confirmation.actor,
            action=proposal.action,
            revision=proposal.revision,
            payload=keyring.seal(raw, f"outbox.payload:{outbox_id}"),
            digest=proposal.digest,
            idempotency_key=keyring.idempotency_key(
                proposal.tenant_id, case.ndr_id, proposal.action, proposal.revision
            ),
            state="PENDING",
            passes=0,
            dispatches=0,
            ever_uncertain=False,
            created_at=now,
            updated_at=now,
            next_attempt_at=now,
            lease_fence=0,
        )
    )
    await connection.execute(
        update(Conversation)
        .where(Conversation.id == proposal.conversation_id)
        .values(state="WRITING", version=Conversation.version + 1, updated_at=now)
    )
    await record_event(
        connection,
        "write_enqueued",
        tenant_id=proposal.tenant_id,
        shipment_id=proposal.shipment_id,
        case_id=proposal.case_id,
        conversation_id=proposal.conversation_id,
        outbox_id=outbox_id,
        correlation_id=confirmation.correlation_id,
        actor=confirmation.actor,
        at=now,
        action=proposal.action,
        revision=proposal.revision,
    )
    return Enqueued(outbox_id, created=True)
