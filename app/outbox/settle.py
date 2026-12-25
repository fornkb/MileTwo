"""The only place that ends a write.

It updates the write, the case and the conversation together, and queues at most one message
for the customer. The message is unique per write, so a crash or a second worker cannot tell
the customer twice. Nothing is queued after STOP or once somebody else owns the chat.
"""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Any
from uuid import UUID

from sqlalchemy import Row, select, update
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from app.clock import Clock
from app.core.events import record_event
from app.core.locks import current_actor, lock_conversation, lock_shipment
from app.core.messages import add_message, message_context
from app.core.rules import Payload
from app.core.tenants import is_paused
from app.crypto import Keyring
from app.db.engine import short_transaction
from app.db.models import Case, Conversation, Message, OptOut, Outbox, Shipment
from app.language.types import Language
from app.outbox.enqueue import FINAL_ACTIONS, RECIPIENT_CHANGED
from app.safety.suppression import is_suppressed
from app.tms.types import Action


class Ending(StrEnum):
    SUCCEEDED = "SUCCEEDED"  # verified on the TMS
    FAILED = "FAILED"  # proven not to have happened, so a new proposal is allowed. Never by age
    CANCELLED = "CANCELLED"  # never sent
    REVIEW = "REVIEW"  # needs a person. Keeps blocking a second write


CUSTOMER_CHANGED = "customer_changed"
"""The customer took their yes back. On an open write it means: check it, never send it again."""

CONFLICT = "conflicting_evidence"
"""The courier shows something else than what we sent."""

IN_DOUBT = "in_doubt"
"""It may have happened, and we may not send it again to find out. Only a person can."""

DONE_AFTER_TAKEOVER = "done_after_takeover"
"""A change was proven while a person took the chat over. The customer has not heard of it."""

PROVEN_LATE = "proven_late"
CHANGE_AFTER_OUTCOME = "change_after_outcome"
"""A change that ended in doubt was found on the TMS later. The customer has not heard of it."""

OutcomeText = Callable[[Action, Payload, Ending, str | None], tuple[str, str]]
"""(action, payload, ending, language) -> (template name, text). See app/agent/wording.py."""


@dataclass(frozen=True, slots=True)
class OpenWrite:
    """A write and everything above it, locked in order."""

    shipment: Row[Any]
    conversation: Row[Any] | None
    write: Row[Any]


async def lock_write(connection: AsyncConnection, outbox_id: UUID) -> OpenWrite:
    ids = (
        await connection.execute(
            select(Outbox.tenant_id, Outbox.shipment_id, Outbox.conversation_id).where(
                Outbox.id == outbox_id
            )
        )
    ).one()
    shipment = await lock_shipment(connection, ids.tenant_id, ids.shipment_id)
    conversation = (
        await lock_conversation(connection, ids.tenant_id, ids.conversation_id)
        if ids.conversation_id is not None
        else None
    )
    write = (
        await connection.execute(select(Outbox).where(Outbox.id == outbox_id).with_for_update())
    ).one()
    return OpenWrite(shipment, conversation, write)


async def settle(
    connection: AsyncConnection,
    keyring: Keyring,
    now: datetime,
    locked: OpenWrite,
    ending: Ending,
    payload: Payload,
    *,
    reason: str | None,
    text: OutcomeText,
    http_status: int | None = None,
    receipt: dict[str, Any] | None = None,
) -> None:
    write, action = locked.write, Action(locked.write.action)
    await connection.execute(
        update(Outbox)
        .where(Outbox.id == write.id)
        .values(
            state=ending,
            failure=reason,
            http_status=http_status or write.http_status,
            receipt=receipt,
            verified_at=now if ending is Ending.SUCCEEDED else None,
            lease_owner=None,
            lease_expires_at=None,
            updated_at=now,
        )
    )
    suppressed = await is_suppressed(connection, locked.shipment)
    if action is Action.OPT_OUT:
        await _record_sync(connection, now, write, synced=ending is Ending.SUCCEEDED)
    else:
        await _close_case(connection, now, write, action, ending)
        await _close_chat(
            connection, keyring, now, locked, ending, payload, reason, text, suppressed=suppressed
        )
    await connection.execute(
        update(Shipment)
        .where(Shipment.id == write.shipment_id)
        .values(version=Shipment.version + 1, updated_at=now)
    )
    landed_after_stop = suppressed and ending is Ending.SUCCEEDED and action is not Action.OPT_OUT
    await record_event(
        connection,
        "effect_after_stop" if landed_after_stop else f"write_{ending.lower()}",
        tenant_id=write.tenant_id,
        shipment_id=write.shipment_id,
        case_id=write.case_id,
        conversation_id=write.conversation_id,
        outbox_id=write.id,
        actor="worker",
        at=now,
        action=action.value,
        reason=reason,
        dispatches=write.dispatches,
        passes=write.passes,
        http_status=http_status,
    )


async def _record_sync(
    connection: AsyncConnection, now: datetime, write: Row[Any], *, synced: bool
) -> None:
    await connection.execute(
        update(OptOut)
        .where(
            OptOut.tenant_id == write.tenant_id,
            OptOut.scope == "shipment",
            OptOut.subject == str(write.shipment_id),
        )
        .values(tms_sync="synced" if synced else "alert", synced_at=now if synced else None)
    )


async def _close_case(
    connection: AsyncConnection, now: datetime, write: Row[Any], action: Action, ending: Ending
) -> None:
    status = {Ending.SUCCEEDED: "resolved", Ending.REVIEW: "review"}.get(ending)
    if status is None or (ending is Ending.SUCCEEDED and action not in FINAL_ACTIONS):
        return
    await connection.execute(
        update(Case).where(Case.id == write.case_id).values(status=status, updated_at=now)
    )


