"""Local event consumer, installed only in an isolated World with the simulated courier.

Use the durable no_reply event after the desk transaction commits. Voice choices stay in the
event stream until confirmed, so a text 'yes' cannot accidentally accept a keypad selection.
"""

import hmac
from datetime import datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import Row, select, update
from sqlalchemy.ext.asyncio import AsyncConnection

from app.agent.gate import still_the_same_chat
from app.clock import ist_date
from app.core.events import record_event
from app.core.locks import lock_conversation, lock_shipment
from app.core.messages import add_message
from app.core.proposals import put_proposal
from app.core.rules import Reattempt, Slot, why_not_now
from app.core.tenants import Source, load_brand_policy, load_tenant
from app.db.engine import short_transaction
from app.db.models import Case, Conversation, Event, Proposal
from app.jobs.quiet import QuietHours
from app.language.texts import say
from app.language.types import Language
from app.outbox.enqueue import Confirmation, Enqueued, _decide, blocking_write
from app.safety.suppression import is_suppressed, record_stop
from app.tms.types import Action, Lane
from tests.voice_provider import (
    ACCOUNT,
    BASE,
    END,
    FROM,
    Simulator,
    create_call,
    gather,
    prompt,
    signature,
)
from tests.world import Chat, World

TTL = timedelta(minutes=3)
TERMINAL = {"busy", "no-answer", "canceled", "failed", "completed"}


