"""Store the exact offer a customer was shown. A new one replaces the pending one."""

from datetime import datetime
from enum import StrEnum
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import Row, func, insert, select, update
from sqlalchemy.ext.asyncio import AsyncConnection

from app.core.rules import Payload, canonical_payload
from app.crypto import Keyring
from app.db.models import Conversation, Proposal
from app.tms.types import Action


class Ended(StrEnum):
    """Why an offer that nobody confirmed can no longer be confirmed."""

    REPLACED = "replaced"  # a newer offer stands in its place
    DECLINED = "declined"  # the customer said no
    CHANGED = "changed"  # the customer asked for something else
    HANDED_OVER = "handed_over"  # the automation left the chat to a person
    TAKEN_OVER = "taken_over"
    GIVEN_BACK = "given_back"
    STOPPED = "stopped"
    NEWER_FAILURE = "newer_failure"
    RECIPIENT_CHANGED = "recipient_changed"


async def withdraw_offer(
    connection: AsyncConnection, now: datetime, conversation_id: UUID, why: Ended
) -> None:
    """No later yes can confirm it. Callers hold shipment and conversation locks."""
    await connection.execute(
        update(Proposal)
        .where(Proposal.conversation_id == conversation_id, Proposal.status == "PENDING")
        .values(status="REVOKED", decided_at=now, ended_by=why)
    )


async def put_proposal(
    connection: AsyncConnection,
    keyring: Keyring,
    now: datetime,
    conversation: Row[Any],
    action: Action,
    payload: Payload,
    *,
    shown_message_id: UUID,
) -> tuple[UUID, str]:
    """Returns the proposal id and its digest. Callers hold shipment and conversation locks."""
    await connection.execute(
        update(Proposal)
        .where(Proposal.conversation_id == conversation.id, Proposal.status == "PENDING")
        .values(status="SUPERSEDED", decided_at=now, ended_by=Ended.REPLACED)
    )
    highest = await connection.scalar(
        select(func.max(Proposal.revision)).where(
            Proposal.case_id == conversation.case_id, Proposal.action == action
        )
    )
    proposal_id, raw = uuid4(), canonical_payload(payload)
    digest = keyring.payload_digest(conversation.tenant_id, action, raw)
    await connection.execute(
        insert(Proposal).values(
            id=proposal_id,
            tenant_id=conversation.tenant_id,
            shipment_id=conversation.shipment_id,
            case_id=conversation.case_id,
            conversation_id=conversation.id,
            action=action,
            revision=(highest or 0) + 1,
            payload=keyring.seal(raw, f"proposals.payload:{proposal_id}"),
            digest=digest,
            shown_turn=conversation.turns,
            shown_message_id=shown_message_id,
            status="PENDING",
            created_at=now,
        )
    )
    await connection.execute(
        update(Conversation)
        .where(Conversation.id == conversation.id)
        .values(state="AWAITING_CONFIRMATION", version=Conversation.version + 1, updated_at=now)
    )
    return proposal_id, digest
