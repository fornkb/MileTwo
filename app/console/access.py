"""Who is at the desk. Two ways in, and both end in a random cookie that we store as a digest.

- Enter demo: no login. The visitor gets an own demo tenant with a few synthetic parcels. It
  ends by itself after some hours, and nothing in it is shared with another visitor.
- Staff: a name and a personal code from STAFF_ACCESS. They work on our own tenant.
"""

from dataclasses import dataclass, field
from datetime import timedelta
from uuid import UUID, uuid4

from pydantic import SecretStr
from sqlalchemy import func, insert, select, update
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from app.clock import Clock
from app.console.demo import queue_first_cases
from app.console.scope import Scope
from app.core.tenants import Source, Tenants
from app.crypto import SessionKeys
from app.db.engine import short_transaction
from app.db.models import DeskSession, Tenant
from app.limits import RecentCalls

DEMO_LIFETIME = timedelta(hours=6)
STAFF_LIFETIME = timedelta(hours=10)
VISITOR = "visitor"
# Every new demo costs calls of the one demo key, and rows in a small free database.
MAX_OPEN_DEMOS = 60
MAX_NEW_DEMOS = 12
NEW_DEMOS_WITHIN = timedelta(minutes=10)
MAX_NEW_FROM_ONE = 3  # address, within the same time


class AccessRefused(Exception):
    """The code is safe to show and to log."""

    def __init__(self, code: str, retry_after: float | None = None) -> None:
        super().__init__(code)
        self.code = code
        self.retry_after = retry_after


@dataclass(frozen=True, slots=True)
class SignedIn:
    scope: Scope
    token: str = field(repr=False)  # for the cookie. Shown to nobody else


class Access:
    def __init__(
        self,
        engine: AsyncEngine,
        clock: Clock,
        tenants: Tenants,
        keys: SessionKeys,
        *,
        demo_key: SecretStr | None,
        staff: dict[str, SecretStr],
    ) -> None:
        self._engine = engine
        self._clock = clock
        self._tenants = tenants
        self._keys = keys
        self._demo_key = demo_key
        self._staff = staff
        self._entries = RecentCalls(
            clock, limit=MAX_NEW_FROM_ONE, seconds=NEW_DEMOS_WITHIN.total_seconds()
        )

    @property
    def demo_available(self) -> bool:
        return self._demo_key is not None

    async def enter_demo(self, address: str | None = None) -> SignedIn:
        """The parcels are created by the worker, so this answers at once.

        `address` only counts in memory. It is never stored or logged.
        """
        if self._demo_key is None:
            raise AccessRefused("demo_unavailable")
        wait = None if address is None else self._entries.wait_for(address)
        if wait is not None:
            raise AccessRefused("demo_full", retry_after=wait)
        now = self._clock.now()
        async with short_transaction(self._engine) as connection:
            await self._limit_demos(connection)
            tenant_id = await self._tenants.add_visitor(
                connection, self._demo_key, expires_at=now + DEMO_LIFETIME
            )
            await queue_first_cases(connection, tenant_id, now)
            return await self._open(connection, "demo", tenant_id, VISITOR, DEMO_LIFETIME)

    def knows(self, name: str, code: str) -> bool:
        """A wrong name and a wrong code look the same to the caller."""
        expected = self._staff.get(name)
        same = self._keys.same_code(code, expected or SecretStr(self._keys.new_token()))
        return expected is not None and same

    async def sign_in(self, name: str, code: str, pilot_tenant: UUID | None) -> SignedIn:
        if not self.knows(name, code):
            raise AccessRefused("wrong_code")
        if pilot_tenant is None:
            raise AccessRefused("pilot_not_configured")
        async with short_transaction(self._engine) as connection:
            return await self._open(connection, "staff", pilot_tenant, name, STAFF_LIFETIME)

    async def who(self, token: str) -> Scope | None:
        """None for an unknown, ended or expired session.

        Staff who were removed or got a new code are unknown too, because their digest is gone.
        """
        digests = {self._keys.session_digest(token): VISITOR}
        digests |= {self._digest(token, name): name for name in self._staff}
        async with short_transaction(self._engine) as connection:
            row = (
                await connection.execute(
                    select(DeskSession).where(
                        DeskSession.token_digest.in_(digests),
                        DeskSession.ended_at.is_(None),
                        DeskSession.expires_at > self._clock.now(),
                    )
                )
            ).one_or_none()
        if row is None or digests[row.token_digest] != row.operator:
            return None
        return Scope(row.id, row.kind, row.operator, row.tenant_id, row.expires_at)

    async def leave(self, scope: Scope) -> None:
        """Nobody can come back to a demo, so it ends too and makes room for the next one."""
        now = self._clock.now()
        async with short_transaction(self._engine) as connection:
            await connection.execute(
                update(DeskSession)
                .where(DeskSession.id == scope.session_id, DeskSession.ended_at.is_(None))
                .values(ended_at=now)
            )
            if scope.kind == "demo":
                await connection.execute(
                    update(Tenant)
                    .where(Tenant.id == scope.tenant_id, Tenant.source == Source.DEMO)
                    .values(expires_at=func.least(Tenant.expires_at, now))
                )

    def csrf_token(self, scope: Scope) -> str:
        return self._keys.csrf_token(scope.session_id)

    def _digest(self, token: str, operator: str) -> str:
        return self._keys.session_digest(token, self._staff.get(operator))

    async def _limit_demos(self, connection: AsyncConnection) -> None:
        """Two visitors at the same moment may pass together. The limit is a rough one."""
        now = self._clock.now()
        still_open, recent = (
            await connection.execute(
                select(
                    func.count().filter(Tenant.expires_at > now),
                    func.count().filter(Tenant.created_at > now - NEW_DEMOS_WITHIN),
                ).where(Tenant.source == Source.DEMO)
            )
        ).one()
        if recent >= MAX_NEW_DEMOS or still_open >= MAX_OPEN_DEMOS:
            raise AccessRefused("demo_full", retry_after=NEW_DEMOS_WITHIN.total_seconds())

    async def _open(
        self,
        connection: AsyncConnection,
        kind: str,
        tenant_id: UUID,
        operator: str,
        lifetime: timedelta,
    ) -> SignedIn:
        now, session_id, token = self._clock.now(), uuid4(), self._keys.new_token()
        await connection.execute(
            insert(DeskSession).values(
                id=session_id,
                kind=kind,
                tenant_id=tenant_id,
                operator=operator,
                token_digest=self._digest(token, operator),
                created_at=now,
                expires_at=now + lifetime,
            )
        )
        scope = Scope(
            session_id,
            "demo" if kind == "demo" else "staff",
            operator,
            tenant_id,
            now + lifetime,
        )
        return SignedIn(scope, token)
