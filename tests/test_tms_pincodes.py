"""A pincode answer is reused, and trouble is never mistaken for a refusal."""

import pytest

from app.core.tenants import Source
from app.db.models import PincodeCheck
from app.tms.types import TmsReadFailed
from fake_tms.faults import Fault
from tests.conftest import FakeClock
from tests.world import World


async def test_answers_last_a_day_and_belong_to_one_tenant(
    world: World, fake_clock: FakeClock
) -> None:
    ours, judge = await world.tenant(), await world.tenant(Source.EVAL, key="fake-judge")
    check = world.services.pincodes.serviceable
    assert [await check(ours, "999001") for _ in range(3)] == [True] * 3
    assert [await check(ours, "111111") for _ in range(3)] == [False] * 3
    assert len(world.tms.calls_log) == 2
    assert await check(judge, "999001")
    assert len(world.tms.calls_log) == 3
    fake_clock.advance(86401)
    assert await check(ours, "999001")
    assert len(world.tms.calls_log) == 4


async def test_an_error_is_raised_and_not_stored(world: World) -> None:
    tenant = await world.tenant()
    world.tms.faults.outage = Fault.ERROR_BEFORE
    with pytest.raises(TmsReadFailed):
        await world.services.pincodes.serviceable(tenant, "999001")
    assert await world.count(PincodeCheck) == 0
    world.tms.faults.outage = None
    assert await world.services.pincodes.serviceable(tenant, "999001")


@pytest.mark.parametrize("wrong", ["", "12345", "012345", "99900१", "999001 ", "../ndr"])
async def test_a_malformed_pincode_never_leaves_the_app(world: World, wrong: str) -> None:
    assert not await world.services.pincodes.serviceable(await world.tenant(), wrong)
    assert world.tms.calls_log == []
