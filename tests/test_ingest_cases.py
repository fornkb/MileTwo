"""NDR rows become cases exactly once, and a handled parcel reopens only with proof."""

import asyncio
from datetime import timedelta
from uuid import UUID

from sqlalchemy import select

from app.core.tenants import TenantContext
from app.db.models import Case, Event, Shipment
from app.ingest.cases import Imported, import_rows
from app.tms.types import NdrRow
from tests.conftest import FakeClock
from tests.world import World


def rows_of(world: World, key: str = "fake-key") -> list[NdrRow]:
    parcels = world.tms.tenants[key].shipments.values()
    return [NdrRow.model_validate({**parcel.ndr, "status": "open"}) for parcel in parcels]


async def store(world: World, tenant: TenantContext, rows: list[NdrRow], by: str) -> Imported:
    async with world.engine.begin() as connection:
        return await import_rows(
            connection, world.keyring, tenant, rows, now=world.clock.now(), discovered_by=by
        )


async def test_overlapping_readers_store_each_ndr_once(world: World) -> None:
    tenant = await world.tenant()
    for index in range(90):
        world.new_ndr(tenant, phone=f"8{index:09d}")
    rows = rows_of(world)
    done = await asyncio.gather(
        store(world, tenant, rows[:60], "scan"),
        store(world, tenant, rows[30:][::-1], "tail"),
        store(world, tenant, rows[20:70], "webhook"),
        store(world, tenant, rows, "scan"),
    )
    assert sum(result.new for result in done) == 90
    assert await world.count(Case) == 90
    assert await world.count(Event, Event.type.in_(("case_opened", "case_added"))) == 90
    again = await store(world, tenant, rows, "scan")
    assert (again.new, again.known) == (0, 90)
    assert await world.count(Event, Event.type == "case_updated") == 0


async def test_changed_details_replace_the_old_ones(world: World) -> None:
    tenant = await world.tenant()
    awb = world.new_ndr(tenant, phone="9000000001")
    await world.read(tenant, awb)
    world.tms.tenants["fake-key"].shipments[awb].ndr["customer"]["phone"] = "9000000002"
    await world.read(tenant, awb)
    async with world.engine.connect() as connection:
        case = (await connection.execute(select(Case))).one()
    stored = world.keyring.open_json(case.pii, f"cases.pii:{case.id}")
    assert stored["phone"] == "9000000002"
    assert case.phone_subject == world.keyring.contact_subject(tenant.id, "phone", "9000000002")


async def test_no_readable_customer_data_is_stored(world: World) -> None:
    """Search every column of every table, as somebody with a database dump could."""
    tenant = await world.tenant()
    awb = world.new_ndr(tenant, phone="9000000001", name="Asha Example")
    chat = await world.open_chat(tenant, awb)
    await world.dispatch(await world.enqueue(chat, world.slot()))
    await world.stop(chat)
    secrets = ("9000000001", "Asha Example", "Synthetic Road", "fake-key", "999001")
    tables = await _tables(world)
    assert len(tables) >= 20
    async with world.engine.connect() as connection:
        for table in tables:
            dump = await connection.exec_driver_sql(
                f"SELECT coalesce(string_agg(t::text, ' '), '') FROM recovery.{table} t"  # noqa: S608
            )
            content = str(dump.scalar_one())
            for secret in secrets:
                assert secret not in content, table
                assert secret.encode().hex() not in content, table


async def _tables(world: World) -> list[str]:
    async with world.engine.connect() as connection:
        rows = await connection.exec_driver_sql(
            "SELECT tablename FROM pg_tables WHERE schemaname = 'recovery'"
        )
        return [row[0] for row in rows]


# --- A second failed delivery


async def active_case(world: World, shipment_id: UUID) -> tuple[str, int]:
    async with world.engine.connect() as connection:
        row = (
            await connection.execute(
                select(Case.status, Case.attempt_no)
                .join(Shipment, Shipment.active_case_id == Case.id)
                .where(Shipment.id == shipment_id)
            )
        ).one()
    return row.status, row.attempt_no


async def test_an_untouched_parcel_moves_to_its_newest_ndr(
    world: World, fake_clock: FakeClock
) -> None:
    tenant = await world.tenant()
    awb = world.new_ndr(tenant)
    shipment = await world.read(tenant, awb)
    fake_clock.advance(3600)
    await world.tms.fail_again(awb, at=fake_clock.now())
    assert await world.read(tenant, awb) == shipment
    assert await active_case(world, shipment) == ("open", 2)
    assert await world.count(Case, Case.status == "superseded") == 1


async def test_a_booked_parcel_reopens_only_with_evidence(
    world: World, fake_clock: FakeClock
) -> None:
    tenant, leader = await world.tenant(), await world.lead()
    chat = await world.open_chat(tenant)
    first = await world.enqueue(chat, world.slot())
    assert (await world.dispatch(first)).state == "SUCCEEDED"

    fake_clock.advance(86400)
    await world.tms.fail_again(chat.awb, at=fake_clock.now())
    timeline = world.tms.tenants["fake-key"].shipments[chat.awb].timeline
    failure = timeline.pop()  # the list already shows a new NDR, the parcel itself does not
    await world.read(tenant, chat.awb)
    assert (await active_case(world, chat.shipment_id))[1] == 1
    await world.services.jobs.run_due(leader)
    assert (await active_case(world, chat.shipment_id))[1] == 1, "not proven yet"
    assert (await world.write_row(first)).guard_released_at is None

    timeline.append(failure)
    fake_clock.advance(601)
    await world.services.jobs.run_due(leader)
    assert await active_case(world, chat.shipment_id) == ("open", 2)
    assert (await world.write_row(first)).guard_released_at is not None

    again = await world.open_chat(tenant, chat.awb)
    second = await world.enqueue(again, world.slot())
    assert (await world.dispatch(second)).state == "SUCCEEDED"
    assert world.tms.bookings(chat.awb) == 2, "one for each failed delivery"
    assert (await world.write_row(first)).idempotency_key != (
        await world.write_row(second)
    ).idempotency_key


async def test_an_old_ndr_that_arrives_late_changes_nothing(
    world: World, fake_clock: FakeClock
) -> None:
    tenant = await world.tenant()
    chat = await world.open_chat(tenant)
    fake_clock.advance(3600)
    late = await world.tms.fail_again(chat.awb, at=fake_clock.now() - timedelta(days=2))
    await world.read(tenant, chat.awb)
    assert await active_case(world, chat.shipment_id) == ("open", 1)
    async with world.engine.connect() as connection:
        status = await connection.scalar(select(Case.status).where(Case.ndr_id == late["ndr_id"]))
    assert status == "superseded"
    assert (await world.chat_row(chat)).state == "OPENED"
