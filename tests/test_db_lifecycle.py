"""The whole app against a real database, including outages."""

import asyncio
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from pathlib import Path
from typing import NoReturn

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.engine import URL
from sqlalchemy.exc import ProgrammingError
from sqlalchemy.ext.asyncio import AsyncEngine

import app.main
from app.config import Settings
from app.db.engine import create_engine
from app.db.readiness import Readiness, check_readiness
from app.main import create_app
from app.worker import LeaderWorker
from tests.conftest import FakeClock
from tests.flaky_proxy import FlakyProxy

MakeSettings = Callable[..., Settings]


@asynccontextmanager
async def running(settings: Settings, web_dist: Path) -> AsyncIterator[httpx.AsyncClient]:
    app = create_app(settings, web_dist=web_dist)
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://test") as client,
    ):
        yield client


def plain(url: URL) -> str:
    return url.render_as_string(hide_password=False)


async def until_ready(client: httpx.AsyncClient, seconds: float = 20) -> None:
    async with asyncio.timeout(seconds):
        while (await client.get("/readyz")).status_code != 200:
            await asyncio.sleep(0.1)


async def test_empty_database_migrates_becomes_ready_and_shuts_down_cleanly(
    make_settings: MakeSettings, empty_database: URL, tmp_path: Path
) -> None:
    settings = make_settings(database_url=plain(empty_database), migrate_on_start=True)
    async with running(settings, tmp_path) as client:
        await until_ready(client)
        checks = (await client.get("/readyz")).json()
        assert checks == {
            "status": "ready",
            "checks": {"database": "ok", "schema": "ok", "worker": "ok"},
        }
    engine = create_engine(empty_database)
    async with engine.connect() as connection:
        released = await connection.scalar(
            text("SELECT holder IS NULL FROM recovery.worker_leases")
        )
        others = await connection.scalar(
            text(
                "SELECT count(*) FROM pg_stat_activity"
                " WHERE datname = current_database() AND pid <> pg_backend_pid()"
            )
        )
    await engine.dispose()
    assert released is True
    assert others == 0, "every pooled connection must be closed on shutdown"


async def test_outage_is_visible_and_recovers_while_liveness_costs_nothing(
    make_settings: MakeSettings, proxy: FlakyProxy, tmp_path: Path
) -> None:
    async with running(make_settings(database_url=plain(proxy.url)), tmp_path) as client:
        await until_ready(client)
        proxy.cut()
        down = await client.get("/readyz")
        assert down.status_code == 503
        assert down.json()["checks"]["database"] == "unavailable"
        assert "127.0.0.1" not in down.text

        proxy.restore()
        await until_ready(client)
        # The worker sleeps ten seconds between heartbeats, so any traffic here is ours.
        before = (proxy.connections, proxy.bytes_to_database)
        replies = [await client.get("/healthz") for _ in range(200)]
        assert {reply.status_code for reply in replies} == {200}
        assert (proxy.connections, proxy.bytes_to_database) == before


async def test_boot_without_a_database_then_recover_without_a_restart(
    make_settings: MakeSettings, empty_database: URL, tmp_path: Path
) -> None:
    async with FlakyProxy(empty_database) as proxy:
        proxy.cut()
        settings = make_settings(database_url=plain(proxy.url), migrate_on_start=True)
        async with running(settings, tmp_path) as client:
            assert (await client.get("/healthz")).status_code == 200
            assert (await client.get("/readyz")).status_code == 503
            proxy.restore()
            await until_ready(client)


async def test_broken_migration_stops_the_process(
    make_settings: MakeSettings,
    database: URL,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def broken(_url: URL) -> NoReturn:
        raise ProgrammingError("bad", None, Exception("bad"))

    monkeypatch.setattr(app.main, "upgrade_to_head", broken)
    settings = make_settings(database_url=plain(database), migrate_on_start=True)
    with pytest.raises(ProgrammingError):
        async with running(settings, tmp_path):
            pass


async def test_readiness_names_the_failing_part(
    engine: AsyncEngine, empty_database: URL, fake_clock: FakeClock
) -> None:
    assert await check_readiness(engine) == Readiness("ok", "ok", "stale")
    worker = LeaderWorker(engine, fake_clock)
    await worker.tick()
    assert (await check_readiness(engine)).ready
    async with engine.begin() as connection:
        await connection.execute(
            text("UPDATE recovery.worker_leases SET expires_at = clock_timestamp()")
        )
    assert await check_readiness(engine) == Readiness("ok", "ok", "stale")
    async with engine.begin() as connection:
        await connection.execute(text("UPDATE recovery.alembic_version SET version_num = 'old'"))
    assert await check_readiness(engine) == Readiness("ok", "mismatch")

    unmigrated = create_engine(empty_database)
    assert await check_readiness(unmigrated) == Readiness("ok", "mismatch")
    await unmigrated.dispose()


async def test_readiness_gives_up_quickly_on_a_stuck_database(engine: AsyncEngine) -> None:
    async with engine.begin() as connection:
        await connection.execute(text("LOCK TABLE recovery.worker_leases IN ACCESS EXCLUSIVE MODE"))
        started = asyncio.get_running_loop().time()
        result = await check_readiness(engine, limit_seconds=0.5)
        assert result == Readiness("unavailable")
        assert asyncio.get_running_loop().time() - started < 2
