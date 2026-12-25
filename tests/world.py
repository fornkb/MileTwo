"""A small world for the write tests: real Postgres, the fake TMS and simulated time."""

import base64
from dataclasses import dataclass
from datetime import timedelta
from typing import Any
from uuid import UUID, uuid4

from fastapi import FastAPI
from pydantic import SecretStr
from sqlalchemy import delete, func, insert, select, text, update
from sqlalchemy.ext.asyncio import AsyncEngine

from app.ai.types import Classifier
from app.clock import Clock, ist_date
from app.config import Settings
from app.core.locks import lock_conversation, lock_shipment
from app.core.messages import add_message
from app.core.proposals import put_proposal
from app.core.rules import Payload, Reattempt, Slot
from app.core.tenants import Source, TenantContext
from app.crypto import Keyring
from app.db.engine import short_transaction
from app.db.lease import LeaseToken
from app.db.models import Conversation, Event, Message, Outbox, Shipment, TmsCall
from app.outbox.dispatch import Settlement
from app.outbox.enqueue import Confirmation, Enqueued, GateFacts, Refused, enqueue_confirmed
from app.outbox.settle import take_outcome
from app.safety.suppression import Stopped, record_stop
from app.services import Services
from app.tms.types import Action, Lane
from fake_tms.app import FakeTms, create_fake_tms
from fake_tms.transport import FakeTransport

PHONE = "9000000001"


def secret_settings(**extra: Any) -> dict[str, Any]:
    """Test-only secrets, different for each purpose."""
    return {
        "app_encryption_key": base64.urlsafe_b64encode(
            b"test-encryption-key-of-32-bytes!"
        ).decode(),
        "phone_hash_secret": "test-phone-secret-abcdefghijklmnop",
        "tenant_hash_secret": "test-tenant-secret-abcdefghijklmno",
        "webhook_secret": "test-webhook-secret-abcdefghijklmn",
        "demo_session_secret": "test-session-secret-abcdefghijklmn",
        **extra,
    }


async def allow(_facts: GateFacts) -> str | None:
    return None


@dataclass(slots=True)
class Chat:
    tenant: TenantContext
    shipment_id: UUID
    conversation_id: UUID
    awb: str


