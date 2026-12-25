"""Async engine with a small pool, plus the one way to open a short transaction."""

from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager

from sqlalchemy import text
from sqlalchemy.engine import URL
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, create_async_engine

from app.clock import Clock

CONNECT_TIMEOUT_SECONDS = 5
# Deadlock, lock timeout, statement timeout.
_LOST_RACES = frozenset({"40P01", "55P03", "57014"})


def create_engine(url: URL) -> AsyncEngine:
    return create_async_engine(
        url,
        pool_size=5,
        max_overflow=0,
        pool_timeout=5,
        pool_pre_ping=True,
        pool_recycle=300,
        hide_parameters=True,
        connect_args={
            "connect_timeout": CONNECT_TIMEOUT_SECONDS,
            "application_name": "delivery-recovery",
        },
    )


@asynccontextmanager
async def short_transaction(
    engine: AsyncEngine, *, timeout_ms: int = 3000
) -> AsyncIterator[AsyncConnection]:
    """A transaction Postgres itself will abandon if it stalls.

    SET LOCAL ends with the transaction, so nothing leaks into the next pooled user.
    """
    async with engine.begin() as connection:
        await connection.execute(
            text(
                "SELECT set_config('statement_timeout', :limit, true),"
                " set_config('lock_timeout', :limit, true),"
                " set_config('idle_in_transaction_session_timeout', :limit, true)"
            ),
            {"limit": str(timeout_ms)},
        )
        yield connection


async def repeat_lost_races[T](
    clock: Clock,
    deadline: float,
    transaction: Callable[[], Awaitable[T]],
    *,
    also_lost_connections: bool = False,
) -> T:
    """Run one short transaction again when Postgres ended it because of other people's locks.

    Everything it did was rolled back. After a lost connection it may have been committed, so
    only a transaction that is safe to repeat may ask for that.
    """
    while True:
        try:
            return await transaction()
        except DBAPIError as error:
            lost_race = getattr(error.orig, "sqlstate", None) in _LOST_RACES
            lost_connection = also_lost_connections and error.connection_invalidated
            if not (lost_race or lost_connection) or clock.monotonic() >= deadline:
                raise
        await clock.sleep(0.05)
