"""Look again at a change that ended in doubt. It only reads and can never send.

Two callers: a person who presses "Verify now", and a judge's chat that asks again after we
could not read the result. One read of the parcel is compared with the snapshot from before
our first request, by the same rules as in app/outbox/dispatch.py:
- The TMS shows exactly our change: it is proven, and the write ends as SUCCEEDED.
- Anything else proves nothing, because a read can be behind. The write stays in REVIEW and
  keeps blocking a second one.
"""

from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum
from typing import Any
from uuid import UUID

from sqlalchemy import Row, select, update
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from app.clock import Clock
from app.core.events import record_event
from app.core.rules import Payload, parse_payload
from app.core.tenants import Source, TenantContext, load_tenant
from app.crypto import Keyring
from app.db.engine import repeat_lost_races, short_transaction
from app.db.models import CLOSED_CONVERSATION_STATES, Case, Conversation, Message, Outbox, Shipment
from app.outbox.effects import Verdict, compare, fields_match, receipt, seen_instead
from app.outbox.enqueue import FINAL_ACTIONS, RECIPIENT_CHANGED
from app.outbox.settle import (
    CHANGE_AFTER_OUTCOME,
    CONFLICT,
    CUSTOMER_CHANGED,
    IN_DOUBT,
    PROVEN_LATE,
    Ending,
    OpenWrite,
    OutcomeText,
    lock_write,
    settle,
)
from app.safety.suppression import heed_tms_stop
from app.tms.client import TmsClient
from app.tms.types import Action, Lane, ShipmentView, TmsReadFailed

_LOOKED_AT = frozenset({CONFLICT, IN_DOUBT, "unresolved"})
"""These ended after the TMS had answered, or after half an hour. A person decides."""

_WOULD_SHOW_BY = timedelta(seconds=30)  # the same wait as in app/outbox/dispatch.py


class Finding(StrEnum):
    PROVEN = "proven"  # the TMS shows exactly this change
    UNCHANGED = "unchanged"  # it shows the parcel as before. That is no proof of a failure
    DIFFERENT = "different"  # it shows something else
    NOT_READABLE = "not_readable"
    NOT_IN_DOUBT = "not_in_doubt"  # it has ended, still runs, or never left


@dataclass(frozen=True, slots=True)
class Checked:
    finding: Finding
    at: datetime
    retry_after: float | None = None  # only when the TMS asked us to wait
    late: bool = False  # so long after the request that it would show by now


@dataclass(frozen=True, slots=True)
class _Doubt:
    write: Row[Any]
    awb: str
    tenant: TenantContext
    payload: Payload


