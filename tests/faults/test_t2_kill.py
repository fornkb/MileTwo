"""T2: kill the real app in the middle of a write, start it again, and look.

The app runs as its own process, `python -m app`, against real Postgres and the fake TMS on
a real socket. The kill comes after the TMS saved the booking and before the app heard so.
FAULT_REAL_WAIT=1 waits for the leases of the dead process instead of ending them by hand.
"""

import asyncio
import contextlib
import os
import socket
import subprocess
import sys
import time
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest
from fastapi import FastAPI, Request, Response
from sqlalchemy import text
from sqlalchemy.engine import URL
from sqlalchemy.ext.asyncio import AsyncEngine
from starlette.middleware.base import RequestResponseEndpoint

from app.clock import SystemClock
from app.db.models import Message
from fake_tms.faults import Fault
from fake_tms.transport import serve
from tests.faults.report import save
from tests.world import World, secret_settings

ROOT = Path(__file__).resolve().parents[2]
REAL_WAIT = os.environ.get("FAULT_REAL_WAIT") == "1"


@contextlib.contextmanager
def app_process(database: URL, tms: str, log: Path) -> Iterator[subprocess.Popen[bytes]]:
    """The app gets only the variables listed here and what Python needs to start."""
    needed = ("PATH", "SYSTEMROOT", "TEMP", "TMP")
    env = {name: os.environ[name] for name in needed if name in os.environ}
    settings = secret_settings(
        app_env="test",
        port=str(_free_port()),
        database_url=database.render_as_string(hide_password=False),
        tms_base_url=tms,
        tms_api_key="fake-key",
    )
    env |= {name.upper(): str(value) for name, value in settings.items()}
    with log.open("ab") as output:
        process = subprocess.Popen(
            [sys.executable, "-m", "app"],
            cwd=ROOT,
            env=env,
            stdout=output,
            stderr=subprocess.STDOUT,
        )
        try:
            yield process
        finally:
            process.kill()
            process.wait(10)


async def until(condition: object, seconds: float, what: str) -> None:
    deadline = time.monotonic() + seconds
    while not await condition():  # type: ignore[operator]
        assert time.monotonic() < deadline, what
        await asyncio.sleep(0.02)


@pytest.mark.parametrize("saved", [True, False], ids=["after_saving", "before_saving"])
async def test_t2_kill_in_mid_write_then_restart(
    engine: AsyncEngine,
    database: URL,
    tmp_path: Path,
    saved: bool,
    record_property: Callable[[str, object], None],
) -> None:
    world = World.build(engine, SystemClock())
    if not saved:
        _hang_first_booking(world.app)
    chat = await world.open_chat(await world.tenant())
    write = await world.enqueue(chat, world.slot(_weekday(world)))
    world.tms.faults.slow_seconds = 30
    if saved:
        world.tms.faults.next("write", Fault.SLOW)
    log = tmp_path / "app.log"

    async def sent() -> bool:
        return any(call.path.endswith("/reattempt") for call in world.tms.calls_log)

    async def finished() -> bool:
        return bool((await world.write_row(write)).state == "SUCCEEDED")

    async with serve(world.app) as tms:
        with app_process(database, tms, log):
            await until(sent, 20, "the first process sends the booking")
            await asyncio.sleep(0.1)
        row = await world.write_row(write)
        assert row.state == "IN_FLIGHT", "nobody could record what happened"
        assert world.tms.bookings(chat.awb) == int(saved)
        assert await world.count(Message, Message.kind == "outcome") == 0

        killed = time.monotonic()
        if not REAL_WAIT:
            await _skip_the_lease_waits(engine)
        with app_process(database, tms, log):
            await until(finished, 150 if REAL_WAIT else 40, "the second process settles it")
        recovered = time.monotonic() - killed

    record_property("bookings", world.tms.bookings(chat.awb))
    record_property("duplicate_bookings", max(0, world.tms.bookings(chat.awb) - 1))
    record_property("restart_to_settled_seconds", round(recovered, 1))
    assert world.tms.bookings(chat.awb) == 1
    sent_keys = [c.key for c in world.tms.calls_log if c.path.endswith("/reattempt")]
    assert len(sent_keys) == (1 if saved else 2)
    assert len(set(sent_keys)) == 1
    row = await world.write_row(write)
    assert (row.ever_uncertain, row.receipt["via"]) == (True, "read")
    told = await world.outcome(write)
    assert told is not None
    assert told.startswith("Done. Your delivery is scheduled for ")
    assert await world.outcome(write) == told
    assert await world.count(Message, Message.kind == "outcome") == 1
    written = log.read_text(encoding="utf-8")
    assert chat.awb not in written
    assert "fake-key" not in written
    save(
        f"t2_{'after' if saved else 'before'}_saving",
        bookings=1,
        messages=1,
        booking_requests=len(sent_keys),
        waited_for_leases=REAL_WAIT,
        seconds_from_restart_to_settled=round(recovered, 1),
    )


def _free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


def _weekday(world: World) -> int:
    """Tomorrow, or the day after when tomorrow is a Sunday."""
    return 2 if world.slot(1).date.weekday() == 6 else 1


def _hang_first_booking(app: FastAPI) -> None:
    """The request arrives, but the TMS does nothing with it until the caller is gone."""
    hung: list[bool] = []

    @app.middleware("http")
    async def hang(request: Request, call_next: RequestResponseEndpoint) -> Response:
        if request.url.path.endswith("/reattempt") and not hung:
            hung.append(True)
            await asyncio.sleep(30)
            return Response(status_code=503)
        return await call_next(request)


async def _skip_the_lease_waits(engine: AsyncEngine) -> None:
    """The dead process still holds a 30 s leader lease and a 60 s write lease."""
    async with engine.begin() as connection:
        await connection.execute(
            text("UPDATE recovery.worker_leases SET expires_at = now() - interval '1 second'")
        )
        await connection.execute(
            text("UPDATE recovery.outbox SET lease_expires_at = now() - interval '1 second'")
        )
