"""The first message of a chat: when somebody starts it, or when a delivery just failed.

Both ways use the same text and the same checks. The second one is a stored job, so a restart
can delay an opener but can never send it twice.
"""

from datetime import datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import Row, exists, insert, or_, select, update
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from app.agent.records import final_write, note, proven_writes, read_message, speak
from app.agent.states import State
from app.agent.store import OpenedChat
from app.agent.wording import Said, opener
from app.clock import Clock
from app.core.locks import lock_conversation, lock_shipment
from app.core.tenants import Source, TenantContext, load_brand_policy, load_tenant
from app.crypto import Keyring
from app.db.engine import repeat_lost_races, short_transaction
from app.db.lease import LeaseToken, assert_fence
from app.db.models import Case, Conversation, Message, Proposal, Shipment
from app.ingest.cases import FIRST_CONTACT_TARGET, import_rows
from app.jobs.quiet import QuietHours
from app.jobs.silence import PAUSE_RECHECK, opener_delivered
from app.jobs.store import finish_job, postpone_job
from app.language.texts import say
from app.language.types import Language
from app.safety.suppression import is_suppressed
from app.tms.types import NdrRow


class Openings:
    def __init__(
        self,
        engine: AsyncEngine,
        keyring: Keyring,
        clock: Clock,
        *,
        remind_after: timedelta,
        quiet: QuietHours | None = None,
    ) -> None:
        self._engine = engine
        self._keyring = keyring
        self._clock = clock
        self._remind_after = remind_after
        self._quiet = quiet

    # --- Somebody starts the chat

    async def open_chat(
        self, tenant: TenantContext, awb: str, rows: list[NdrRow], *, deadline: float
    ) -> OpenedChat:
        """The chat for this parcel's failed delivery: the one we have, or a new one."""
        shipment_id = await repeat_lost_races(
            self._clock, deadline, lambda: self._import(tenant, awb, rows)
        )
        return await repeat_lost_races(
            self._clock, deadline, lambda: self._open(tenant, shipment_id)
        )

    async def _import(self, tenant: TenantContext, awb: str, rows: list[NdrRow]) -> UUID:
        now = self._clock.now()
        mine = select(Shipment.id).where(Shipment.tenant_id == tenant.id, Shipment.awb == awb)
        waiting = [row for row in rows if row.status != "closed"]
        async with short_transaction(self._engine) as connection:
            await import_rows(
                connection, self._keyring, tenant, waiting, now=now, discovered_by="direct"
            )
            shipment_id = await connection.scalar(mine)
            if shipment_id is None:
                # Somebody else already dealt with this parcel. Remember it as closed, so that
                # the chat can say so and can never book it again.
                latest = max(rows, key=lambda row: row.attempted_at)
                await import_rows(
                    connection, self._keyring, tenant, [latest], now=now, discovered_by="direct"
                )
                shipment_id = (await connection.execute(mine)).scalar_one()
                await connection.execute(
                    update(Case)
                    .where(Case.shipment_id == shipment_id, Case.status == "open")
                    .values(status="closed", updated_at=now)
                )
            return shipment_id

    async def _open(self, tenant: TenantContext, shipment_id: UUID) -> OpenedChat:
        now = self._clock.now()
        async with short_transaction(self._engine) as connection:
            shipment = await lock_shipment(connection, tenant.id, shipment_id)
            case = (
                await connection.execute(select(Case).where(Case.id == shipment.active_case_id))
            ).one()
            suppressed = await is_suppressed(connection, shipment)
            known = (
                await connection.execute(
                    select(Conversation)
                    .where(Conversation.case_id == case.id)
                    .order_by(Conversation.created_at.desc())
                    .limit(1)
                )
            ).one_or_none()
            if known is None:
                return await self._first_message(connection, tenant, case, now, suppressed)
            if suppressed:
                return OpenedChat(known.id, [])
            finished = final_write(await proven_writes(connection, case.id))
            if finished is not None:
                return OpenedChat(known.id, [], outcome=finished.id)
            return OpenedChat(known.id, await self._what_stands(connection, known))

    async def _what_stands(self, connection: AsyncConnection, chat: Row[Any]) -> list[str]:
        """The first message again, and the offer that a yes would confirm, if there is one."""
        offered = select(Proposal.shown_message_id).where(
            Proposal.conversation_id == chat.id, Proposal.status == "PENDING"
        )
        rows = await connection.execute(
            select(Message)
            .where(
                Message.conversation_id == chat.id,
                Message.delivery_state == "delivered",
                or_(Message.kind == "opener", Message.id.in_(offered), Message.turn == 0),
            )
            .order_by(Message.seq)
        )
        return [read_message(self._keyring, row) for row in rows]

    # --- A delivery just failed

    async def send(self, job: Row[Any], leader: LeaseToken) -> None:
        """The job behind each new case of a tenant that opted in. Everything is read again."""
        async with short_transaction(self._engine) as connection:
            await assert_fence(connection, leader)
            now = self._clock.now()
            shipment = await lock_shipment(connection, job.tenant_id, job.shipment_id)
            tenant = await load_tenant(connection, self._keyring, job.tenant_id)
            case = (
                await connection.execute(
                    select(Case).where(
                        Case.id == UUID(job.payload["case_id"]), Case.tenant_id == tenant.id
                    )
                )
            ).one()
            reason = await _why_not(connection, tenant, shipment, case, now)
            if reason is not None:
                await finish_job(connection, job, reason, now)
                return
            if tenant.mode == "paused":
                await postpone_job(connection, job, now + PAUSE_RECHECK)
                return
            if self._quiet is not None and tenant.source is Source.PILOT:
                ends = self._quiet.ends_after(now)
                if ends is not None:
                    await postpone_job(connection, job, ends)
                    return
            await self._first_message(connection, tenant, case, now, suppressed=False)
            await finish_job(connection, job, "sent", now)

    # --- Both

    async def _first_message(
        self,
        connection: AsyncConnection,
        tenant: TenantContext,
        case: Row[Any],
        now: datetime,
        suppressed: bool,
    ) -> OpenedChat:
        policy = await load_brand_policy(connection, tenant.id, case.brand)
        language, template, text = opener(
            case.brand,
            case.reason_code,
            case.language,
            case.city,
            languages=frozenset(Language(each) for each in policy.languages),
            tone=policy.tone,
        )
        state, kind = State.OPENED, "opener"
        if suppressed:
            state = State.OPTED_OUT
        elif case.status != "open":
            state, kind, template = State.CLOSED, "reply", "already_handled"
            text = say(template, language)
        conversation_id = uuid4()
        await connection.execute(
            insert(Conversation).values(
                id=conversation_id,
                tenant_id=tenant.id,
                shipment_id=case.shipment_id,
                case_id=case.id,
                source=tenant.source,
                state=state,
                owner="AI",
                version=1,
                turns=0,
                unclear_turns=0,
                redirects=0,
                language=language,
                last_question=template,
                created_at=now,
                updated_at=now,
                opened_at=None if suppressed else now,
            )
        )
        conversation = await lock_conversation(connection, tenant.id, conversation_id)
        late = now - case.attempted_at - FIRST_CONTACT_TARGET
        await note(
            connection,
            "chat_opened",
            conversation,
            now,
            code=template,
            to_state=state,
            late_seconds=max(0, int(late.total_seconds())),
        )
        if suppressed:
            return OpenedChat(conversation_id, [])
        await speak(connection, self._keyring, conversation, kind, template, Said(text, text), now)
        if state is State.OPENED:
            after = tenant.remind_after or self._remind_after
            await opener_delivered(connection, conversation, now, remind_after=after)
        return OpenedChat(conversation_id, [text])


async def _why_not(
    connection: AsyncConnection,
    tenant: TenantContext,
    shipment: Row[Any],
    case: Row[Any],
    now: datetime,
) -> str | None:
    """A reason to never send this opener. A pause or a quiet hour only delays it."""
    if await is_suppressed(connection, shipment):
        return "suppressed"
    if case.status != "open" or shipment.active_case_id != case.id:
        return "case_not_active"
    if tenant.source is Source.EVAL or tenant.expired(now) or not tenant.openers_enabled:
        return "not_allowed"
    started = await connection.scalar(select(exists().where(Conversation.case_id == case.id)))
    return "already_open" if started else None