async def _close_chat(
    connection: AsyncConnection,
    keyring: Keyring,
    now: datetime,
    locked: OpenWrite,
    ending: Ending,
    payload: Payload,
    reason: str | None,
    text: OutcomeText,
    *,
    suppressed: bool,
) -> None:
    """Move the chat on and queue the one message about this write."""
    conversation, action = locked.conversation, Action(locked.write.action)
    if conversation is None or conversation.state != "WRITING":
        return
    final = ending is Ending.SUCCEEDED and action in FINAL_ACTIONS
    taken = current_actor(conversation) != locked.write.actor
    suspended = conversation.recipient_changed_at is not None  # it may be another person now
    refused = CUSTOMER_CHANGED in (reason, conversation.unresolved_reason)
    # The customer wrote during this write, and nobody has answered that yet.
    unanswered = None if refused else conversation.unresolved_reason
    # The automation cannot ask what to do instead, so that is up to a person.
    paused = (
        conversation.owner == "AI"
        and ending in (Ending.FAILED, Ending.CANCELLED)
        and await is_paused(connection, conversation.tenant_id)
    )
    # The courier is not to blame for a write that the customer refused.
    told = Ending.CANCELLED if refused and ending is Ending.FAILED else ending
    if paused:
        told = Ending.REVIEW
    template, words = text(action, payload, told, conversation.language)
    changes: dict[str, Any] = {"state": "COLLECTING", "unresolved_reason": None}
    if suppressed:
        # The STOP came from another parcel of this customer and did not touch this chat.
        changes = {"state": "OPTED_OUT", "outcome": action.value if final else "opted_out"}
    elif suspended:
        changes = {"state": "NEEDS_HUMAN", "unresolved_reason": RECIPIENT_CHANGED}
        if final:
            changes |= {"outcome": action.value, "resolved_at": now}
    elif ending is Ending.REVIEW:
        # The no is kept, because a later look can still prove that it was booked.
        kept = CUSTOMER_CHANGED if refused else reason
        changes = {"state": "NEEDS_HUMAN", "unresolved_reason": kept}
    elif final:
        changes = {"state": "RESOLVED", "outcome": action.value, "resolved_at": now}
        if refused:  # the change of mind came too late, so a person has to look at it
            changes |= {"state": "NEEDS_HUMAN", "unresolved_reason": CHANGE_AFTER_OUTCOME}
        elif taken:  # nobody told the customer, so the person who took over has to
            changes |= {"state": "NEEDS_HUMAN", "unresolved_reason": DONE_AFTER_TAKEOVER}
        elif unanswered is not None:
            changes["state"] = "NEEDS_HUMAN"
    elif conversation.owner == "HUMAN":
        untold = DONE_AFTER_TAKEOVER if taken else None
        reason_now = (untold or unanswered) if ending is Ending.SUCCEEDED else "not_done"
        changes = {"state": "NEEDS_HUMAN", "unresolved_reason": reason_now}
    elif paused:
        changes = {"state": "NEEDS_HUMAN", "unresolved_reason": "paused"}
    elif unanswered is not None:
        changes = {"state": "NEEDS_HUMAN", "unresolved_reason": unanswered}
    elif ending is Ending.FAILED:
        changes["last_question"] = template  # it asks for something else
    await connection.execute(
        update(Conversation)
        .where(Conversation.id == conversation.id)
        .values(**changes, version=Conversation.version + 1, updated_at=now)
    )
    if suppressed or suspended or taken:
        return
    if refused and ending is Ending.CANCELLED and not paused:
        return  # never sent, and the answer to their "no" is on its way
    await add_message(
        connection,
        keyring,
        conversation,
        sender="ai" if locked.write.actor == "ai" else "operator",
        kind="outcome",
        template=template,
        text=words,
        display_text=words,
        english=text(action, payload, told, Language.ENGLISH)[1],
        outbox_id=locked.write.id,
        delivery_state="queued",
        now=now,
    )


async def take_outcome(
    engine: AsyncEngine, keyring: Keyring, clock: Clock, outbox_id: UUID
) -> str | None:
    """The one customer message for this write, checked again at the moment of delivery.

    A repeated call returns the same text, so a lost HTTP response can be collected again.
    After STOP it returns nothing, delivered before or not.
    """
    async with short_transaction(engine) as connection:
        locked = await lock_write(connection, outbox_id)
        message = (
            await connection.execute(
                select(Message).where(Message.outbox_id == outbox_id, Message.kind == "outcome")
            )
        ).one_or_none()
        if (
            message is None
            or message.delivery_state == "cancelled"
            or locked.conversation is None
            or locked.conversation.recipient_changed_at is not None
            or await is_suppressed(connection, locked.shipment)
        ):
            return None
        if message.delivery_state == "queued":
            if current_actor(locked.conversation) != locked.write.actor:
                return None
            now = clock.now()
            await connection.execute(
                update(Message)
                .where(Message.id == message.id)
                .values(delivery_state="delivered", delivered_at=now)
            )
            await record_event(
                connection,
                "outcome_delivered",
                tenant_id=message.tenant_id,
                shipment_id=locked.shipment.id,
                conversation_id=message.conversation_id,
                outbox_id=outbox_id,
                actor=locked.write.actor,
                at=now,
                code=message.template,
            )
        return keyring.open(message.body, message_context(message.id)).decode()


async def drop_outcome(engine: AsyncEngine, outbox_id: UUID) -> None:
    """The customer may not get this result any more, for example after a STOP elsewhere."""
    async with short_transaction(engine) as connection:
        await connection.execute(
            update(Message)
            .where(
                Message.outbox_id == outbox_id,
                Message.kind == "outcome",
                Message.delivery_state == "queued",
            )
            .values(delivery_state="cancelled")
        )
