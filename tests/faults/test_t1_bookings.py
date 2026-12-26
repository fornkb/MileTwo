"""T1: 1,000 confirmed bookings, a TMS that fails at random, and simulated time.

The background worker runs beside the customers, once per simulated minute. The app runs it
at least that often.

Four parts of 250 bookings, so that they can run side by side. Each part has its own
database, fake TMS and random seed. The real call limiter is on, and the fake refuses a
31st call per minute like the sandbox. One line of customers keeps one key busy for about
an hour of simulated time. Shorter parts missed a real defect: older bookings got no calls.
FAULT_KEYS=4 makes one part do all 1,000 in one database, with four keys. That takes minutes.
"""

import asyncio
import os
from collections import Counter
from collections.abc import Callable
from uuid import uuid4

import pytest
from sqlalchemy import func, insert, select
from sqlalchemy.ext.asyncio import AsyncEngine

from app.db.models import UNSETTLED_STATES, Conversation, Message, Outbox, Shipment
from app.outbox.enqueue import Enqueued
from fake_tms.faults import Fault
from tests.conftest import FakeClock
from tests.faults.report import save
from tests.world import Chat, World

PARTS = 4
KEYS, PARCELS_PER_KEY = int(os.environ.get("FAULT_KEYS", "1")), 250
BOOKINGS = KEYS * PARCELS_PER_KEY
SEED = int(os.environ.get("FAULT_SEED", "20261223"))


@pytest.mark.parametrize("part", range(1, PARTS + 1), ids=lambda part: f"part{part}")
async def test_t1_bookings_with_random_faults(
    engine: AsyncEngine,
    fake_clock: FakeClock,
    part: int,
    record_property: Callable[[str, object], None],
) -> None:
    seed = SEED + part
    world = World.build(engine, fake_clock, seeded=PARCELS_PER_KEY)
    chats = await open_chats(world)
    world.tms.calls_log.clear()
    world.tms.faults.randomize(seed, 0.35, per_shipment=4)
    first_answers: Counter[str] = Counter()

    async def customers(own: list[Chat]) -> None:
        for index, chat in enumerate(own):
            yes = await world.propose(chat, world.slot(1 + index % 3))
            # Every third customer presses the button twice.
            answers = await asyncio.gather(*(world.confirm(yes) for _ in range(1 + index % 3 // 2)))
            ids = {answer.outbox_id for answer in answers if isinstance(answer, Enqueued)}
            assert len(ids) == 1
            (write,) = ids
            done = await world.dispatch(write)
            first_answers["in time" if done.resolved else "later"] += 1
            if done.resolved:
                await asyncio.gather(world.outcome(write), world.outcome(write))

    leader, passes, customers_left = await world.lead(), 0, True

    async def worker() -> None:
        nonlocal passes
        while customers_left or await world.count(Outbox, Outbox.state.in_(UNSETTLED_STATES)):
            passes += 1
            due = fake_clock.monotonic() + 60
            while await world.services.reconciler.run_due(leader):
                pass
            while customers_left and fake_clock.monotonic() < due:
                await asyncio.sleep(0.005)
            # Alone now, so nobody else moves the clock. It must never run while the database
            # works, or a pass is over before its first call.
            fake_clock.advance(max(0.0, due - fake_clock.monotonic()))

    working = asyncio.create_task(worker())
    # The chats alternate between keys, so this is one line of customers for each key.
    await asyncio.gather(*(customers(chats[line::KEYS]) for line in range(KEYS)))
    customers_left = False
    await working  # ends by itself: after 30 minutes every write is settled or with a person

    # On the TMS side, which is what matters: one booking each.
    bookings = Counter(world.tms.bookings(chat.awb) for chat in chats)
    record_property("bookings", sum(count * parcels for count, parcels in bookings.items()))
    record_property("duplicate_bookings", sum((c - 1) * n for c, n in bookings.items() if c))
    record_property("faults", sum(call.fault is not None for call in world.tms.calls_log))
    assert bookings == {1: BOOKINGS}
    keys: dict[str | None, set[str | None]] = {}
    for call in world.tms.calls_log:
        if call.path.endswith("/reattempt"):
            keys.setdefault(call.awb, set()).add(call.key)
    assert all(len(used) == 1 for used in keys.values()), "one key for each booking"

    # On our side: one successful write and at most one message about it.
    async with engine.connect() as connection:
        states = Counter(await connection.scalars(select(Outbox.state)))
        uncertain = await connection.scalar(
            select(func.count()).where(Outbox.ever_uncertain.is_(True))
        )
        told = Counter(
            await connection.scalars(
                select(func.count())
                .where(Message.kind == "outcome")
                .group_by(Message.conversation_id)
            )
        )
    assert states == {"SUCCEEDED": BOOKINGS}
    assert told == {1: BOOKINGS}

    faults = Counter(call.fault.value for call in world.tms.calls_log if call.fault is not None)
    assert set(faults) == {
        Fault.ERROR_BEFORE,
        Fault.ERROR_AFTER,
        Fault.DROP_AFTER,
        Fault.SLOW,
        Fault.RATE_LIMIT,
    }
    save(
        f"t1_part{part}" if KEYS == 1 else "t1_one_database",
        seed=seed,
        bookings=sum(count * parcels for count, parcels in bookings.items()),
        parcels=len(chats),
        duplicates=sum((count - 1) * parcels for count, parcels in bookings.items()),
        messages=sum(told.values()),
        faults=dict(faults),
        tms_calls=len(world.tms.calls_log),
        booking_requests=sum(c.path.endswith("/reattempt") for c in world.tms.calls_log),
        ever_uncertain=uncertain,
        first_answer=dict(first_answers),
        reconciler_passes=passes,
        simulated_minutes=round((fake_clock.seconds - 1000) / 60),
    )


async def open_chats(world: World) -> list[Chat]:
    """All parcels come in through the normal scan. The chats are stored in bulk."""
    leader = await world.lead()
    tenants = [await world.tenant(key=f"fake-{index}") for index in range(KEYS)]
    for tenant in tenants:
        await world.services.scanner.ensure(tenant)
        while (await world.services.scanner.step(tenant, leader)) == 0:
            pass
    now = world.clock.now()
    async with world.engine.begin() as connection:
        number = func.row_number().over(partition_by=Shipment.tenant_id, order_by=Shipment.awb)
        parcels = (await connection.execute(select(Shipment).order_by(number, Shipment.awb))).all()
        assert len(parcels) == BOOKINGS
        rows = [
            {
                "id": uuid4(),
                "tenant_id": parcel.tenant_id,
                "shipment_id": parcel.id,
                "case_id": parcel.active_case_id,
                "source": "pilot",
                "state": "OPENED",
                "owner": "AI",
                "version": 1,
                "turns": 1,
                "unclear_turns": 0,
                "redirects": 0,
                "created_at": now,
                "updated_at": now,
                "opened_at": now,
            }
            for parcel in parcels
        ]
        await connection.execute(insert(Conversation), rows)
    known = {tenant.id: tenant for tenant in tenants}
    return [
        Chat(known[parcel.tenant_id], parcel.id, row["id"], parcel.awb)
        for parcel, row in zip(parcels, rows, strict=True)
    ]