@dataclass(slots=True)
class World:
    engine: AsyncEngine
    clock: Clock
    tms: FakeTms
    app: FastAPI
    services: Services

    @classmethod
    def build(
        cls,
        engine: AsyncEngine,
        clock: Clock,
        *,
        seeded: int = 0,
        calls_per_minute: int | None = 30,
        classifier: Classifier | None = None,
        **settings: Any,
    ) -> "World":
        app = create_fake_tms(clock, seeded=seeded, calls_per_minute=calls_per_minute)
        services = Services.build(
            Settings(_env_file=None, app_env="test", **secret_settings(**settings)),
            engine,
            clock,
            transport=FakeTransport(app),
            classifier=classifier,
        )
        assert services is not None
        return cls(engine, clock, app.state.tms, app, services)

    def restarted(self, engine: AsyncEngine | None = None) -> "World":
        """A new process against the same database and the same TMS."""
        services = Services.build(
            self.services.settings,
            engine or self.engine,
            self.clock,
            transport=FakeTransport(self.app),
        )
        assert services is not None
        return World(engine or self.engine, self.clock, self.tms, self.app, services)

    @property
    def keyring(self) -> Keyring:
        return self.services.keyring

    # --- Set-up

    async def tenant(
        self, source: Source = Source.PILOT, *, key: str = "fake-key", openers: bool = False
    ) -> TenantContext:
        if key not in self.tms.tenants:
            self.tms.create_tenant(key)
        return await self.services.tenants.register(SecretStr(key), source, openers_enabled=openers)

    def new_ndr(
        self,
        tenant: TenantContext,
        *,
        phone: str = PHONE,
        name: str = "Test One",
        reason: str = "CUSTOMER_NOT_REACHABLE",
        **more: Any,
    ) -> str:
        """A failed delivery on the TMS. Returns its AWB."""
        owner = self.tms.tenants[tenant.credential.key.get_secret_value()]
        awb: str = self.tms.add_ndr(owner, reason, "en", name, phone, **more)["awb"]
        return awb

    async def read(self, tenant: TenantContext, awb: str) -> UUID:
        """Import one parcel and return its shipment id."""
        await self.services.hints.read_parcel(tenant.id, awb, lane=Lane.START, by="direct")
        async with short_transaction(self.engine) as connection:
            return (
                await connection.execute(
                    select(Shipment.id).where(Shipment.tenant_id == tenant.id, Shipment.awb == awb)
                )
            ).scalar_one()

    async def open_chat(
        self, tenant: TenantContext, awb: str | None = None, *, state: str = "OPENED"
    ) -> Chat:
        awb = awb or self.new_ndr(tenant, phone=f"9{uuid4().int % 10**9:09d}")
        shipment_id = await self.read(tenant, awb)
        now, conversation_id = self.clock.now(), uuid4()
        async with short_transaction(self.engine) as connection:
            case_id = await connection.scalar(
                select(Shipment.active_case_id).where(Shipment.id == shipment_id)
            )
            await connection.execute(
                insert(Conversation).values(
                    id=conversation_id,
                    tenant_id=tenant.id,
                    shipment_id=shipment_id,
                    case_id=case_id,
                    source=tenant.source,
                    state=state,
                    owner="AI",
                    version=1,
                    turns=1,
                    unclear_turns=0,
                    redirects=0,
                    created_at=now,
                    updated_at=now,
                    opened_at=now,
                )
            )
        return Chat(tenant, shipment_id, conversation_id, awb)

    # --- Steps

    async def use_up_calls(self, tenant: TenantContext, calls: int, *, seconds_ago: float) -> None:
        """Pretend that this key made exactly these calls lately."""
        moment = self.clock.now() - timedelta(seconds=seconds_ago)
        async with self.engine.begin() as connection:
            await connection.execute(delete(TmsCall))
            await connection.execute(
                insert(TmsCall),
                [
                    {"credential_id": tenant.credential.id, "lane": 1, "reserved_at": moment}
                    for _ in range(calls)
                ],
            )

    def slot(self, days: int = 1, slot: Slot = Slot.EVENING) -> Reattempt:
        day = ist_date(self.clock.now()).toordinal() + days
        return Reattempt(date=type(ist_date(self.clock.now())).fromordinal(day), slot=slot)

    async def propose(
        self, chat: Chat, payload: Payload, action: Action = Action.REATTEMPT
    ) -> Confirmation:
        """Show an offer, then return the yes that would confirm it."""
        async with short_transaction(self.engine) as connection:
            await lock_shipment(connection, chat.tenant.id, chat.shipment_id)
            conversation = await lock_conversation(connection, chat.tenant.id, chat.conversation_id)
            message_id = await add_message(
                connection,
                self.keyring,
                conversation,
                sender="ai",
                kind="reply",
                text="offer",
                display_text="offer",
                delivery_state="delivered",
                now=self.clock.now(),
            )
            proposal_id, digest = await put_proposal(
                connection,
                self.keyring,
                self.clock.now(),
                conversation,
                action,
                payload,
                shown_message_id=message_id,
            )
            await connection.execute(
                update(Conversation)
                .where(Conversation.id == chat.conversation_id)
                .values(turns=Conversation.turns + 1)
            )
        return Confirmation(
            chat.tenant.id, chat.conversation_id, proposal_id, digest, conversation.turns + 1
        )

    async def confirm(self, confirmation: Confirmation) -> Enqueued | Refused:
        return await enqueue_confirmed(self.engine, self.keyring, self.clock, confirmation, allow)

    async def enqueue(
        self, chat: Chat, payload: Payload, action: Action = Action.REATTEMPT
    ) -> UUID:
        answer = await self.confirm(await self.propose(chat, payload, action))
        assert isinstance(answer, Enqueued), answer
        return answer.outbox_id

    async def dispatch(
        self, outbox_id: UUID, *, seconds: float = 15, lane: Lane = Lane.INTERACTIVE
    ) -> Settlement:
        return await self.services.dispatcher.run(outbox_id, lane=lane, seconds=seconds)

    async def stop(self, chat: Chat) -> Stopped:
        async with short_transaction(self.engine) as connection:
            shipment = await lock_shipment(connection, chat.tenant.id, chat.shipment_id)
            return await record_stop(
                connection,
                self.keyring,
                self.clock.now(),
                shipment,
                origin="customer",
                conversation_id=chat.conversation_id,
            )

    async def lead(self) -> LeaseToken:
        """A leader lease that lasts for the whole test, whatever the simulated time does."""
        async with self.engine.begin() as connection:
            fence = await connection.scalar(
                text(
                    "INSERT INTO recovery.worker_leases AS l"
                    " (name, holder, fence, acquired_at, heartbeat_at, expires_at)"
                    " VALUES ('leader', :holder, 1, now(), now(), now() + interval '1 day')"
                    " ON CONFLICT (name) DO UPDATE SET holder = :holder, fence = l.fence + 1,"
                    " expires_at = now() + interval '1 day' RETURNING fence"
                ),
                {"holder": (holder := uuid4())},
            )
        return LeaseToken("leader", holder, int(fence))

    # --- What happened

    async def outcome(self, outbox_id: UUID) -> str | None:
        return await take_outcome(self.engine, self.keyring, self.clock, outbox_id)

    async def write_row(self, outbox_id: UUID) -> Any:
        async with self.engine.connect() as connection:
            return (await connection.execute(select(Outbox).where(Outbox.id == outbox_id))).one()

    async def chat_row(self, chat: Chat) -> Any:
        async with self.engine.connect() as connection:
            return (
                await connection.execute(
                    select(Conversation).where(Conversation.id == chat.conversation_id)
                )
            ).one()

    async def events(self, shipment_id: UUID) -> list[str]:
        async with self.engine.connect() as connection:
            rows = await connection.execute(
                select(Event.type).where(Event.shipment_id == shipment_id).order_by(Event.id)
            )
            return list(rows.scalars())

    async def count(self, table: Any, *where: Any) -> int:
        async with self.engine.connect() as connection:
            return (
                await connection.scalar(select(func.count()).select_from(table).where(*where))
            ) or 0

    async def messages(self, chat: Chat) -> list[tuple[str, str]]:
        async with self.engine.connect() as connection:
            rows = await connection.execute(
                select(Message.kind, Message.delivery_state)
                .where(Message.conversation_id == chat.conversation_id)
                .order_by(Message.seq)
            )
            return [(row.kind, row.delivery_state) for row in rows]

    def traffic(self, awb: str) -> list[str]:
        """The order of calls about one parcel, for example read, reattempt, read."""
        names = []
        for call in self.tms.calls_log:
            if call.awb == awb and "/shipments/" in call.path:
                names.append("read" if call.method == "GET" else call.path.rsplit("/", 1)[1])
        return names
