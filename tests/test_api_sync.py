"""Sync now: one run for everybody, only own parcels, and an end whatever the TMS does."""

import asyncio
from collections.abc import AsyncIterator
from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select, update
from sqlalchemy.engine import URL

from app.console.sync import DEMO_SYNC
from app.db.models import Case, Event, Job, Shipment, SyncRun, Tenant
from app.tms.types import Lane
from fake_tms.faults import Fault
from tests.desk_world import DEMO_KEY, PILOT_KEY, Browser, DeskWorld

PATH = "/api/ops/sync"
REAL_SECONDS = 20


@pytest.fixture
async def desk(database: URL) -> AsyncIterator[DeskWorld]:
    async with DeskWorld.running(database) as world:
        yield world


async def visitor_with(desk: DeskWorld, parcels: int) -> tuple[Browser, UUID, set[str]]:
    """A visitor with this many more parcels, once the worker is done with the first ones."""
    before = await tenants(desk)
    browser = await desk.visitor()
    (tenant_id,) = await tenants(desk) - before
    await quiet(desk)
    for _ in range(parcels):
        awb = desk.new_parcel(DEMO_KEY)
        await desk.services.hints.read_parcel(tenant_id, awb, lane=Lane.START, by="direct")
    async with desk.engine.connect() as connection:
        own = await connection.scalars(select(Shipment.awb).where(Shipment.tenant_id == tenant_id))
        return browser, tenant_id, set(own)


async def tenants(desk: DeskWorld) -> set[UUID]:
    async with desk.engine.connect() as connection:
        rows = await connection.scalars(select(Tenant.id).where(Tenant.source == "demo"))
        return set(rows)


async def quiet(desk: DeskWorld) -> None:
    """Wait until no job is due, so that only the test makes calls."""
    async with asyncio.timeout(REAL_SECONDS):
        while await desk.count(Job, Job.done_at.is_(None), Job.due_at <= desk.clock.now()):
            await asyncio.sleep(0.02)


async def ended(desk: DeskWorld, browser: Browser, job_id: str, *, step: float = 5) -> Any:
    """Watch a run as the page would. `step` lets simulated time pass between two looks."""
    worker = desk.app.state.worker
    async with asyncio.timeout(REAL_SECONDS):
        while True:
            reply = await browser.get(f"{PATH}/{job_id}")
            assert reply.status == 200, reply.body
            if reply.body["state"] in ("done", "failed"):
                return reply.body
            desk.clock.advance(step)  # a refresh may have to wait for a free call
            await worker.tick()  # simulated time can outrun the real heartbeat
            if step:
                worker.wake()
            await asyncio.sleep(0.05)


def reads(desk: DeskWorld) -> list[str | None]:
    return [call.awb for call in desk.tms.calls_log if call.path == "/v1/ndr"]


async def test_a_visitor_refreshes_only_the_own_parcels(desk: DeskWorld) -> None:
    _, _, others = await visitor_with(desk, 2)
    visitor, tenant_id, own = await visitor_with(desk, 5)
    assert not others & own
    never = (await visitor.get(PATH)).body
    assert (never["state"], never["job_id"], never["last_success_at"]) == ("never", None, None)
    desk.tms.calls_log.clear()

    pressed = await visitor.post(PATH)
    assert pressed.status == 202
    assert (pressed.body["total"], pressed.body["done"]) == (len(own), 0)
    assert pressed.body["requested_at"].endswith("+05:30")
    result = await ended(desk, visitor, pressed.body["job_id"])
    assert (result["state"], result["done"], result["failed"]) == ("done", len(own), 0)
    assert (result["retryable"], result["last_success_at"] is not None) == (False, True)
    assert sorted(map(str, reads(desk))) == sorted(own)
    assert (await visitor.get(PATH)).body["job_id"] == pressed.body["job_id"]
    async with desk.engine.connect() as connection:
        events = await connection.execute(
            select(Event.type, Event.actor)
            .where(Event.tenant_id == tenant_id, Event.type.like("sync_%"))
            .order_by(Event.id)
        )
        assert [tuple(row) for row in events] == [
            ("sync_requested", "operator:visitor"),
            ("sync_finished", "worker"),
        ]


