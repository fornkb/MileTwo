"""Who a TMS key belongs to, and what its traffic may do.

One key has one call budget but can hold separate tenants, for example the imported pilot
and the public demo. A key a judge sends lives in its own partition. The keys we run on are
refused there, so a judge can never read or drive our own data.
"""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum
from uuid import UUID, uuid4

from pydantic import SecretStr
from sqlalchemy import delete, exists, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from app.clock import Clock
from app.crypto import KEY_VERSION, Keyring
from app.db.engine import short_transaction
from app.db.models import (
    ALL_ACTIONS,
    ALL_LANGUAGES,
    BrandSettings,
    Shipment,
    Tenant,
    TmsCall,
    TmsCallCount,
    TmsCredential,
)
from app.tms.types import Credential

EVAL_LIFETIME = timedelta(days=14)


class Source(StrEnum):
    PILOT = "pilot"
    DEMO = "demo"
    EVAL = "eval"


class TenantRefused(Exception):
    """The code is safe to show and to log."""


@dataclass(frozen=True, slots=True)
class TenantContext:
    id: UUID
    source: Source
    mode: str
    spreads_stop_by_phone: bool
    openers_enabled: bool
    expires_at: datetime | None
    credential: Credential
    ai_enabled: bool = True
    remind_after: timedelta | None = None  # None: the value from the environment
    hand_over_after: timedelta | None = None

    def expired(self, now: datetime) -> bool:
        return self.expires_at is not None and self.expires_at <= now


@dataclass(frozen=True, slots=True)
class BrandPolicy:
    languages: tuple[str, ...] = ALL_LANGUAGES
    actions: tuple[str, ...] = ALL_ACTIONS
    tone: str = "friendly"


class Tenants:
    def __init__(
        self,
        engine: AsyncEngine,
        keyring: Keyring,
        clock: Clock,
        *,
        house_keys: Iterable[SecretStr] = (),
    ) -> None:
        self._engine = engine
        self._keyring = keyring
        self._clock = clock
        self._house = frozenset(keyring.credential_id(key) for key in house_keys)

    async def register(
        self, api_key: SecretStr, source: Source, *, openers_enabled: bool | None = None
    ) -> TenantContext:
        """Create the tenant or return the existing one. Safe to call at the same time.

        `openers_enabled` None keeps what is stored, which is off for a new tenant.
        """
        credential_id = self._keyring.credential_id(api_key)
        if source is Source.EVAL and credential_id in self._house:
            raise TenantRefused("reserved_key")
        partition = "eval" if source is Source.EVAL else "house"
        tenant_id = self._keyring.tenant_id(api_key, source)
        now = self._clock.now()
        expires = now + EVAL_LIFETIME if source is Source.EVAL else None
        async with short_transaction(self._engine) as connection:
            await self._keep_key(connection, api_key, partition)
            await connection.execute(
                insert(Tenant)
                .values(
                    id=tenant_id,
                    credential_id=credential_id,
                    partition=partition,
                    source=source,
                    mode="autonomous",
                    identity_policy="customer" if source is Source.PILOT else "shipment",
                    openers_enabled=bool(openers_enabled),
                    created_at=now,
                    expires_at=expires,
                )
                .on_conflict_do_update(
                    index_elements=["id"],
                    set_={"expires_at": expires}
                    if openers_enabled is None
                    else {"expires_at": expires, "openers_enabled": openers_enabled},
                )
            )
            return await load_tenant(connection, self._keyring, tenant_id)

    async def add_visitor(
        self, connection: AsyncConnection, api_key: SecretStr, *, expires_at: datetime
    ) -> UUID:
        """An own demo tenant for one visitor. All visitors share one key and its call budget."""
        await self._keep_key(connection, api_key, "house")
        tenant_id = uuid4()
        await connection.execute(
            insert(Tenant).values(
                id=tenant_id,
                credential_id=self._keyring.credential_id(api_key),
                partition="house",
                source=Source.DEMO,
                mode="autonomous",
                identity_policy="shipment",
                openers_enabled=True,
                created_at=self._clock.now(),
                expires_at=expires_at,
            )
        )
        return tenant_id

    async def _keep_key(
        self, connection: AsyncConnection, api_key: SecretStr, partition: str
    ) -> None:
        credential_id = self._keyring.credential_id(api_key)
        sealed = self._keyring.seal(api_key.get_secret_value().encode(), _context(credential_id))
        await connection.execute(
            insert(TmsCredential)
            .values(
                id=credential_id,
                partition=partition,
                api_key=sealed,
                key_version=KEY_VERSION,
                created_at=self._clock.now(),
            )
            .on_conflict_do_nothing()
        )
        actual = await connection.scalar(
            select(TmsCredential.partition)
            .where(TmsCredential.id == credential_id)
            .with_for_update(read=True, key_share=True)  # nobody may forget the key now
        )
        if actual is None:
            raise TenantRefused("key_refused")  # another request learned that just now
        if actual != partition:
            raise TenantRefused("key_in_other_partition")

    async def forget_refused(self, tenant: TenantContext) -> None:
        """The TMS refused this key. Do not keep it, unless parcels already depend on it."""
        credential = tenant.credential.id
        async with short_transaction(self._engine) as connection:
            # The call limiter takes the same lock, so no new call can refer to the key.
            await connection.execute(
                select(TmsCredential.id).where(TmsCredential.id == credential).with_for_update()
            )
            used = await connection.scalar(
                select(
                    exists().where(Shipment.credential_id == credential)
                    | exists().where(Tenant.credential_id == credential, Tenant.id != tenant.id)
                )
            )
            if used:
                return
            for table, column in (
                (TmsCall, TmsCall.credential_id),
                (TmsCallCount, TmsCallCount.credential_id),
                (Tenant, Tenant.credential_id),
                (TmsCredential, TmsCredential.id),
            ):
                await connection.execute(delete(table).where(column == credential))

    async def load(self, tenant_id: UUID) -> TenantContext:
        async with short_transaction(self._engine) as connection:
            return await load_tenant(connection, self._keyring, tenant_id)


