"""The background worker inside the running app: start, wake, outage and overlap."""

import asyncio
import time
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from datetime import timedelta
from pathlib import Path

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import select, update
from sqlalchemy.engine import URL
from sqlalchemy.ext.asyncio import AsyncEngine

from app.api.middleware import RequestBoundary
from app.clock import SystemClock
from app.config import Settings
from app.db.lease import LeaseToken
from app.db.models import Case, Job, TmsScan
from app.main import create_app
from app.worker import Duty, LeaderWorker
from fake_tms.transport import serve
from tests.flaky_proxy import FlakyProxy
from tests.test_jobs_sleep import opened
from tests.world import World, secret_settings


async def until(condition: Callable[[], object], seconds: float = 15) -> None:
    async with asyncio.timeout(seconds):
        while not await condition():  # type: ignore[misc]
            await asyncio.sleep(0.05)


@asynccontextmanager
async def running(
    database: URL, tms: str, folder: Path
) -> AsyncIterator[tuple[FastAPI, httpx.AsyncClient]]:
    settings = Settings(
        _env_file=None,
        app_env="test",
        **secret_settings(
            database_url=database.render_as_string(hide_password=False),
            tms_base_url=tms,
            tms_api_key="fake-key",
        ),
    )
    app = create_app(settings, web_dist=folder)
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://test") as client,
    ):
        yield app, client


async def test_the_app_imports_at_start_and_a_webhook_wakes_it(
    engine: AsyncEngine, database: URL, tmp_path: Path
) -> None:
    world = World.build(engine, SystemClock(), seeded=60)
    world.tms.create_tenant("fake-key")
    async with serve(world.app) as tms, running(database, tms, tmp_path) as (_, client):

        async def imported() -> bool:
            return await world.count(TmsScan, TmsScan.completed_passes == 1) == 1

        await until(imported)
        assert await world.count(Case) == 60

        owner = world.tms.tenants["fake-key"]
        awb = world.tms.add_ndr(owner, "ADDRESS_ISSUE", "en", "Test", "9000000001")["awb"]
        started = time.monotonic()
        secret = secret_settings()["webhook_secret"]
        assert (await client.post(f"/hooks/tms/{secret}", json={"awb": awb})).status_code == 202

        async def seen() -> bool:
            return await world.count(Case) == 61

        await until(seen)
        assert time.monotonic() - started < 5, "the job duty otherwise looks every 15 seconds"


async def test_work_that_came_due_during_an_outage_is_done_after_it(
    engine: AsyncEngine, database: URL, tmp_path: Path
) -> None:
    world = World.build(engine, SystemClock())
    chat = await opened(world)
    async with (
        serve(world.app) as tms,
        FlakyProxy(database) as proxy,
        running(proxy.url, tms, tmp_path) as (_, client),
    ):

        async def ready() -> bool:
            return (await client.get("/readyz")).status_code == 200

        await until(ready)
        proxy.cut()
        async with engine.begin() as connection:
            await connection.execute(update(Job).values(due_at=world.clock.now()))
        await asyncio.sleep(1)
        assert await world.messages(chat) == []
        assert (await client.get("/healthz")).status_code == 200
        proxy.restore()

        async def reminded() -> bool:
            return await world.messages(chat) == [("reminder", "delivered")]

        await until(reminded, 25)
    async with engine.connect() as connection:
        due = await connection.scalar(select(Job.due_at).where(Job.kind == "handover"))
    assert due is not None
    assert due - world.clock.now() > timedelta(minutes=59)


async def test_two_running_apps_do_the_work_once(
    engine: AsyncEngine, database: URL, tmp_path: Path
) -> None:
    """A deploy overlaps for a while: the old process still runs when the new one starts."""
    world = World.build(engine, SystemClock(), seeded=120)
    chat = await opened(world)
    async with engine.begin() as connection:
        await connection.execute(update(Job).values(due_at=world.clock.now()))
    async with (
        serve(world.app) as tms,
        running(database, tms, tmp_path),
        running(database, tms, tmp_path),
    ):

        async def done() -> bool:
            return bool(await world.messages(chat)) and (
                await world.count(TmsScan, TmsScan.completed_passes >= 1) == 1
            )

        await until(done)
    assert await world.messages(chat) == [("reminder", "delivered")]
    assert await world.count(Case) == 121
    pages = [c for c in world.tms.calls_log if c.path == "/v1/ndr" and c.awb is None]
    assert len(pages) <= 4, "three pages, and at most one tail check"


async def test_a_broken_duty_slows_down_alone(engine: AsyncEngine) -> None:
    runs = {"good": 0, "bad": 0}

    async def good(_leader: LeaseToken) -> float:
        runs["good"] += 1
        return 0.05

    async def bad(_leader: LeaseToken) -> float:
        runs["bad"] += 1
        raise RuntimeError

    worker = LeaderWorker(engine, SystemClock(), duties=[Duty("good", good), Duty("bad", bad)])
    worker.start()
    try:
        await asyncio.sleep(2)
        assert runs["good"] >= 10
        assert runs["bad"] == 1
        worker.wake()
        await asyncio.sleep(0.2)
        assert runs["bad"] == 2, "a wake-up tries at once"
    finally:
        await worker.stop()


async def test_the_first_real_request_after_a_quiet_time_wakes_the_worker(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    now, woken = 1000.0, []

    async def inner(_scope: object, _receive: object, send: Callable[..., object]) -> None:
        await send({"type": "http.response.start", "status": 200, "headers": []})  # type: ignore[misc]
        await send({"type": "http.response.body", "body": b""})  # type: ignore[misc]

    monkeypatch.setattr("app.api.middleware.time.time", lambda: now)
    boundary = RequestBoundary(inner, on_first_after_idle=lambda: woken.append(now))
    transport = httpx.ASGITransport(boundary)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        await client.get("/")
        now += 290
        await client.get("/")
        assert woken == []
        now += 130 * 60
        await client.get("/healthz")
        await client.get("/readyz")
        assert woken == [], "an uptime monitor is not a customer"
        await client.get("/")
        await client.get("/")
        assert woken == [now]
