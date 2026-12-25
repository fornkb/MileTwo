"""Every open NDR is found once, through restarts, overlaps, changes and lost webhooks."""

import asyncio
from datetime import timedelta

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core.tenants import Source, TenantContext
from app.db.lease import LeaseLost, LeaseToken
from app.db.models import Case, Event, TmsScan
from app.ingest.scan import ScanRefused
from fake_tms.faults import Fault
from tests.conftest import FakeClock
from tests.world import World


async def scan_until(
    world: World, tenant: TenantContext, leader: LeaseToken, passes: int, *, steps: int = 400
) -> None:
    """Do what the worker does, and let time pass between the steps."""
    for _ in range(steps):
        if (await progress(world)).completed_passes >= passes:
            return
        await world.clock.sleep(await world.services.scanner.step(tenant, leader))
    pytest.fail("the walk did not end")


async def progress(world: World) -> TmsScan:
    async with world.engine.connect() as connection:
        return (await connection.execute(select(TmsScan))).one()  # type: ignore[return-value]


def pages_read(world: World) -> int:
    return sum(call.path == "/v1/ndr" and call.awb is None for call in world.tms.calls_log)


async def start(engine: AsyncEngine, clock: FakeClock, seeded: int) -> tuple[World, TenantContext]:
    world = World.build(engine, clock, seeded=seeded)
    tenant = await world.tenant()
    await world.services.scanner.ensure(tenant)
    return world, tenant


async def test_2000_events_from_40_pages_with_a_restart_in_the_middle(
    engine: AsyncEngine, fake_clock: FakeClock
) -> None:
    world, tenant = await start(engine, fake_clock, 2000)
    leader = await world.lead()
    world.tms.faults.randomize(7, 0.2, per_shipment=6)
    for _ in range(15):
        await fake_clock.sleep(await world.services.scanner.step(tenant, leader))
    stopped_at = (await progress(world)).next_page
    assert stopped_at == 16

    later = world.restarted()
    await later.services.scanner.ensure(tenant)
    assert (await progress(world)).next_page == stopped_at, "a restart keeps the place"
    await scan_until(later, tenant, await later.lead(), 1)

    async with engine.connect() as connection:
        cases, ndrs, parcels = (
            await connection.execute(
                select(
                    func.count(),
                    func.count(Case.ndr_id.distinct()),
                    func.count(Case.shipment_id.distinct()),
                )
            )
        ).one()
    assert (cases, ndrs, parcels) == (2000, 2000, 2000)
    good = [call for call in world.tms.calls_log if call.status == 200]
    assert len(good) == 40, "no page was read twice"
    row = await progress(world)
    assert (row.last_total, row.missed_targets) == (2000, 0), "a backlog is not a missed target"


async def test_a_new_leader_stops_the_old_reader(
    engine: AsyncEngine, fake_clock: FakeClock
) -> None:
    world, tenant = await start(engine, fake_clock, 120)
    old, new = await world.lead(), await world.lead()
    with pytest.raises(LeaseLost):
        await world.services.scanner.step(tenant, old)
    assert await world.count(Case) == 0
    await world.services.scanner.step(tenant, new)
    assert await world.count(Case) == 50


async def test_sync_now_joins_the_hourly_walk(engine: AsyncEngine, fake_clock: FakeClock) -> None:
    world, tenant = await start(engine, fake_clock, 200)
    scanner, leader = world.services.scanner, await world.lead()
    await scan_until(world, tenant, leader, 1)
    fake_clock.advance(30)
    asked = await asyncio.gather(*(scanner.sync_now(tenant.id) for _ in range(5)))
    assert sorted(answer.state for answer in asked) == ["cooldown"] * 4 + ["queued"]
    before = pages_read(world)
    await scan_until(world, tenant, leader, 2)
    assert pages_read(world) - before <= 6, "one walk of four pages and one tail check"

    fake_clock.advance(3700)  # the hourly walk is due, and somebody asks at the same time
    await scanner.step(tenant, leader)
    await scanner.step(tenant, leader)
    joined = await scanner.sync_now(tenant.id)
    assert (joined.state, joined.pages_read) == ("joined", 1)
    before = pages_read(world)
    await scan_until(world, tenant, leader, 3)
    assert pages_read(world) - before <= 6
    assert await world.count(Case) == 200


async def test_the_walk_revisits_every_page_within_20_minutes_at_low_cost(
    engine: AsyncEngine, fake_clock: FakeClock
) -> None:
    world, tenant = await start(engine, fake_clock, 1000)
    leader = await world.lead()
    await scan_until(world, tenant, leader, 1)
    started, before = fake_clock.now(), len(world.tms.calls_log)
    await scan_until(world, tenant, leader, 3)
    minutes = (fake_clock.now() - started) / timedelta(minutes=1)
    assert minutes <= 40, "two walks"
    assert (len(world.tms.calls_log) - before) / minutes < 3, "calls a minute"


async def test_a_lost_webhook_is_found_by_the_tail_check(
    engine: AsyncEngine, fake_clock: FakeClock
) -> None:
    world, tenant = await start(engine, fake_clock, 500)
    leader = await world.lead()
    await scan_until(world, tenant, leader, 1)
    world.tms.tenants["fake-key"].webhook_url = "https://hook.test/x"
    world.tms.faults.next("webhook", Fault.WEBHOOK_DROP)
    owner = world.tms.tenants["fake-key"]
    ndr = world.tms.add_ndr(owner, "ADDRESS_ISSUE", "en", "Test New", "9000000009")
    await world.tms.announce(owner, ndr)
    assert world.tms.deliveries == []

    created = fake_clock.now()
    while await world.count(Case, Case.ndr_id == ndr["ndr_id"]) == 0:
        await fake_clock.sleep(await world.services.scanner.step(tenant, leader))
        assert fake_clock.now() - created < timedelta(minutes=30)
    assert fake_clock.now() - created <= timedelta(minutes=6)
    async with engine.connect() as connection:
        found = await connection.scalar(
            select(Case.discovered_by).where(Case.ndr_id == ndr["ndr_id"])
        )
    assert found == "tail"
    assert 0 < (await progress(world)).worst_lag_seconds <= 360