class Rechecks:
    def __init__(
        self,
        engine: AsyncEngine,
        client: TmsClient,
        keyring: Keyring,
        clock: Clock,
        *,
        text: OutcomeText,
    ) -> None:
        self._engine = engine
        self._client = client
        self._keyring = keyring
        self._clock = clock
        self._text = text

    async def is_unread(self, outbox_id: UUID, *, within: timedelta) -> bool:
        """A request may have worked, and since then the TMS did not let us read the parcel.

        After `within` this is no longer a question of waiting. Then a person has to look.
        """
        async with short_transaction(self._engine) as connection:
            write = (await connection.execute(select(Outbox).where(Outbox.id == outbox_id))).one()
        return bool(
            write.state == Ending.REVIEW
            and write.ever_uncertain
            and write.failure not in _LOOKED_AT
            and self._clock.now() - write.created_at < within
        )

    async def look(
        self,
        outbox_id: UUID,
        *,
        lane: Lane,
        deadline: float,
        actor: str = "worker",
        tenant_id: UUID | None = None,
    ) -> Checked:
        """`tenant_id` limits it to the parcels of one tenant. Raises LookupError for others."""
        doubt = await self._load(outbox_id, tenant_id)
        if doubt is None:
            return Checked(Finding.NOT_IN_DOUBT, self._clock.now())
        try:
            view = await self._client.shipment(
                doubt.tenant.credential, doubt.awb, lane=lane, deadline=deadline, attempts=2
            )
        except TmsReadFailed as error:
            async with short_transaction(self._engine) as connection:
                await _put_on_record(
                    connection, doubt.write, Finding.NOT_READABLE, actor, self._clock.now()
                )
            return Checked(Finding.NOT_READABLE, self._clock.now(), error.retry_after)

        async def once() -> Finding:
            return await self._judge(doubt, view, actor)

        finding = await repeat_lost_races(self._clock, self._clock.monotonic() + 5, once)
        now, sent = self._clock.now(), doubt.write.last_dispatched_at
        late = sent is not None and now - sent >= _WOULD_SHOW_BY
        return Checked(finding, now, late=late)

    async def _load(self, outbox_id: UUID, tenant_id: UUID | None) -> _Doubt | None:
        async with short_transaction(self._engine) as connection:
            query = select(Outbox, Shipment.awb).join(Shipment, Shipment.id == Outbox.shipment_id)
            query = query.where(Outbox.id == outbox_id)
            if tenant_id is not None:
                query = query.where(Outbox.tenant_id == tenant_id)
            write: Any = (await connection.execute(query)).one_or_none()
            if write is None:
                raise LookupError("no such write")
            if write.state != Ending.REVIEW or not write.dispatches:
                return None
            tenant = await load_tenant(connection, self._keyring, write.tenant_id)
        raw = self._keyring.open(write.payload, f"outbox.payload:{write.id}")
        return _Doubt(write, write.awb, tenant, parse_payload(Action(write.action), raw))

    async def _judge(self, doubt: _Doubt, view: ShipmentView, actor: str) -> Finding:
        now = self._clock.now()
        async with short_transaction(self._engine) as connection:
            locked = await lock_write(connection, doubt.write.id)
            if locked.write.state != Ending.REVIEW:
                return Finding.NOT_IN_DOUBT
            finding = self._compare(doubt, locked.write, view)
            await _put_on_record(connection, locked.write, finding, actor, now)
            if await heed_tms_stop(connection, self._keyring, now, locked.shipment, view):
                locked = await lock_write(connection, doubt.write.id)
            if finding is not Finding.PROVEN:
                action, before = Action(locked.write.action), locked.write.failure
                seen = seen_instead(action, view, finding.value, now)
                another = finding is Finding.DIFFERENT and not fields_match(
                    action, doubt.payload, view
                )
                reason = _reason_after(before, another=another)
                await connection.execute(
                    update(Outbox)
                    .where(Outbox.id == locked.write.id)
                    .values(receipt=seen, failure=reason)
                )
                return finding
            await settle(
                connection,
                self._keyring,
                now,
                locked,
                Ending.SUCCEEDED,
                doubt.payload,
                reason=None,
                text=self._text,
                receipt=receipt(Action(locked.write.action), view, "read"),
            )
            await self._tell_the_chat(connection, doubt, locked, now)
            return finding

    def _compare(self, doubt: _Doubt, write: Row[Any], view: ShipmentView) -> Finding:
        verdict = compare(
            Action(write.action),
            doubt.payload,
            write.baseline or {},
            view,
            lambda raw: self._keyring.payload_digest(doubt.tenant.id, "snapshot", raw),
        )
        return {
            Verdict.APPLIED: Finding.PROVEN,
            Verdict.NOT_APPLIED: Finding.UNCHANGED,
            Verdict.CONFLICT: Finding.DIFFERENT,
        }[verdict]

    async def _tell_the_chat(
        self, connection: AsyncConnection, doubt: _Doubt, locked: OpenWrite, now: datetime
    ) -> None:
        """The chat still stands where the doubt left it, and settle() only moves an open one.

        A judge's chat has nobody at the desk, so the automation goes on with it. Everywhere
        else the customer was told that a person looks at it, so that person has to tell them.
        """
        write, chat = locked.write, locked.conversation
        action = Action(write.action)
        final = action in FINAL_ACTIONS
        if action is Action.OPT_OUT or chat is None:
            return
        if not final:  # the review had closed it, but the delivery itself is still open
            await connection.execute(
                update(Case)
                .where(Case.id == write.case_id, Case.status == "review")
                .values(status="open", updated_at=now)
            )
        await connection.execute(
            update(Message)
            .where(
                Message.outbox_id == write.id,
                Message.kind == "outcome",
                Message.delivery_state == "queued",
            )
            .values(delivery_state="cancelled")  # it said that nobody knows
        )
        changes: dict[str, Any] = {"state": "NEEDS_HUMAN", "unresolved_reason": PROVEN_LATE}
        if chat.recipient_changed_at is not None:  # they have to know this first
            changes["unresolved_reason"] = RECIPIENT_CHANGED
        elif final and chat.unresolved_reason == CUSTOMER_CHANGED:
            changes["unresolved_reason"] = CHANGE_AFTER_OUTCOME
        elif doubt.tenant.source is Source.EVAL:
            changes = {"state": "RESOLVED" if final else "COLLECTING", "unresolved_reason": None}
        if final:
            changes |= {"outcome": action.value, "resolved_at": now}
        await connection.execute(
            update(Conversation)
            .where(
                Conversation.id == chat.id,
                Conversation.state.not_in(CLOSED_CONVERSATION_STATES),
            )
            .values(**changes, version=Conversation.version + 1, updated_at=now)
        )


def _reason_after(before: str | None, *, another: bool) -> str | None:
    """Why a person is needed has to fit what the parcel shows now."""
    if before == CUSTOMER_CHANGED:  # still the first thing to know
        return before
    if another:
        return CONFLICT
    return IN_DOUBT if before == CONFLICT else before


async def _put_on_record(
    connection: AsyncConnection, write: Row[Any], finding: Finding, actor: str, now: datetime
) -> None:
    await record_event(
        connection,
        "write_checked",
        tenant_id=write.tenant_id,
        shipment_id=write.shipment_id,
        case_id=write.case_id,
        conversation_id=write.conversation_id,
        outbox_id=write.id,
        actor=actor,
        at=now,
        action=write.action,
        verdict=finding.value,
    )
