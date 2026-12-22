"""POST /hooks/tms/{secret}: only a hint, always coalesced, and never logged."""

import asyncio
import logging
from collections.abc import AsyncIterator, Callable
from pathlib import Path

import httpx
import pytest
from sqlalchemy import select

from app.config import Settings
from app.db.models import Case, Job, TmsScan
from app.ingest.hints import MAX_WAITING_HINTS, REREAD, find_awb
from app.logs import SafeJsonFormatter
from app.main import create_app
from fake_tms.faults import Fault
from tests.conftest import FakeClock
from tests.world import World, secret_settings

SECRET: str = secret_settings()["webhook_secret"]


@pytest.fixture
def pilot(engine: object, fake_clock: FakeClock) -> World:
    world = World.build(engine, fake_clock, tms_api_key="fake-key")  # type: ignore[arg-type]
    world.tms.create_tenant("fake-key")
    return world


@pytest.fixture
async def client(pilot: World, tmp_path: Path) -> AsyncIterator[httpx.AsyncClient]:
    app = create_app(pilot.services.settings, web_dist=tmp_path)
    app.state.services = pilot.services
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app), base_url="http://test"
    ) as running:
        yield running


def body(awb: str) -> dict[str, object]:
    return {"event": "ndr.created", "data": {"awb": awb}}


async def test_t3_the_same_webhook_five_times_plus_polling_is_one_case(
    pilot: World, client: httpx.AsyncClient
) -> None:
    tenant = await pilot.tenant()
    await pilot.services.scanner.ensure(tenant)
    leader = await pilot.lead()
    owner = pilot.tms.tenants["fake-key"]

    async def deliver(url: str, payload: object) -> None:
        assert (await client.post(url, json=payload)).status_code == 202

    pilot.tms._deliver = deliver
    owner.webhook_url = f"/hooks/tms/{SECRET}"
    pilot.tms.faults.next("webhook", Fault.WEBHOOK_DUP)
    ndr = pilot.tms.add_ndr(owner, "ADDRESS_ISSUE", "en", "Test One", "9000000001")
    await pilot.tms.announce(owner, ndr)
    assert len(pilot.tms.deliveries) == 5
    assert await pilot.count(Job, Job.kind == REREAD) == 1

    await asyncio.gather(
        pilot.services.jobs.run_due(leader), pilot.services.scanner.step(tenant, leader)
    )
    late = await asyncio.gather(
        *(client.post(owner.webhook_url, json=body(ndr["awb"])) for _ in range(5))
    )
    assert {reply.status_code for reply in late} == {202}
    await pilot.services.jobs.run_due(leader)
    assert await pilot.count(Case) == 1


async def test_the_stored_record_comes_from_the_tms_and_not_from_the_body(
    pilot: World, client: httpx.AsyncClient
) -> None:
    leader = await pilot.lead()
    invented = body("FAKE-INVENTED") | {"customer": {"phone": "9000000009"}}
    assert (await client.post(f"/hooks/tms/{SECRET}", json=invented)).status_code == 202
    await pilot.services.jobs.run_due(leader)
    assert await pilot.count(Case) == 0


async def test_an_unclear_body_asks_for_an_early_tail_check(
    pilot: World, client: httpx.AsyncClient, fake_clock: FakeClock
) -> None:
    tenant = await pilot.tenant()
    await pilot.services.scanner.ensure(tenant)
    async with pilot.engine.begin() as connection:
        await connection.execute(
            TmsScan.__table__.update().values(  # type: ignore[attr-defined]
                tail_due_at=fake_clock.now().replace(year=2027)
            )
        )
    for content in (b"", b"not json", b"[1]", b'{"awb": 5}', b"[" * 5000):
        reply = await client.post(f"/hooks/tms/{SECRET}", content=content)
        assert reply.status_code == 202
    assert await pilot.count(Job) == 0
    async with pilot.engine.connect() as connection:
        assert await connection.scalar(select(TmsScan.tail_due_at)) == fake_clock.now()


async def test_a_flood_of_hints_is_bounded(pilot: World) -> None:
    tenant = await pilot.tenant()
    accept = pilot.services.hints.accept
    for start in range(0, MAX_WAITING_HINTS, 20):
        batch = [accept(tenant.id, f"AWB-{start + index}") for index in range(20)]
        assert all(await asyncio.gather(*batch))
    assert not await accept(tenant.id, "AWB-ONE-MORE")


async def test_wrong_secret_large_body_and_missing_parts(
    pilot: World, client: httpx.AsyncClient, tmp_path: Path, make_settings: Callable[..., Settings]
) -> None:
    for guess in ("wrong", f"{SECRET}x", SECRET[:-1], "%C3%A9"):
        wrong = await client.post(f"/hooks/tms/{guess}", json=body("A"))
        assert (wrong.status_code, wrong.json()["error"]["code"]) == (404, "not_found")
    assert await pilot.count(Job) == 0
    big = await client.post(f"/hooks/tms/{SECRET}", content=b"x" * 70_000)
    assert big.status_code == 413
    app = create_app(make_settings(webhook_secret=SECRET), web_dist=tmp_path)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app), base_url="http://test"
    ) as bare:
        reply = await bare.post(f"/hooks/tms/{SECRET}", json=body("A"))
    assert reply.status_code == 503
    assert reply.json()["error"]["code"] == "unavailable"


async def test_logs_hold_neither_the_secret_nor_the_parcel(
    pilot: World, client: httpx.AsyncClient, caplog: pytest.LogCaptureFixture
) -> None:
    tenant, leader = await pilot.tenant(), await pilot.lead()
    awb = pilot.new_ndr(tenant, phone="9000000001", name="Asha Example")
    pilot.tms.faults.next("read", Fault.ERROR_BEFORE, Fault.DROP_AFTER, Fault.RATE_LIMIT)
    with caplog.at_level(logging.DEBUG):
        await client.post(f"/hooks/tms/{SECRET}", json=body(awb))
        await client.post("/hooks/tms/wrong-secret-value", json=body(awb))
        for _ in range(3):
            await pilot.services.jobs.run_due(leader)
            await pilot.clock.sleep(120)
        chat = await pilot.open_chat(tenant, awb)
        pilot.tms.faults.next("write", Fault.DROP_AFTER)
        await pilot.dispatch(await pilot.enqueue(chat, pilot.slot()))
    assert await pilot.count(Case) == 1
    # What production prints. The raw httpx records hold URLs, so this checks they are cut.
    assert any(SECRET in record.getMessage() for record in caplog.records)
    text = "\n".join(map(SafeJsonFormatter().format, caplog.records))
    assert "tms_call_failed" in text
    assert "/hooks/tms/{secret}" in text
    for private in (SECRET, "wrong-secret-value", awb, "9000000001", "Asha", "fake-key"):
        assert private not in text


def test_the_awb_is_found_at_any_near_level() -> None:
    assert find_awb({"awb": "A1"}) == "A1"
    assert find_awb({"data": {"ndr": {"awb": "A1"}}}) == "A1"
    assert find_awb({"a": {"b": {"c": {"awb": "A1"}}}}) is None
    assert find_awb({"awb": "../../x"}) is None
    assert find_awb({"awb": "A" * 65}) is None
    assert find_awb(["awb"]) is None
