"""Shared fixtures.

Database tests need a real Postgres. They use TEST_DATABASE_URL only, never DATABASE_URL,
refuse anything that is not on this machine, and create a throwaway database per test.
A missing server is an error, not a skip, so an unrun suite can never look green.
"""

import asyncio
import os
import sys
from collections.abc import AsyncIterator, Callable, Iterator
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any
from uuid import uuid4

import psycopg
import pytest
from psycopg import sql
from sqlalchemy.engine import URL
from sqlalchemy.ext.asyncio import AsyncEngine

from app.config import Settings
from app.db.engine import create_engine
from app.db.migrate import upgrade_to_head
from app.db.url import parse_database_url
from tests.flaky_proxy import FlakyProxy

if TYPE_CHECKING:
    from tests.world import World


def pytest_asyncio_loop_factories(
    config: pytest.Config, item: pytest.Item
) -> dict[str, Callable[[], asyncio.AbstractEventLoop]]:
    """Same loop as app/__main__.py: psycopg cannot use the Windows proactor loop."""
    return {"app": asyncio.SelectorEventLoop if sys.platform == "win32" else asyncio.new_event_loop}


@pytest.fixture(autouse=True)
def _no_ambient_configuration(monkeypatch: pytest.MonkeyPatch) -> None:
    """The developer's shell and .env must not change results."""
    for name in Settings.model_fields:
        monkeypatch.delenv(name.upper(), raising=False)


@pytest.fixture
def make_settings() -> Callable[..., Settings]:
    def make(**values: Any) -> Settings:
        return Settings(_env_file=None, **{"app_env": "test", **values})

    return make


class FakeClock:
    def __init__(self) -> None:
        self.seconds = 1000.0
        self.start = datetime(2026, 12, 22, 12, 0, tzinfo=UTC)

    def now(self) -> datetime:
        return self.start + timedelta(seconds=self.seconds - 1000.0)

    def monotonic(self) -> float:
        return self.seconds

    def advance(self, seconds: float) -> None:
        self.seconds += seconds

    async def sleep(self, seconds: float) -> None:
        """Time passes at once. The yield lets other tasks run, as a real wait would."""
        self.advance(max(0.0, seconds))
        await asyncio.sleep(0)


@pytest.fixture
def fake_clock() -> FakeClock:
    return FakeClock()


# --- Postgres


class DatabaseFactory:
    def __init__(self, admin: URL) -> None:
        self._admin = admin
        self._created: list[str] = []

    def _connect(self) -> psycopg.Connection[Any]:
        return psycopg.connect(
            self._admin.set(drivername="postgresql").render_as_string(hide_password=False),
            autocommit=True,
            connect_timeout=5,
        )

    def create(self, template: str | None = None) -> URL:
        name = f"test_{uuid4().hex}"
        statement = sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name))
        if template is not None:
            statement += sql.SQL(" TEMPLATE {}").format(sql.Identifier(template))
        with self._connect() as connection:
            connection.execute(statement)
        self._created.append(name)
        return self._admin.set(database=name)

    def drop_all(self) -> None:
        with self._connect() as connection:
            for name in self._created:
                connection.execute(
                    sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(name))
                )


@pytest.fixture(scope="session")
def databases() -> Iterator[DatabaseFactory]:
    raw = os.environ.get("TEST_DATABASE_URL")
    if not raw:
        pytest.fail("TEST_DATABASE_URL is not set. Run: python -m tools.tasks test", pytrace=False)
    admin = parse_database_url(raw, production=False)
    if admin.host not in {"localhost", "127.0.0.1"}:
        pytest.fail("TEST_DATABASE_URL must be a server on this machine", pytrace=False)
    factory = DatabaseFactory(admin)
    yield factory
    factory.drop_all()


@pytest.fixture
def empty_database(databases: DatabaseFactory) -> URL:
    return databases.create()


@pytest.fixture(scope="session")
def migrated_template(databases: DatabaseFactory) -> str:
    url = databases.create()
    upgrade_to_head(url)
    assert url.database is not None
    return url.database


@pytest.fixture
def database(databases: DatabaseFactory, migrated_template: str) -> URL:
    return databases.create(template=migrated_template)


@pytest.fixture
async def engine(database: URL) -> AsyncIterator[AsyncEngine]:
    engine = create_engine(database)
    yield engine
    await engine.dispose()


@pytest.fixture
def world(engine: AsyncEngine, fake_clock: FakeClock) -> "World":
    """Real Postgres, the fake TMS and simulated time."""
    from tests.world import World

    return World.build(engine, fake_clock)


@pytest.fixture
async def proxy(database: URL) -> AsyncIterator[FlakyProxy]:
    async with FlakyProxy(database) as running:
        yield running