class Calls:
    def __init__(self, world: World, chat: Chat, provider: Simulator) -> None:
        if world.services.settings.app_env != "test" or type(provider) is not Simulator:
            raise ValueError("synthetic tests only")
        self.world, self.chat, self.provider = world, chat, provider
        self.quiet = QuietHours.parse(world.services.settings.quiet_hours)

    async def _lock(self, db: AsyncConnection) -> tuple[Row[Any], Row[Any]]:
        tenant = self.chat.tenant.id
        shipment = await lock_shipment(db, tenant, self.chat.shipment_id)
        row = await lock_conversation(db, tenant, self.chat.conversation_id)
        if row.shipment_id != shipment.id:
            raise ValueError("wrong shipment")
        return shipment, row

    async def _note(
        self, db: AsyncConnection, row: Row[Any], kind: str, ref: UUID, **data: str | int
    ) -> None:
        await record_event(
            db,
            kind,
            tenant_id=row.tenant_id,
            shipment_id=row.shipment_id,
            case_id=row.case_id,
            conversation_id=row.id,
            correlation_id=ref,
            outbox_id=None,
            actor="simulation",
            at=self.world.clock.now(),
            **data,
        )

    async def opt_in(self) -> None:
        async with short_transaction(self.world.engine) as db:
            _, row = await self._lock(db)
            if row.source == Source.PILOT and row.state == "OPENED":
                await self._note(db, row, "voice_consent", uuid4(), revision=row.version)

    async def _latest(self, db: AsyncConnection, *types: str) -> Row[Any] | None:
        events = (
            select(Event)
            .where(Event.conversation_id == self.chat.conversation_id, Event.type.in_(types))
            .order_by(Event.id.desc())
            .limit(1)
        )
        return (await db.execute(events)).first()

    async def _eligible(
        self, db: AsyncConnection, shipment: Row[Any], row: Row[Any], version: int, now: datetime
    ) -> bool:
        if await is_suppressed(db, shipment):
            return False
        tenant = await load_tenant(db, self.world.keyring, row.tenant_id)
        case = (await db.execute(select(Case).where(Case.id == row.case_id))).one()
        brand = await load_brand_policy(db, row.tenant_id, case.brand)
        return (
            row.source == tenant.source == Source.PILOT
            and row.owner == "AI"
            and row.operator_id is None
            and tenant.mode == "autonomous"
            and not tenant.expired(now)
            and row.last_inbound_at is None
            and row.recipient_changed_at is None
            and (row.expires_at is None or row.expires_at > now)
            and row.state == "NEEDS_HUMAN"
            and row.unresolved_reason == "no_reply"
            and row.version == version
            and case.status == "open"
            and shipment.active_case_id == case.id
            and Action.REATTEMPT in brand.actions
            and (row.language or Language.ENGLISH) in brand.languages
            and not (self.quiet and self.quiet.ends_after(now))
            and not await blocking_write(db, shipment.id, case.id, Action.REATTEMPT)
            and not await db.scalar(
                select(Proposal.id).where(
                    Proposal.conversation_id == row.id, Proposal.status == "PENDING"
                )
            )
        )

    async def start(self) -> None:
        # Claim first. A crash or a lost create response must never cause another dial.
        async with short_transaction(self.world.engine) as db:
            shipment, row = await self._lock(db)
            handover = await self._latest(db, "handed_over")
            consent = await self._latest(db, "voice_consent")
            now = self.world.clock.now()
            if (
                not handover
                or handover.data.get("reason") != "no_reply"
                or not consent
                or consent.id >= handover.id
                or handover.at + TTL <= now
                or await self._latest(db, "voice_attempt")
                or not await self._eligible(db, shipment, row, consent.data["revision"] + 1, now)
            ):
                return
            ref, version = uuid4(), row.version
            await self._note(db, row, "voice_attempt", ref, revision=version)

        async with short_transaction(self.world.engine) as db:
            shipment, row = await self._lock(db)
            now = self.world.clock.now()
            if handover.at + TTL <= now or not await self._eligible(
                db, shipment, row, version, now
            ):
                return
            # Only a synchronous, in-memory MockTransport runs here. Never hold a lock over
            # real provider I/O. The courier dispatcher below runs after the commit.
            sid = await create_call(self.provider, ref)
            if sid:
                await self._note(db, row, "voice_step", ref, code=sid, turn=0, count=0)

    async def receive(self, url: str, form: dict[str, str], signed: str) -> str:
        expected = signature(self.provider.secret.hex().encode(), url, form)
        if not signed.isascii() or not hmac.compare_digest(signed, expected):
            return END
        async with short_transaction(self.world.engine) as db:
            shipment, row = await self._lock(db)
            attempt = await self._latest(db, "voice_attempt")
            step = await self._latest(db, "voice_step")
            now = self.world.clock.now()
            if not attempt or not step or step.correlation_id != attempt.correlation_id:
                return END
            # A call that ended or expired can change nothing any more, except by a late STOP.
            over = await self._latest(db, "voice_end") or attempt.at + TTL <= now
            ref, data = attempt.correlation_id, step.data
            root = f"{BASE}/{ref}/"
            if (
                form.get("AccountSid") != ACCOUNT
                or form.get("CallSid") != data["code"]
                or form.get("From") != FROM
                or form.get("To") != f"client:synthetic{ref.hex}"
            ):
                return END
            status = form.get("CallStatus")
            turn, selected = data["turn"], data["count"]
            eligible = await self._eligible(db, shipment, row, attempt.data["revision"], now)
            if url == root + "status":
                if (
                    not over
                    and form.get("SequenceNumber") == "0"
                    and status in TERMINAL
                    and (not turn or status == "completed")
                ):
                    await self._note(db, row, "voice_end", ref, reason=status)
                return END
            if url != root + (str(turn) if turn else "answer") or status != "in-progress":
                return END
            digit = form.get("Digits", "")
            if (not turn and digit) or (over and digit != "9"):
                return END
            if digit == "9":
                # No gap between accepting STOP and suppressing the next callback.
                stopped = await record_stop(
                    db, self.world.keyring, now, shipment, origin="customer", conversation_id=row.id
                )
                if stopped.acknowledge:
                    words = say("opted_out", Language(row.language or Language.ENGLISH))
                    await add_message(
                        db,
                        self.world.keyring,
                        row,
                        sender="ai",
                        kind="stop_ack",
                        text=words,
                        display_text=words,
                        delivery_state="delivered",
                        template="opted_out",
                        now=now,
                    )
                if not over:
                    await self._note(db, row, "voice_end", ref, reason="stop")
                write = stopped.opt_out_id
            else:
                choices = self._choices(attempt.at)
                if not eligible or any(why_not_now(choice, now) for choice in choices):
                    await self._note(db, row, "voice_end", ref, reason="stale")
                    return END
                language = Language(row.language or Language.ENGLISH)
                if digit == "5" and selected:
                    await self._note(db, row, "voice_end", ref, reason="confirmed")
                    write = await self._confirm(
                        db,
                        shipment,
                        row,
                        choices[selected - 1],
                        prompt(language, choices, selected),
                        ref,
                    )
                elif digit in {"0", "8"} or (turn and not digit) or turn >= 5:
                    reason = {"0": "staff", "8": "cancel"}.get(digit, "timeout")
                    await self._note(db, row, "voice_end", ref, reason=reason)
                    return END
                else:
                    if digit in {"1", "2"}:
                        selected = int(digit)
                    await self._note(
                        db, row, "voice_step", ref, code=data["code"], turn=turn + 1, count=selected
                    )
                    return gather(
                        root + str(turn + 1), language, prompt(language, choices, selected)
                    )
        if write is not None:
            # Let the existing dispatcher and guarded outcome delivery report the result
            # in the chat. No voice promise while the courier's answer is unknown.
            if digit == "9":
                await self.world.dispatch(write, lane=Lane.OPT_OUT)
            else:
                await self.world.dispatch(write)
                await self.world.outcome(write)
        return END

    @staticmethod
    def _choices(at: datetime) -> tuple[Reattempt, ...]:

        day = ist_date(at) + timedelta(days=1)
        if day.weekday() == 6:
            day += timedelta(days=1)
        return tuple(Reattempt(date=day, slot=slot) for slot in (Slot.MORNING, Slot.EVENING))

    async def _confirm(
        self,
        db: AsyncConnection,
        shipment: Row[Any],
        row: Row[Any],
        choice: Reattempt,
        readback: str,
        ref: UUID,
    ) -> UUID | None:
        # Import the completed keypad exchange as two distinct turns. Nothing pending is
        # ever visible to a concurrent text reply. Reuse enqueue_confirmed's locked gate.
        now, keys = self.world.clock.now(), self.world.keyring
        shown = await add_message(
            db,
            keys,
            row,
            sender="ai",
            kind="reply",
            text=readback,
            display_text=readback,
            delivery_state="delivered",
            now=now,
        )
        proposal, digest = await put_proposal(
            db, keys, now, row, Action.REATTEMPT, choice, shown_message_id=shown
        )
        await db.execute(
            update(Conversation)
            .where(Conversation.id == row.id)
            .values(turns=row.turns + 1, last_inbound_at=now)
        )
        chat = await lock_conversation(db, row.tenant_id, row.id)
        await add_message(
            db,
            keys,
            chat,
            sender="customer",
            kind="inbound",
            text="Confirm",
            display_text="Confirm",
            delivery_state="received",
            saw=row.turns,
            now=now,
            received_at=now,
        )
        yes = Confirmation(row.tenant_id, row.id, proposal, digest, chat.turns, correlation_id=ref)
        gate = still_the_same_chat(turn=chat.turns, version=chat.version, saw=row.turns)
        result = await _decide(db, keys, self.world.clock, yes, shipment, chat, gate)
        if not isinstance(result, Enqueued):
            raise ValueError("simulation refused by the booking gate")
        return result.outbox_id
