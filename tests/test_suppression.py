"""STOP: who becomes silent, who does not, and that it is acknowledged once."""

import asyncio

import pytest
from sqlalchemy import select

from app.core.locks import lock_shipment
from app.core.tenants import Source
from app.crypto import normalize_phone
from app.db.engine import short_transaction
from app.db.models import OptOut, Outbox, Shipment
from app.outbox.enqueue import Refused
from app.safety.masking import mask_remark
from app.safety.suppression import is_suppressed
from fake_tms.app import PLACEHOLDER_PHONE
from tests.world import Chat, World


async def silent(world: World, chat: Chat) -> bool:
    async with short_transaction(world.engine) as connection:
        shipment = await lock_shipment(connection, chat.tenant.id, chat.shipment_id)
        return await is_suppressed(connection, shipment)


async def two_parcels(world: World, source: Source, first: str, second: str) -> tuple[Chat, Chat]:
    tenant = await world.tenant(source)
    one = await world.open_chat(tenant, world.new_ndr(tenant, phone=first, name="Test One"))
    two = await world.open_chat(tenant, world.new_ndr(tenant, phone=second, name="Test Two"))
    return one, two


async def test_real_traffic_stops_the_customer_on_every_parcel(world: World) -> None:
    one, two = await two_parcels(world, Source.PILOT, "9000000001", "+91 90000-00001")
    waiting = await world.enqueue(two, world.slot())

    assert (await world.stop(one)).acknowledge

    assert await silent(world, one)
    assert await silent(world, two), "the same phone in another spelling"
    done = await world.dispatch(waiting)
    assert (done.state, done.reason) == ("CANCELLED", "suppressed")
    assert world.traffic(two.awb) == []
    again = await world.stop(two)
    assert not again.acknowledge, "one acknowledgement per person, then silence"
    assert again.opt_out_id is not None, "but the TMS learns about this parcel too"


async def test_e16_a_shared_placeholder_phone_stops_only_its_own_parcel(world: World) -> None:
    for source in (Source.DEMO, Source.EVAL):
        world.tms.tenants.pop("fake-key", None)
        tenant = await world.tenant(source, key=f"fake-{source}")
        one = await world.open_chat(tenant, world.new_ndr(tenant, phone=PLACEHOLDER_PHONE))
        two = await world.open_chat(tenant, world.new_ndr(tenant, phone=PLACEHOLDER_PHONE))
        await world.stop(one)
        assert await silent(world, one)
        assert not await silent(world, two)
        write = await world.dispatch(await world.enqueue(two, world.slot()))
        assert write.state == "SUCCEEDED"


async def test_real_traffic_is_never_weakened_by_a_collision(world: World) -> None:
    one, two = await two_parcels(world, Source.PILOT, PLACEHOLDER_PHONE, PLACEHOLDER_PHONE)
    await world.stop(one)
    assert await silent(world, two), "two names on one phone are still one phone"


async def test_a_customer_id_counts_even_in_the_sandbox(world: World) -> None:
    tenant = await world.tenant(Source.EVAL)
    awbs = [world.new_ndr(tenant, phone=PLACEHOLDER_PHONE) for _ in range(3)]
    for awb, customer in zip(awbs, ("c-1", "c-1", "c-2"), strict=True):
        world.tms.tenants["fake-key"].shipments[awb].ndr["customer"]["customer_id"] = customer
    one, same, other = [await world.open_chat(tenant, awb) for awb in awbs]
    await world.stop(one)
    assert await silent(world, same)
    assert not await silent(world, other)


async def test_people_are_not_linked_across_tenants(world: World) -> None:
    pilot = await world.tenant(Source.PILOT, key="fake-a")
    other = await world.tenant(Source.PILOT, key="fake-b")
    one = await world.open_chat(pilot, world.new_ndr(pilot, phone="9000000001"))
    two = await world.open_chat(other, world.new_ndr(other, phone="9000000001"))
    await world.stop(one)
    assert not await silent(world, two)
    async with world.engine.connect() as connection:
        subjects = list(await connection.scalars(select(Shipment.phone_subject)))
    assert len(set(subjects)) == 2
    assert not any("9000000001" in str(subject) for subject in subjects)


async def test_simultaneous_stops_reserve_one_acknowledgement(world: World) -> None:
    one, two = await two_parcels(world, Source.PILOT, "9000000001", "9000000001")
    results = await asyncio.gather(*(world.stop(chat) for chat in (one, two) * 5))
    assert sum(result.acknowledge for result in results) == 1
    assert await world.count(OptOut, OptOut.ack_reserved_at.is_not(None)) == 1
    assert await world.count(Outbox, Outbox.action == "opt_out") == 2


async def test_stop_survives_a_new_failed_delivery_and_a_restart(world: World) -> None:
    tenant = await world.tenant(Source.EVAL)
    chat = await world.open_chat(tenant)
    await world.stop(chat)
    await world.tms.fail_again(chat.awb, at=world.clock.now())
    later = world.restarted()
    assert await later.read(tenant, chat.awb) == chat.shipment_id
    assert await silent(later, chat)


async def test_stop_in_a_finished_chat_keeps_the_booking_on_record(world: World) -> None:
    chat = await world.open_chat(await world.tenant())
    assert (await world.dispatch(await world.enqueue(chat, world.slot()))).state == "SUCCEEDED"
    assert (await world.stop(chat)).acknowledge
    row = await world.chat_row(chat)
    assert (row.state, row.outcome) == ("OPTED_OUT", "reattempt")
    answer = await world.confirm(await world.propose(chat, world.slot(2)))
    assert answer == Refused("suppressed")


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("9000000001", "9000000001"),
        ("+91 90000 00001", "9000000001"),
        ("0091-9000000001", "9000000001"),
        ("09000000001", "9000000001"),
        ("९०००००००० १", "9000000001"),
        ("12345", "12345"),
        ("", None),
        (None, None),
    ],
)
def test_phone_spellings(raw: str | None, expected: str | None) -> None:
    assert normalize_phone(raw) == expected


def test_remarks_lose_names_numbers_and_links() -> None:
    masked = mask_remark(
        "Asha Example at 12 Lake Road said call 90000 00001 or see https://x.test/a",
        known=["Asha Example", "12 Lake Road"],
    )
    assert masked == "[hidden] [hidden] at 12 [hidden] [hidden] said call [hidden] or see [hidden]"
    assert mask_remark(None, known=[]) is None
