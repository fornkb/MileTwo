"""Send one stored write and find out what really happened.

    claim -> read "before" -> authorize -> send -> settled, or uncertain
                 ^                                      |
                 +---- read again, compare, resend <----+

Rules:
- No network call happens inside a transaction. A lease with a fence number says who works
  on a row. After a pause or a takeover the old worker's next transaction finds a newer
  fence and stops.
- IN_FLIGHT is committed before the request leaves. If the process dies after that, the row
  is treated as possibly sent.
- After a timeout, a lost connection, a 5xx or a strange reply the write is UNCERTAIN.
  The next step is always a read, never a resend. A resend uses the same key and bytes.
- `ever_uncertain` stays set. From then on only a read can prove success.
- Suppression, owner, policy, dates and the payload digest are checked again before every
  request. If one of them fails on an uncertain write, we keep reading but never resend.
"""

import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from app.clock import Clock
from app.core.events import record_event
from app.core.locks import current_actor
from app.core.rules import AddressChange, Payload, parse_payload, why_not_now
from app.core.tenants import TenantContext, load_brand_policy, load_tenant
from app.crypto import Keyring
from app.db.engine import short_transaction
from app.db.lease import LeaseToken, assert_fence
from app.db.models import UNSETTLED_STATES, Case, OptOut, Outbox, TmsCredential
from app.outbox.effects import (
    OTHER,
    SAME_AS_BEFORE,
    Digest,
    Verdict,
    compare,
    fields_match,
    receipt,
    seen_instead,
    snapshot,
    why_not_eligible,
)
from app.outbox.enqueue import RECIPIENT_CHANGED
from app.outbox.settle import (
    CONFLICT,
    CUSTOMER_CHANGED,
    IN_DOUBT,
    Ending,
    OpenWrite,
    OutcomeText,
    lock_write,
    settle,
)
from app.safety.suppression import is_suppressed, record_stop
from app.tms.client import Slot, TmsClient
from app.tms.pincodes import Pincodes
from app.tms.types import Action, Failure, Lane, ShipmentView, TmsReadFailed, WriteResult

_RECEIPT_MISMATCH = "RECEIPT_MISMATCH"
TOO_OLD = "too_old"
NOT_SERVICEABLE = "NOT_SERVICEABLE"  # the TMS uses the same code
_CORRECTABLE = frozenset({400, 422})
# The yes counts no more, and no later yes of this customer can bring the same write back.
_YES_IS_GONE = frozenset({CUSTOMER_CHANGED, RECIPIENT_CHANGED})


@dataclass(frozen=True, slots=True)
class Timing:
    lease: timedelta = timedelta(seconds=60)
    request_seconds: float = 3.0
    # Kept back from every send, so an unclear reply can still be checked in time.
    read_reserve_seconds: float = 2.0
    pauses: tuple[float, ...] = (1.0, 2.0, 4.0)
    pincode_reuse: timedelta = timedelta(minutes=5)  # older answers are asked again
    # How long we look for a late effect, once we may not send again, before a person does.
    settle_after: timedelta = timedelta(seconds=30)
    max_passes: int = 10  # of the worker. A customer who keeps asking uses up none
    max_age: timedelta = timedelta(minutes=30)
    retry_after: tuple[float, ...] = (60, 60, 120, 120, 240)
    opt_out_retry: timedelta = timedelta(hours=1)
    opt_out_give_up: timedelta = timedelta(hours=72)


@dataclass(frozen=True, slots=True)
class Settlement:
    """`state` is an Ending, or UNRESOLVED when the truth is not known yet."""

    state: str
    reason: str | None = None
    retry_after: float | None = None  # until our own next pass
    tms_wait: float | None = None  # set only when the TMS asked us to wait

    @property
    def resolved(self) -> bool:
        return self.state != "UNRESOLVED"


@dataclass(slots=True)
class _Work:
    """What the current lease holder knows about its write."""

    id: UUID
    fence: int
    tenant: TenantContext
    awb: str
    action: Action
    payload: Payload
    raw: bytes = field(repr=False)
    idempotency_key: str = field(repr=False)
    lane: Lane
    deadline: float
    leader: LeaseToken | None
    baseline: dict[str, Any] | None
    ever_uncertain: bool
    rejected_code: str | None
    last_dispatched_at: datetime | None
    may_resend: bool = True


