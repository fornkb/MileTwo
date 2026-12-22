"""Fenced lease that keeps exactly one worker active.

Rules:
- Postgres time decides expiry, so host clock skew cannot create two leaders.
- Each operation is one short transaction. No connection is held between heartbeats, which
  also keeps this safe behind a pooler.
- A takeover increments the fence. Work that must not run twice calls assert_fence inside
  its own transaction, so a paused old leader fails instead of writing.
"""

from dataclasses import dataclass
from datetime import timedelta
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from app.db.engine import short_transaction
from app.db.models import SCHEMA

LEADER_LEASE = "leader"

# clock_timestamp() is read after any row lock wait. now() would be the transaction start.
_ACQUIRE = text(f"""
    INSERT INTO {SCHEMA}.worker_leases AS lease
        (name, holder, fence, acquired_at, heartbeat_at, expires_at)
    VALUES
        (:name, :holder, 1, clock_timestamp(), clock_timestamp(), clock_timestamp() + :ttl)
    ON CONFLICT (name) DO UPDATE SET
        holder = excluded.holder,
        fence = lease.fence + 1,
        acquired_at = clock_timestamp(),
        heartbeat_at = clock_timestamp(),
        expires_at = clock_timestamp() + :ttl
    WHERE lease.expires_at <= clock_timestamp() OR lease.holder = excluded.holder
    RETURNING fence
""")  # noqa: S608 - SCHEMA is a constant

_RENEW = text(f"""
    UPDATE {SCHEMA}.worker_leases
    SET heartbeat_at = clock_timestamp(), expires_at = clock_timestamp() + :ttl
    WHERE name = :name AND holder = :holder AND fence = :fence
      AND expires_at > clock_timestamp()
    RETURNING fence
""")  # noqa: S608

_RELEASE = text(f"""
    UPDATE {SCHEMA}.worker_leases
    SET holder = NULL, expires_at = clock_timestamp()
    WHERE name = :name AND holder = :holder AND fence = :fence
    RETURNING fence
""")  # noqa: S608

# The share lock blocks a takeover until the caller's transaction ends.
_ASSERT = text(f"""
    SELECT fence FROM {SCHEMA}.worker_leases
    WHERE name = :name AND holder = :holder AND fence = :fence
      AND expires_at > clock_timestamp()
    FOR SHARE
""")  # noqa: S608


class LeaseLost(Exception):
    pass


@dataclass(frozen=True, slots=True)
class LeaseToken:
    name: str
    holder: UUID
    fence: int

    def parameters(self) -> dict[str, object]:
        return {"name": self.name, "holder": self.holder, "fence": self.fence}


class LeaseStore:
    def __init__(self, engine: AsyncEngine, *, ttl: timedelta, name: str = LEADER_LEASE) -> None:
        self._engine = engine
        self._ttl = ttl
        self._name = name

    async def acquire(self, holder: UUID) -> LeaseToken | None:
        """Take a free or expired lease. Returns None while another holder is current.

        The same holder may acquire again, with a new fence. That recovers at once when the
        reply to an earlier acquire was lost and we do not know our token.
        """
        async with short_transaction(self._engine) as connection:
            fence = await connection.scalar(
                _ACQUIRE, {"name": self._name, "holder": holder, "ttl": self._ttl}
            )
        return None if fence is None else LeaseToken(self._name, holder, fence)

    async def renew(self, token: LeaseToken) -> bool:
        """Extend the lease. An expired lease is never revived, it must be re-acquired."""
        async with short_transaction(self._engine) as connection:
            fence = await connection.scalar(_RENEW, {**token.parameters(), "ttl": self._ttl})
        return fence is not None

    async def release(self, token: LeaseToken) -> bool:
        async with short_transaction(self._engine) as connection:
            fence = await connection.scalar(_RELEASE, token.parameters())
        return fence is not None


async def assert_fence(connection: AsyncConnection, token: LeaseToken) -> None:
    """Call first in any leader-only transaction."""
    if await connection.scalar(_ASSERT, token.parameters()) is None:
        raise LeaseLost
