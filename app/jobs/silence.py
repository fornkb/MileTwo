"""What happens when a customer does not answer: one reminder, then the desk.

The handover is planned from the moment the reminder was really delivered, not from the
time it was due. So a host that slept for two hours still gives the customer a full hour.
"""

from collections.abc import Callable
from datetime import datetime, timedelta
from typing import Any
from uuid import UUID

from sqlalchemy import Row, select, update
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from app.clock import Clock
from app.core.events import record_event
from app.core.locks import lock_conversation, lock_shipment
from app.core.messages import add_message
from app.core.tenants import Source, load_brand_policy, load_tenant
from app.crypto import Keyring
from app.db.engine import short_transaction
from app.db.lease import LeaseToken, assert_fence
from app.db.models import Case, Conversation, Job, Message
from app.jobs.quiet import QuietHours
from app.jobs.store import add_job, finish_job, postpone_job
from app.language.types import Language
from app.safety.suppression import is_suppressed

REMINDER, HANDOVER = "reminder", "handover"
PAUSE_RECHECK = timedelta(minutes=15)

ReminderText = Callable[[str, Language, str], str]
"""(brand, language, tone) -> text. See app/agent/wording.py."""


async def opener_delivered(
    connection: AsyncConnection, conversation: Row[Any], now: datetime, *, remind_after: timedelta
) -> None:
    """Call in the transaction that marks the opener as delivered."""
    if conversation.source != "eval":
        await _plan(connection, REMINDER, conversation, now, remind_after)


async def cancel_silence_jobs(
    connection: AsyncConnection, conversation_id: UUID, now: datetime
) -> None:
    """Any customer message ends the silence. Call in the transaction that stores it."""
    await connection.execute(
        update(Job)
        .where(
            Job.conversation_id == conversation_id,
            Job.kind.in_((REMINDER, HANDOVER)),
            Job.done_at.is_(None),
        )
        .values(done_at=now, result="answered")
    )


async def fast_forward(engine: AsyncEngine, clock: Clock, conversation_id: UUID) -> bool:
    """For the public demo: this one synthetic chat waits no longer for its next silence job.

    The job then runs like any other, with every check. False when nothing was waiting.
    """
    now = clock.now()
    async with short_transaction(engine) as connection:
        moved = await connection.execute(
            update(Job)
            .where(
                Job.conversation_id == conversation_id,
                Job.conversation_id.in_(
                    select(Conversation.id).where(Conversation.source == Source.DEMO)
                ),
                Job.kind.in_((REMINDER, HANDOVER)),
                Job.done_at.is_(None),
                Job.due_at > now,
            )
            .values(due_at=now)
        )
        return moved.rowcount > 0


class SilenceJobs:
    def __init__(
        self,
        engine: AsyncEngine,
        keyring: Keyring,
        clock: Clock,
        *,
        handover_after: timedelta,
        text: ReminderText,
        quiet: QuietHours | None = None,
    ) -> None:
        self._engine = engine
        self._keyring = keyring
        self._clock = clock
        self._handover_after = handover_after
        self._text = text
        self._quiet = quiet

    async def remind(self, job: Row[Any], leader: LeaseToken) -> None:
        async with short_transaction(self._engine) as connection:
            conversation = await self._still_silent(connection, job, leader)
            if conversation is None:
                return
            now = self._clock.now()
            if self._quiet is not None and conversation.source == Source.PILOT:
                ends = self._quiet.ends_after(now)
                if ends is not None:
                    await postpone_job(connection, job, ends)
                    return
            brand = (
                await connection.execute(select(Case.brand).where(Case.id == conversation.case_id))
            ).scalar_one()
            tone = (await load_brand_policy(connection, conversation.tenant_id, brand)).tone
            language = Language(conversation.language or Language.ENGLISH)
            text = self._text(brand, language, tone)
            await add_message(
                connection,
                self._keyring,
                conversation,
                sender="ai",
                kind="reminder",
                template="reminder",
                text=text,
                display_text=text,
                english=self._text(brand, Language.ENGLISH, tone),
                delivery_state="delivered",
                now=now,
            )
            tenant = await load_tenant(connection, self._keyring, conversation.tenant_id)
            after = tenant.hand_over_after or self._handover_after
            await _plan(connection, HANDOVER, conversation, now, after)
            await finish_job(connection, job, "sent", now)
            await _note(connection, "reminder_sent", conversation, now)

    async def hand_over(self, job: Row[Any], leader: LeaseToken) -> None:
        async with short_transaction(self._engine) as connection:
            conversation = await self._still_silent(connection, job, leader)
            if conversation is None:
                return
            now = self._clock.now()
            reminded = await connection.scalar(
                select(Message.id).where(
                    Message.conversation_id == conversation.id,
                    Message.kind == "reminder",
                    Message.delivery_state == "delivered",
                )
            )
            if reminded is None:
                await finish_job(connection, job, "not_reminded", now)
                return
            await connection.execute(
                update(Conversation)
                .where(Conversation.id == conversation.id)
                .values(
                    state="NEEDS_HUMAN",
                    unresolved_reason="no_reply",
                    version=Conversation.version + 1,
                    updated_at=now,
                )
            )
            await finish_job(connection, job, "handed_over", now)
            await _note(connection, "handed_over", conversation, now, reason="no_reply")

    async def _still_silent(
        self, connection: AsyncConnection, job: Row[Any], leader: LeaseToken
    ) -> Row[Any] | None:
        """Everything is read again under the locks. None means the job has been dealt with."""
        await assert_fence(connection, leader)
        now = self._clock.now()
        shipment = await lock_shipment(connection, job.tenant_id, job.shipment_id)
        conversation = await lock_conversation(connection, job.tenant_id, job.conversation_id)
        tenant = await load_tenant(connection, self._keyring, job.tenant_id)
        case_status = await connection.scalar(
            select(Case.status).where(Case.id == conversation.case_id)
        )
        reason = None
        if await is_suppressed(connection, shipment):
            reason = "suppressed"
        elif conversation.recipient_changed_at is not None:
            reason = "recipient_changed"
        elif conversation.last_inbound_at is not None:
            reason = "answered"
        elif conversation.owner != "AI":
            reason = "human_owner"
        elif conversation.state != "OPENED":
            reason = "state_changed"
        elif case_status != "open" or shipment.active_case_id != conversation.case_id:
            reason = "case_not_active"
        elif tenant.expired(now) or tenant.source == "eval":
            reason = "not_allowed"
        if reason is not None:
            await finish_job(connection, job, reason, now)
            return None
        if tenant.mode == "paused":
            await postpone_job(connection, job, now + PAUSE_RECHECK)
            return None
        return conversation


async def _plan(
    connection: AsyncConnection,
    kind: str,
    conversation: Row[Any],
    now: datetime,
    after: timedelta,
) -> None:
    await add_job(
        connection,
        kind,
        tenant_id=conversation.tenant_id,
        dedupe_key=str(conversation.id),
        shipment_id=conversation.shipment_id,
        conversation_id=conversation.id,
        due_at=now + after,
        now=now,
    )


async def _note(
    connection: AsyncConnection,
    event: str,
    conversation: Row[Any],
    now: datetime,
    reason: str | None = None,
) -> None:
    await record_event(
        connection,
        event,
        tenant_id=conversation.tenant_id,
        shipment_id=conversation.shipment_id,
        case_id=conversation.case_id,
        conversation_id=conversation.id,
        actor="worker",
        at=now,
        reason=reason,
    )