@dataclass(frozen=True, slots=True)
class _Again:
    """Not settled yet. `pause` False means: read the shipment now."""

    pause: bool = True
    retry_after: float | None = None


class LeaseTaken(Exception):
    """Another worker owns this write now, or it has already ended."""


class Dispatcher:
    def __init__(
        self,
        engine: AsyncEngine,
        client: TmsClient,
        keyring: Keyring,
        clock: Clock,
        *,
        text: OutcomeText,
        timing: Timing | None = None,
        pincodes: Pincodes | None = None,
    ) -> None:
        self._engine = engine
        self._client = client
        self._keyring = keyring
        self._clock = clock
        self._timing = timing or Timing()
        self._text = text
        self._pincodes = pincodes

    async def run(
        self, outbox_id: UUID, *, lane: Lane, seconds: float, leader: LeaseToken | None = None
    ) -> Settlement:
        """Work on a write until it is settled or the time is used up.

        A second caller waits for the first one's result instead of sending again.
        """
        deadline = self._clock.monotonic() + seconds
        while True:
            claimed = await self._claim(outbox_id, lane, deadline, leader)
            if isinstance(claimed, Settlement):
                return claimed
            if claimed is not None:
                break
            if self._clock.monotonic() + 0.25 >= deadline:
                return Settlement("UNRESOLVED")
            await self._clock.sleep(0.25)
        try:
            return await self._drive(claimed)
        except LeaseTaken:
            return await self.status(outbox_id)

    async def status(self, outbox_id: UUID) -> Settlement:
        async with short_transaction(self._engine) as connection:
            row = (
                await connection.execute(
                    select(Outbox.state, Outbox.failure).where(Outbox.id == outbox_id)
                )
            ).one()
        if row.state in UNSETTLED_STATES:
            return Settlement("UNRESOLVED")
        return Settlement(row.state, row.failure)

    # --- Lease

    async def _claim(
        self, outbox_id: UUID, lane: Lane, deadline: float, leader: LeaseToken | None
    ) -> _Work | Settlement | None:
        """None while another worker holds a live lease."""
        now = self._clock.now()
        async with short_transaction(self._engine) as connection:
            await _check_leader(connection, leader)
            locked = await lock_write(connection, outbox_id)
            write, action = locked.write, Action(locked.write.action)
            if write.state not in UNSETTLED_STATES:
                return Settlement(write.state, write.failure)
            if write.lease_expires_at is not None and write.lease_expires_at > now:
                return None
            tenant = await load_tenant(connection, self._keyring, write.tenant_id)
            raw = self._keyring.open(write.payload, f"outbox.payload:{write.id}")
            payload = parse_payload(action, raw)
            unsent = write.state == "PENDING" and action is not Action.OPT_OUT
            if unsent and await is_suppressed(connection, locked.shipment):
                # A STOP on another parcel of the same customer.
                await self._settle(
                    connection, locked, Ending.CANCELLED, payload, reason="suppressed"
                )
                return Settlement(Ending.CANCELLED, "suppressed")
            # A dead worker may have sent this request.
            uncertain = write.ever_uncertain or write.state == "IN_FLIGHT"
            await connection.execute(
                update(Outbox)
                .where(Outbox.id == write.id)
                .values(
                    state="UNCERTAIN" if uncertain else "PENDING",
                    ever_uncertain=uncertain,
                    passes=write.passes + (leader is not None),
                    lease_owner=uuid4(),
                    lease_fence=write.lease_fence + 1,
                    lease_expires_at=now + self._timing.lease,
                    updated_at=now,
                )
            )
            return _Work(
                id=write.id,
                fence=write.lease_fence + 1,
                tenant=tenant,
                awb=locked.shipment.awb,
                action=action,
                payload=payload,
                raw=raw,
                idempotency_key=write.idempotency_key,
                lane=Lane.OPT_OUT if action is Action.OPT_OUT else lane,
                deadline=deadline,
                leader=leader,
                baseline=write.baseline,
                ever_uncertain=uncertain,
                rejected_code=write.rejected_code,
                last_dispatched_at=write.last_dispatched_at,
            )

    async def _reopen(self, connection: AsyncConnection, work: _Work) -> OpenWrite:
        """Lock the row again and prove that we still own it."""
        await _check_leader(connection, work.leader)
        locked = await lock_write(connection, work.id)
        if locked.write.lease_fence != work.fence or locked.write.state not in UNSETTLED_STATES:
            raise LeaseTaken
        return locked

    # --- One pass

    async def _drive(self, work: _Work) -> Settlement:
        pauses = iter(self._timing.pauses)
        pause = 0.0
        while True:
            step = await self._step(work)
            if isinstance(step, Settlement):
                return step
            if not step.pause:
                continue
            pause = max(next(pauses, pause), step.retry_after or 0)
            if self._clock.monotonic() + pause + self._timing.read_reserve_seconds > work.deadline:
                return await self._give_back(work, step.retry_after)
            await self._clock.sleep(pause)
            work.may_resend = True

    async def _step(self, work: _Work) -> Settlement | _Again:
        view = None
        if work.ever_uncertain or work.action is not Action.OPT_OUT:
            read = await self._read(work)
            if not isinstance(read, ShipmentView):
                return read
            view = read
            if view.opted_out and work.action is not Action.OPT_OUT:
                stopped = await self._stopped_elsewhere(work)
                if stopped is not None:
                    return stopped
        if work.ever_uncertain and view is not None:
            settled = await self._judge(work, view)
            if settled is not None:
                return settled
            reason = await self._why_no_repeat(work)
            if reason in _YES_IS_GONE and self._has_looked_long_enough(work):
                return await self._finish(work, Ending.REVIEW, reason=IN_DOUBT)
            if reason is not None:
                return _Again()  # keep checking, but do not use up a call slot
        if isinstance(work.payload, AddressChange) and not work.ever_uncertain:
            unserved = await self._check_pincode(work, work.payload.pincode)
            if unserved is not None:
                return unserved
        # The wait for a slot comes before the last checks. The request then leaves right
        # after them, so a STOP that arrives during the wait still prevents it.
        latest = work.deadline - self._timing.read_reserve_seconds - 0.5
        if self._clock.monotonic() > latest:
            return _Again()
        slot = await self._client.reserve(work.tenant.credential, work.lane, deadline=latest)
        if slot is None:
            return _Again()
        refusal = await self._authorize(work, view, slot)
        if refusal is not None:
            return refusal
        result = await self._client.write(
            slot,
            work.awb,
            work.action,
            work.raw,
            work.idempotency_key,
            deadline=work.deadline - self._timing.read_reserve_seconds,
            timeout=min(
                self._timing.request_seconds,
                self._time_left(work) - self._timing.read_reserve_seconds,
            ),
        )
        return await self._absorb(work, result)

    def _time_left(self, work: _Work) -> float:
        return work.deadline - self._clock.monotonic()

    async def _read(self, work: _Work) -> ShipmentView | Settlement | _Again:
        try:
            return await self._client.shipment(
                work.tenant.credential,
                work.awb,
                lane=work.lane,
                deadline=work.deadline,
                timeout=self._timing.request_seconds,
                attempts=1,
            )
        except TmsReadFailed as exc:
            if exc.failure in (Failure.UNAUTHORIZED, Failure.REJECTED):
                return await self._finish(
                    work, Ending.REVIEW, reason=_code(exc.code) or exc.failure.value
                )
            return _Again(retry_after=exc.retry_after)

    async def _check_pincode(self, work: _Work, pincode: str) -> Settlement | _Again | None:
        """The offer was checked before it was shown. Hours can lie between that and the yes."""
        if self._pincodes is None:
            return None
        try:
            served = await self._pincodes.serviceable(
                work.tenant,
                pincode,
                lane=work.lane,
                deadline=work.deadline - self._timing.read_reserve_seconds,
                within=self._timing.pincode_reuse,
            )
        except TmsReadFailed as exc:
            return _Again(retry_after=exc.retry_after)
        return None if served else await self._finish(work, Ending.FAILED, reason=NOT_SERVICEABLE)

    async def _judge(self, work: _Work, view: ShipmentView) -> Settlement | _Again | None:
        """An earlier request may have worked. None means: not applied, a resend is allowed."""
        verdict = compare(work.action, work.payload, work.baseline or {}, view, self._digest(work))
        if verdict is Verdict.APPLIED:
            return await self._finish(
                work, Ending.SUCCEEDED, receipt=receipt(work.action, view, "read")
            )
        if verdict is Verdict.CONFLICT or work.rejected_code == _RECEIPT_MISMATCH:
            found = OTHER if verdict is Verdict.CONFLICT else SAME_AS_BEFORE
            another = verdict is Verdict.CONFLICT and not fields_match(
                work.action, work.payload, view
            )
            return await self._finish(
                work,
                Ending.REVIEW,
                reason=CONFLICT if another else IN_DOUBT,
                receipt=seen_instead(work.action, view, found, self._clock.now()),
            )
        long_enough = self._has_looked_long_enough(work)
        if view.opted_out and work.action is not Action.OPT_OUT and long_enough:
            # The one read that proves a write never happened. The TMS takes nothing after an
            # opt-out (E9), and a read that shows the opt-out would show what came before it.
            return await self._finish(work, Ending.FAILED, reason="opted_out")
        if work.rejected_code is not None:
            # The same key was refused later. That says nothing about the request before it.
            if long_enough:
                return await self._finish(work, Ending.REVIEW, reason=IN_DOUBT)
            return _Again()
        return None if work.may_resend else _Again()

    def _has_looked_long_enough(self, work: _Work) -> bool:
        """Then a person takes over. Time and an unchanged parcel prove nothing: the read can be
        behind, or the request late. So the write goes on blocking a second one."""
        sent = work.last_dispatched_at
        return sent is not None and self._clock.now() - sent >= self._timing.settle_after

    # --- Before a request

    async def _authorize(
        self, work: _Work, view: ShipmentView | None, slot: Slot
    ) -> Settlement | _Again | None:
        """The last checks, then IN_FLIGHT. None means: send now."""
        now = self._clock.now()
        async with short_transaction(self._engine) as connection:
            locked = await self._reopen(connection, work)
            if work.action is not Action.OPT_OUT:
                reason = await self._why_not(connection, locked, work, now)
                if reason is None and self._is_too_old(work, locked.write.created_at, now):
                    reason = TOO_OLD
                if reason is not None:
                    if work.ever_uncertain:
                        return _Again()
                    await self._settle(
                        connection, locked, Ending.CANCELLED, work.payload, reason=reason
                    )
                    return Settlement(Ending.CANCELLED, reason)
                if not work.ever_uncertain and view is not None:
                    blocked = why_not_eligible(work.action, work.payload, view)
                    if blocked is not None:
                        await self._settle(
                            connection, locked, Ending.REVIEW, work.payload, reason=blocked
                        )
                        return Settlement(Ending.REVIEW, blocked)
                    work.baseline = snapshot(view, self._digest(work))
            if not await self._client.renew(connection, slot):
                return _Again()
            await connection.execute(
                update(Outbox)
                .where(Outbox.id == work.id)
                .values(
                    state="IN_FLIGHT",
                    dispatches=locked.write.dispatches + 1,
                    baseline=work.baseline,
                    last_dispatched_at=now,
                    lease_expires_at=now + self._timing.lease,
                    updated_at=now,
                )
            )
        work.last_dispatched_at = now
        work.may_resend = False
        return None

    def _is_too_old(self, work: _Work, created_at: datetime, now: datetime) -> bool:
        """The host slept or the key was busy, and the yes is from long ago. Better ask again.

        Only when nothing can have happened yet. An unclear write is checked to its end.
        """
        return not work.ever_uncertain and now - created_at >= self._timing.max_age

    async def _why_no_repeat(self, work: _Work) -> str | None:
        async with short_transaction(self._engine) as connection:
            locked = await self._reopen(connection, work)
            if work.action is Action.OPT_OUT:
                return None
            return await self._why_not(connection, locked, work, self._clock.now())

    async def _why_not(
        self, connection: AsyncConnection, locked: OpenWrite, work: _Work, now: datetime
    ) -> str | None:
        write, conversation = locked.write, locked.conversation
        if await is_suppressed(connection, locked.shipment):
            return "suppressed"
        if conversation is not None and conversation.recipient_changed_at is not None:
            return RECIPIENT_CHANGED
        if conversation is None or conversation.state != "WRITING":
            return "conversation_changed"
        if current_actor(conversation) != write.actor:
            return "not_owner"
        if conversation.unresolved_reason == CUSTOMER_CHANGED:
            return CUSTOMER_CHANGED
        tenant = await load_tenant(connection, self._keyring, write.tenant_id)
        if tenant.expired(now):
            return "tenant_expired"
        if tenant.mode == "paused" and write.actor == "ai":
            return "paused"
        brand = (
            await connection.execute(select(Case.brand).where(Case.id == write.case_id))
        ).scalar_one()
        if work.action not in (await load_brand_policy(connection, tenant.id, brand)).actions:
            return "action_not_allowed"
        if self._keyring.payload_digest(tenant.id, work.action, work.raw) != write.digest:
            return "digest_mismatch"
        return why_not_now(work.payload, now)

    async def _stopped_elsewhere(self, work: _Work) -> Settlement | None:
        """The TMS says this customer opted out, so we must be silent too.

        An unsent write ends here. One that may have happened is still checked, silently.
        """
        async with short_transaction(self._engine) as connection:
            locked = await self._reopen(connection, work)
            now = self._clock.now()
            await record_stop(connection, self._keyring, now, locked.shipment, origin="tms")
            if work.ever_uncertain:
                return None
            await self._settle(
                connection, locked, Ending.CANCELLED, work.payload, reason="opted_out"
            )
        return Settlement(Ending.CANCELLED, "opted_out")

    # --- After a request

    async def _absorb(self, work: _Work, result: WriteResult) -> Settlement | _Again:
        if result.accepted is not None:
            if not fields_match(work.action, work.payload, result.accepted):
                return await self._doubt(work, result, rejected_code=_RECEIPT_MISMATCH)
            if work.ever_uncertain:
                return await self._doubt(work, result)
            return await self._finish(
                work,
                Ending.SUCCEEDED,
                http_status=result.status,
                receipt=receipt(work.action, result.accepted, "reply"),
            )
        if result.ambiguous:
            return await self._doubt(work, result)
        if result.failure in (Failure.THROTTLED, Failure.NOT_SENT, Failure.BUDGET):
            await self._not_applied(work, result)
            work.may_resend = True
            return _Again(retry_after=result.retry_after)
        code = _code(result.code) or (result.failure or Failure.REJECTED).value
        if result.failure is Failure.REJECTED:
            if code == "OPTED_OUT" and work.action is Action.OPT_OUT:
                return await self._doubt(work, result)  # probably done. The next read tells
            if code == "OPTED_OUT":
                stopped = await self._stopped_elsewhere(work)
                if stopped is not None:
                    return stopped
            if work.ever_uncertain:
                # A refusal now does not prove that the earlier request failed.
                return await self._doubt(work, result, rejected_code=code)
            if result.status in _CORRECTABLE and work.action is not Action.OPT_OUT:
                return await self._finish(
                    work, Ending.FAILED, reason=code, http_status=result.status
                )
        return await self._finish(work, Ending.REVIEW, reason=code, http_status=result.status)

    async def _doubt(
        self, work: _Work, result: WriteResult, *, rejected_code: str | None = None
    ) -> _Again:
        """The write may have happened. Remember that, then read at once."""
        now = self._clock.now()
        rejected_code = rejected_code or work.rejected_code
        async with short_transaction(self._engine) as connection:
            locked = await self._reopen(connection, work)
            await connection.execute(
                update(Outbox)
                .where(Outbox.id == work.id)
                .values(
                    state="UNCERTAIN",
                    ever_uncertain=True,
                    http_status=result.status,
                    failure=result.failure,
                    rejected_code=rejected_code,
                    updated_at=now,
                )
            )
            await self._note(
                connection, locked, "write_uncertain", now, result, result.failure or "unproven"
            )
        work.ever_uncertain, work.rejected_code = True, rejected_code
        return _Again(pause=False)

    async def _not_applied(self, work: _Work, result: WriteResult) -> None:
        """This request certainly did nothing. An earlier uncertain one stays uncertain."""
        now = self._clock.now()
        async with short_transaction(self._engine) as connection:
            locked = await self._reopen(connection, work)
            await connection.execute(
                update(Outbox)
                .where(Outbox.id == work.id)
                .values(
                    state="UNCERTAIN" if work.ever_uncertain else "PENDING",
                    http_status=result.status,
                    failure=result.failure,
                    updated_at=now,
                )
            )
            await self._note(connection, locked, "write_not_applied", now, result, result.failure)

    async def _give_back(self, work: _Work, retry_after: float | None) -> Settlement:
        """Out of time. Free the lease and plan the next pass, or call a person."""
        now, timing = self._clock.now(), self._timing
        async with short_transaction(self._engine) as connection:
            locked = await self._reopen(connection, work)
            write = locked.write
            age = now - write.created_at
            exhausted = write.passes >= timing.max_passes or age >= timing.max_age
            paused_until = await connection.scalar(
                select(TmsCredential.cooldown_until).where(
                    TmsCredential.id == work.tenant.credential.id
                )
            )
            if paused_until is not None and paused_until > now:
                retry_after = max(retry_after or 0, (paused_until - now).total_seconds())
            step = min(max(write.passes, 1), len(timing.retry_after)) - 1
            wait = timedelta(seconds=max(timing.retry_after[step], retry_after or 0))
            if exhausted and work.action is Action.OPT_OUT and age < timing.opt_out_give_up:
                # The customer is already silent on our side. Keep telling the TMS, slowly.
                wait = max(wait, timing.opt_out_retry)
                await self._alert(connection, locked, now)
            elif exhausted:
                # Never sent, or only turned away with a 429: nothing can have happened, so no
                # person has to look.
                never_sent = (
                    write.state == "PENDING"
                    and not write.ever_uncertain
                    and work.action is not Action.OPT_OUT
                )
                ending = Ending.CANCELLED if never_sent else Ending.REVIEW
                await self._settle(connection, locked, ending, work.payload, reason="unresolved")
                return Settlement(ending, "unresolved")
            await connection.execute(
                update(Outbox)
                .where(Outbox.id == work.id)
                .values(
                    lease_owner=None,
                    lease_expires_at=None,
                    next_attempt_at=now + wait,
                    updated_at=now,
                )
            )
        return Settlement("UNRESOLVED", retry_after=wait.total_seconds(), tms_wait=retry_after)

    async def _alert(self, connection: AsyncConnection, locked: OpenWrite, now: datetime) -> None:
        changed = await connection.execute(
            update(OptOut)
            .where(
                OptOut.tenant_id == locked.write.tenant_id,
                OptOut.scope == "shipment",
                OptOut.subject == str(locked.shipment.id),
                OptOut.tms_sync != "alert",
            )
            .values(tms_sync="alert")
        )
        if changed.rowcount:
            await self._note(connection, locked, "opt_out_sync_alert", now)

    # --- Shared

    async def _finish(
        self,
        work: _Work,
        ending: Ending,
        *,
        reason: str | None = None,
        http_status: int | None = None,
        receipt: dict[str, Any] | None = None,
    ) -> Settlement:
        async with short_transaction(self._engine) as connection:
            locked = await self._reopen(connection, work)
            await self._settle(
                connection,
                locked,
                ending,
                work.payload,
                reason=reason,
                http_status=http_status,
                receipt=receipt,
            )
        return Settlement(ending, reason)

    async def _settle(
        self,
        connection: AsyncConnection,
        locked: OpenWrite,
        ending: Ending,
        payload: Payload,
        *,
        reason: str | None = None,
        http_status: int | None = None,
        receipt: dict[str, Any] | None = None,
    ) -> None:
        await settle(
            connection,
            self._keyring,
            self._clock.now(),
            locked,
            ending,
            payload,
            reason=reason,
            text=self._text,
            http_status=http_status,
            receipt=receipt,
        )

    async def _note(
        self,
        connection: AsyncConnection,
        locked: OpenWrite,
        event: str,
        now: datetime,
        result: WriteResult | None = None,
        failure: str | None = None,
    ) -> None:
        write = locked.write
        await record_event(
            connection,
            event,
            tenant_id=write.tenant_id,
            shipment_id=write.shipment_id,
            case_id=write.case_id,
            conversation_id=write.conversation_id,
            outbox_id=write.id,
            actor="worker",
            at=now,
            action=write.action,
            dispatches=write.dispatches,
            http_status=result.status if result is not None else None,
            failure=failure,
        )

    def _digest(self, work: _Work) -> Digest:
        return lambda raw: self._keyring.payload_digest(work.tenant.id, "snapshot", raw)


async def _check_leader(connection: AsyncConnection, leader: LeaseToken | None) -> None:
    if leader is not None:
        await assert_fence(connection, leader)


def _code(raw: str | None) -> str | None:
    """A TMS error code is outside data. Keep only what a code may contain."""
    return re.sub(r"[^A-Za-z0-9_]", "", raw or "")[:64] or None