async def test_a_refresh_brings_in_what_changed(desk: DeskWorld) -> None:
    visitor, tenant_id, _ = await visitor_with(desk, 1)
    awb = desk.new_parcel(DEMO_KEY, brand="Old Brand")
    await desk.services.hints.read_parcel(tenant_id, awb, lane=Lane.START, by="direct")
    before = await desk.count(Case, Case.tenant_id == tenant_id)
    await desk.tms.fail_again(awb, at=desk.clock.now())
    job = (await visitor.post(PATH)).body["job_id"]
    assert (await ended(desk, visitor, job))["state"] == "done"
    assert await desk.count(Case, Case.tenant_id == tenant_id) == before + 1


async def test_presses_at_the_same_time_share_one_run(desk: DeskWorld) -> None:
    visitor, tenant_id, own = await visitor_with(desk, 3)
    desk.tms.calls_log.clear()
    replies = await asyncio.gather(*(visitor.post(PATH) for _ in range(4)))
    # A very fast run may already be over for the last press. That is the cooldown then.
    assert {reply.status for reply in replies} <= {202, 429}
    jobs = {reply.body["job_id"] for reply in replies if reply.status == 202}
    assert len(jobs) == 1
    await ended(desk, visitor, jobs.pop())
    assert await desk.count(SyncRun, SyncRun.tenant_id == tenant_id) == 1
    assert len(reads(desk)) == len(own)


async def test_a_second_person_joins_the_open_run(desk: DeskWorld) -> None:
    one, two = await desk.staff("agent-one"), await desk.staff("agent-two")
    first, second = await asyncio.gather(one.post(PATH), two.post(PATH))
    assert (first.status, second.status) == (202, 202)
    assert first.body["job_id"] == second.body["job_id"]


async def test_after_a_run_comes_a_break(desk: DeskWorld) -> None:
    visitor, _, _ = await visitor_with(desk, 1)
    job = (await visitor.post(PATH)).body["job_id"]
    result = await ended(desk, visitor, job)
    assert 0 < result["cooldown_seconds"] <= 300
    refused = await visitor.post(PATH)
    assert (refused.status, refused.body["error"]["code"]) == (429, "sync_cooldown")
    assert refused.retry_after is not None
    assert 0 < refused.retry_after <= 300
    desk.clock.advance(refused.retry_after)
    again = await visitor.post(PATH)
    assert again.status == 202
    assert again.body["job_id"] != job


async def test_a_silent_tms_fails_the_run_and_a_retry_works(desk: DeskWorld) -> None:
    visitor, _, own = await visitor_with(desk, 4)
    desk.tms.faults.outage = Fault.UNREACHABLE
    job = (await visitor.post(PATH)).body["job_id"]
    result = await ended(desk, visitor, job)
    assert (result["state"], result["done"], result["failed"]) == ("failed", 0, len(own))
    assert result["retryable"] is True
    assert result["last_success_at"] is None
    desk.tms.faults.outage = None
    desk.clock.advance(result["cooldown_seconds"])
    again = await visitor.post(PATH)
    assert again.status == 202
    result = await ended(desk, visitor, again.body["job_id"], step=5)
    assert (result["state"], result["done"]) == ("done", len(own))


async def test_waiting_for_a_free_call_is_not_a_failure(desk: DeskWorld) -> None:
    """All visitors share the calls of a minute, and a refresh goes last."""
    visitor, tenant_id, own = await visitor_with(desk, 3)
    credential = (await desk.services.tenants.load(tenant_id)).credential
    for _ in range(14):
        assert await desk.services.client.reserve(credential, Lane.INTERACTIVE) is not None
    desk.tms.calls_log.clear()
    began = desk.clock.monotonic()
    job = (await visitor.post(PATH)).body["job_id"]
    await quiet(desk)
    waiting = (await visitor.get(f"{PATH}/{job}")).body
    assert (waiting["state"], waiting["failed"], reads(desk)) == ("queued", 0, [])
    assert desk.clock.monotonic() - began < 10, "the worker went on with other work"
    result = await ended(desk, visitor, job, step=5)
    assert (result["state"], result["done"], result["failed"]) == ("done", len(own), 0)