async def load_tenant(
    connection: AsyncConnection, keyring: Keyring, tenant_id: UUID
) -> TenantContext:
    row = (
        await connection.execute(
            select(Tenant, TmsCredential.api_key)
            .join(TmsCredential, TmsCredential.id == Tenant.credential_id)
            .where(Tenant.id == tenant_id)
        )
    ).one()
    key = keyring.open(row.api_key, _context(row.credential_id)).decode()
    return TenantContext(
        id=row.id,
        source=Source(row.source),
        mode=row.mode,
        spreads_stop_by_phone=row.identity_policy == "customer",
        openers_enabled=row.openers_enabled,
        expires_at=row.expires_at,
        credential=Credential(row.credential_id, SecretStr(key)),
        ai_enabled=row.ai_enabled,
        remind_after=_minutes(row.remind_after_minutes),
        hand_over_after=_minutes(row.hand_over_after_minutes),
    )


async def is_paused(connection: AsyncConnection, tenant_id: UUID) -> bool:
    """Read again wherever the automation is about to speak or to act."""
    mode = await connection.scalar(select(Tenant.mode).where(Tenant.id == tenant_id))
    return bool(mode == "paused")


async def load_brand_policy(
    connection: AsyncConnection, tenant_id: UUID, brand: str
) -> BrandPolicy:
    row = (
        await connection.execute(
            select(BrandSettings).where(
                BrandSettings.tenant_id == tenant_id, BrandSettings.brand == brand
            )
        )
    ).one_or_none()
    if row is None:
        return BrandPolicy()
    return BrandPolicy(tuple(row.languages), tuple(row.actions), row.tone)


def _minutes(value: int | None) -> timedelta | None:
    return None if value is None else timedelta(minutes=value)


def _context(credential_id: UUID) -> str:
    return f"tms_credentials.api_key:{credential_id}"
