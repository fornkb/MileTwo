"""T4 from the TMS side: 100 requests at once through the real client and the real limiter.

tests/test_tms_limiter.py checks the limiter by itself. Here the fake TMS counts.
"""

import asyncio
from collections import Counter
from collections.abc import Callable

from sqlalchemy.ext.asyncio import AsyncEngine

from app.tms.types import Lane, TmsReadFailed
from tests.conftest import FakeClock
from tests.faults.report import save
from tests.world import World


async def test_t4_100_requests_at_once_for_each_of_two_keys(
    engine: AsyncEngine,
    fake_clock: FakeClock,
    record_property: Callable[[str, object], None],
) -> None:
    world = World.build(engine, fake_clock)
    other_process = world.restarted()
    failed: Counter[str] = Counter()
    keys = ("fake-a", "fake-b")

    async def ask(process: World, key: str, index: int) -> None:
        tenant = await process.tenant(key=key)
        awb = next(iter(world.tms.tenants[key].shipments))
        lane = (Lane.INTERACTIVE, Lane.START, Lane.RECONCILE, Lane.POLL)[index % 4]
        try:
            await process.services.client.shipment(tenant.credential, awb, lane=lane)
        except TmsReadFailed as error:
            failed[error.failure] += 1

    for key in keys:
        world.new_ndr(await world.tenant(key=key))
    await asyncio.gather(
        *(ask((world, other_process)[i % 2], key, i // 2) for key in keys for i in range(100))
    )

    assert not failed
    worst = {}
    for key in keys:
        awb = next(iter(world.tms.tenants[key].shipments))
        at = sorted(call.at for call in world.tms.calls_log if call.awb == awb)
        assert len(at) == 100
        worst[key] = max(sum(start <= t < start + 60 for t in at) for start in at)
        record_property("most_calls_in_60_seconds", worst[key])
        assert worst[key] <= 30
    refused = sum(call.status == 429 for call in world.tms.calls_log)
    assert refused == 0
    save(
        "t4",
        requests_per_key=100,
        keys=len(keys),
        processes=2,
        most_calls_in_60_seconds=max(worst.values()),
        refused_by_tms=refused,
    )