async def test_a_crash_in_the_middle_continues_where_it_stopped(
    desk: DeskWorld, monkeypatch: pytest.MonkeyPatch
) -> None:
    visitor, _, own = await visitor_with(desk, 5)
    desk.clock.advance(61)  # the openers used up calls, and a wait for a call is a try as well
    await desk.app.state.worker.tick()
    hints, tried, read = desk.services.hints, list[str](), list[str]()
    real = hints.read_parcel

    async def breaks_once(tenant: UUID, awb: str, **options: Any) -> Any:
        tried.append(awb)
        if len(tried) == 4:
            raise RuntimeError("the process has a bug")
        result = await real(tenant, awb, **options)  # no free call raises, and it is tried again
        read.append(awb)
        return result

    monkeypatch.setattr(hints, "read_parcel", breaks_once)
    job = (await visitor.post(PATH)).body["job_id"]
    result = await ended(desk, visitor, job, step=5)
    assert (result["state"], result["done"], result["failed"]) == ("done", len(own), 0)
    assert tried[3] == tried[4], "it goes on with the parcel that broke"
    assert sorted(read) == sorted(own), "nothing that was read before the crash is read again"
    assert await desk.count(Job, Job.kind == DEMO_SYNC, Job.done_at.is_(None)) == 0


async def test_no_run_stays_open_for_ever(desk: DeskWorld) -> None:
    visitor, _, _ = await visitor_with(desk, 1)
    desk.app.state.services.hints.read_parcel = None  # every pass of the job breaks
    job = (await visitor.post(PATH)).body["job_id"]
    await quiet(desk)
    async with desk.engine.begin() as connection:
        await connection.execute(update(Job).values(due_at=desk.clock.now()))
    desk.clock.advance(31 * 60)
    result = await ended(desk, visitor, job, step=5)
    assert result["state"] == "failed"
    assert result["failed"] >= 1
    assert result["retryable"] is True


async def test_only_the_right_people_see_and_start_a_run(desk: DeskWorld) -> None:
    visitor, _, _ = await visitor_with(desk, 1)
    other, nobody = await desk.visitor(), await desk.browser()
    assert (await nobody.post(PATH)).status == 401
    assert (await nobody.get(PATH)).status == 401
    assert (await visitor.post(PATH, X_CSRF_Token="")).status == 403
    assert await desk.count(SyncRun) == 0
    job = (await visitor.post(PATH)).body["job_id"]
    assert (await nobody.get(f"{PATH}/{job}")).status == 401
    for path in (f"{PATH}/{job}", f"{PATH}/{uuid4()}"):
        assert (await other.get(path)).status == 404
    assert (await other.get(PATH)).body["job_id"] is None
    staff_job = (await (await desk.staff()).post(PATH)).body["job_id"]
    assert (await visitor.get(f"{PATH}/{staff_job}")).status == 404


async def test_staff_hurry_the_sweep_and_see_its_end(desk: DeskWorld) -> None:
    for _ in range(60):
        desk.new_parcel(PILOT_KEY)
    staff = await desk.staff()
    pilot = await desk.pilot()
    pressed = await staff.post(PATH)
    assert pressed.status == 202
    result = await ended(desk, staff, pressed.body["job_id"], step=5)
    assert (result["state"], result["done"], result["total"]) == ("done", 60, 60)
    assert result["last_success_at"] is not None
    assert await desk.count(Case, Case.tenant_id == pilot.id) == 60
    assert (await staff.post(PATH)).status == 429


async def test_a_sweep_that_cannot_read_ends_as_failed(desk: DeskWorld) -> None:
    desk.new_parcel(PILOT_KEY)
    desk.new_parcel(PILOT_KEY)
    staff = await desk.staff()
    first = await staff.post(PATH)
    seen = await ended(desk, staff, first.body["job_id"], step=10)
    assert (seen["state"], seen["total"]) == ("done", 2)
    desk.clock.advance(seen["cooldown_seconds"] or 0)
    desk.tms.faults.outage = Fault.UNREACHABLE
    job = (await staff.post(PATH)).body["job_id"]
    result = await ended(desk, staff, job, step=10)
    assert (result["state"], result["failed"], result["retryable"]) == ("failed", 2, True)
    assert result["done"] == 0, "nothing was read, so nothing is called read"
    desk.tms.faults.outage = None
    desk.clock.advance(result["cooldown_seconds"] or 0)
    again = await staff.post(PATH)
    assert again.status == 202
    assert (await ended(desk, staff, again.body["job_id"], step=10))["state"] == "done"
