"""Can this deployment serve real work right now? One short transaction answers it."""

import asyncio
from dataclasses import dataclass
from typing import Literal

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncEngine

from app.db.engine import short_transaction
from app.db.lease import LEADER_LEASE
from app.db.migrate import expected_head
from app.db.models import SCHEMA

State = Literal["ok", "unavailable", "not_configured", "mismatch", "stale", "unknown"]
READINESS_TIMEOUT_SECONDS = 2.5

_TABLES_EXIST = text(
    "SELECT to_regclass(:versions) IS NOT NULL AND to_regclass(:leases) IS NOT NULL"
)
_VERSION = text(f"SELECT version_num FROM {SCHEMA}.alembic_version")  # noqa: S608
_WORKER_FRESH = text(
    f"SELECT EXISTS (SELECT 1 FROM {SCHEMA}.worker_leases"  # noqa: S608
    " WHERE name = :name AND holder IS NOT NULL AND expires_at > clock_timestamp())"
)


@dataclass(frozen=True, slots=True)
class Readiness:
    database: State
    schema: State = "unknown"
    worker: State = "unknown"

    @property
    def ready(self) -> bool:
        return self.database == self.schema == self.worker == "ok"


async def check_readiness(
    engine: AsyncEngine | None, *, limit_seconds: float = READINESS_TIMEOUT_SECONDS
) -> Readiness:
    if engine is None:
        return Readiness(database="not_configured")
    try:
        async with asyncio.timeout(limit_seconds):
            return await _inspect(engine)
    except (SQLAlchemyError, OSError, TimeoutError):
        return Readiness(database="unavailable")


async def _inspect(engine: AsyncEngine) -> Readiness:
    async with short_transaction(engine, timeout_ms=2000) as connection:
        tables = {
            "versions": f"{SCHEMA}.alembic_version",
            "leases": f"{SCHEMA}.worker_leases",
        }
        if not await connection.scalar(_TABLES_EXIST, tables):
            return Readiness(database="ok", schema="mismatch")
        if await connection.scalar(_VERSION) != expected_head():
            return Readiness(database="ok", schema="mismatch")
        fresh = await connection.scalar(_WORKER_FRESH, {"name": LEADER_LEASE})
        return Readiness(database="ok", schema="ok", worker="ok" if fresh else "stale")