async def test_many_new_rows_are_read_back_to_the_known_ones(
    engine: AsyncEngine, fake_clock: FakeClock
) -> None:
    world, tenant = await start(engine, fake_clock, 90)
    leader = await world.lead()
    await scan_until(world, tenant, leader, 1)
    for index in range(130):  # pages 2 to 5 now hold new rows
        world.new_ndr(tenant, phone=f"8{index:09d}")
    fake_clock.advance(301)
    await world.services.scanner.step(tenant, leader)
    assert await world.count(Case, Case.discovered_by == "tail") == 130


async def test_rows_that_move_during_the_walk_are_not_skipped(
    engine: AsyncEngine, fake_clock: FakeClock
) -> None:
    """Bookings close NDRs on pages we already read, so later rows move forward (E12)."""
    world, tenant = await start(engine, fake_clock, 400)
    leader = await world.lead()
    parcels = list(world.tms.tenants["fake-key"].shipments.values())
    for _ in range(3):
        await fake_clock.sleep(await world.services.scanner.step(tenant, leader))
    for parcel in parcels[:70]:
        parcel.ndr_status = "closed"
    await scan_until(world, tenant, leader, 1)
    still_open = {parcel.ndr["ndr_id"] for parcel in parcels[70:]}
    async with engine.connect() as connection:
        stored = set(await connection.scalars(select(Case.ndr_id)))
    assert still_open <= stored


async def test_a_walk_ends_even_when_every_step_loses_a_row(
    engine: AsyncEngine, fake_clock: FakeClock
) -> None:
    world, tenant = await start(engine, fake_clock, 400)
    leader = await world.lead()
    parcels = iter(list(world.tms.tenants["fake-key"].shipments.values()))
    for _ in range(40):
        if (await progress(world)).completed_passes:
            break
        next(parcels).ndr_status = "closed"
        await fake_clock.sleep(await world.services.scanner.step(tenant, leader))
    assert (await progress(world)).completed_passes == 1
    assert pages_read(world) <= 3 * 8


async def test_a_list_that_never_ends_is_cut_short(
    engine: AsyncEngine, fake_clock: FakeClock, monkeypatch: pytest.MonkeyPatch
) -> None:
    world, tenant = await start(engine, fake_clock, 100)
    leader, client = await world.lead(), world.services.client
    real = client.open_ndrs

    async def same_page_again(cred: object, page: int, **options: object) -> object:
        answer = await real(cred, 1, **options)  # type: ignore[arg-type]
        return answer.model_copy(update={"next_page": page})

    monkeypatch.setattr(client, "open_ndrs", same_page_again)
    assert await world.services.scanner.step(tenant, leader) >= 60, "it waits before a new try"
    row = await progress(world)
    assert (row.next_page, row.pages_read, row.completed_passes) == (1, 0, 0)


async def test_a_judge_or_demo_tenant_is_never_read_in_bulk(world: World) -> None:
    for source in (Source.EVAL, Source.DEMO):
        tenant = await world.tenant(source, key=f"fake-{source}")
        with pytest.raises(ScanRefused):
            await world.services.scanner.ensure(tenant)
    assert world.tms.calls_log == []


async def test_one_unreadable_row_does_not_hide_the_others(
    world: World, fake_clock: FakeClock
) -> None:
    tenant, leader = await world.tenant(), await world.lead()
    for index in range(120):
        world.new_ndr(tenant, phone=f"8{index:09d}")
    parcels = list(world.tms.tenants["fake-key"].shipments.values())
    parcels[60].ndr["brand"] = None
    parcels[61].ndr["attempt_no"] = 10**12
    parcels[62].ndr["courier_remark"] = "Postgres cannot store \x00 in text"
    parcels[63].ndr["attempted_at"] = "0001-01-01T00:00:00Z"  # how some systems write "no time"
    parcels[64].ndr["cod_amount"] = 9_999_999_999.996  # rounds up to one digit too many
    await world.services.scanner.ensure(tenant)
    await scan_until(world, tenant, leader, 1)
    assert await world.count(Case) == 116
    async with world.engine.connect() as connection:
        skipped = await connection.scalars(
            select(Event.data).where(Event.type == "ndr_rows_unreadable")
        )
        assert list(skipped) == [{"count": 4}]


async def test_a_tail_that_cannot_be_read_does_not_stop_the_walk(
    engine: AsyncEngine, fake_clock: FakeClock, monkeypatch: pytest.MonkeyPatch
) -> None:
    world, tenant = await start(engine, fake_clock, 120)
    leader, scanner = await world.lead(), world.services.scanner
    await scan_until(world, tenant, leader, 1)

    async def broken(*_args: object) -> None:
        raise RuntimeError("the last page is broken")

    monkeypatch.setattr(scanner, "_import_tail", broken)
    failures = 0
    while (await progress(world)).completed_passes < 3:
        try:
            await fake_clock.sleep(await scanner.step(tenant, leader))
        except RuntimeError:
            failures += 1
            fake_clock.advance(1)
        assert failures < 60
    assert failures > 1, "the tail is still tried"
