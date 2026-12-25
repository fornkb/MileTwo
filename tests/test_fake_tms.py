"""The fake must behave like docs/tms-findings.md, and its faults must do what they say."""

import asyncio
from collections.abc import AsyncIterator, Callable
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from datetime import timedelta
from typing import Any

import httpx
import pytest
from fastapi import FastAPI

from app.clock import ist_date
from app.tms.types import NdrPage, PincodeView, ShipmentState, ShipmentView
from fake_tms.app import FakeTms, create_fake_tms
from fake_tms.faults import Fault, FaultPlan
from fake_tms.transport import FakeTransport, serve
from tests.conftest import FakeClock

KEY = "fake-test-key"
AWBS = 40
Connect = Callable[..., AbstractAsyncContextManager[httpx.AsyncClient]]


@pytest.fixture
def app(fake_clock: FakeClock) -> FastAPI:
    app = create_fake_tms(fake_clock, calls_per_minute=None)
    app.state.tms.create_tenant(KEY, seeded=AWBS)
    return app


@pytest.fixture
def tms(app: FastAPI) -> FakeTms:
    tms: FakeTms = app.state.tms
    return tms


@asynccontextmanager
async def in_process(
    app: FastAPI, read_timeout: float | None = 5
) -> AsyncIterator[httpx.AsyncClient]:
    async with httpx.AsyncClient(
        transport=FakeTransport(app),
        base_url="http://fake.test",
        headers={"Authorization": f"Bearer {KEY}"},
        timeout=read_timeout,
    ) as client:
        yield client


@asynccontextmanager
async def over_socket(
    app: FastAPI, read_timeout: float | None = 5
) -> AsyncIterator[httpx.AsyncClient]:
    async with (
        serve(app) as base_url,
        httpx.AsyncClient(
            base_url=base_url,
            headers={"Authorization": f"Bearer {KEY}"},
            timeout=read_timeout,
            trust_env=False,
            verify=False,  # noqa: S501 - plain local HTTP, and loading CAs takes a second
        ) as client,
    ):
        yield client


@pytest.fixture(params=[in_process, over_socket])
def connect(request: pytest.FixtureRequest) -> Connect:
    chosen: Connect = request.param
    return chosen


@pytest.fixture
async def client(app: FastAPI) -> AsyncIterator[httpx.AsyncClient]:
    async with in_process(app) as client:
        yield client


def awb_of(tms: FakeTms, index: int = 0) -> str:
    return list(tms.tenants[KEY].shipments)[index]


async def book(
    client: httpx.AsyncClient, clock: FakeClock, awb: str, key: str = "k1", *, days: int = 1
) -> httpx.Response:
    day = ist_date(clock.now()) + timedelta(days=days)
    return await client.post(
        f"/v1/shipments/{awb}/reattempt",
        json={"date": day.isoformat(), "slot": "morning", "note": "Synthetic"},
        headers={"Idempotency-Key": key},
    )


async def page(client: httpx.AsyncClient, number: int, **params: Any) -> NdrPage:
    reply = await client.get("/v1/ndr", params={"status": "open", "page": number, **params})
    return NdrPage.model_validate(reply.raise_for_status().json())


async def view(client: httpx.AsyncClient, awb: str) -> ShipmentView:
    reply = await client.get(f"/v1/shipments/{awb}")
    return ShipmentView.model_validate(reply.raise_for_status().json())


# --- Data and pages


async def test_two_thousand_distinct_events_over_forty_pages(fake_clock: FakeClock) -> None:
    app = create_fake_tms(fake_clock, calls_per_minute=None)
    app.state.tms.create_tenant(KEY, seeded=2000)
    async with in_process(app) as client:
        pages = [await page(client, number, per_page=500) for number in range(1, 41)]
        past_the_end = await page(client, 41)
    rows = [row for one in pages for row in one.data]
    assert {(one.total, one.per_page) for one in pages} == {(2000, 50)}
    assert [one.next_page for one in pages] == [*range(2, 41), None]
    assert len({row.ndr_id for row in rows}) == 2000
    assert len({row.awb for row in rows}) == 2000
    assert len({row.customer.phone for row in rows}) == 2000
    assert len({row.brand for row in rows}) == 11
    assert len({row.reason_code for row in rows}) == 5
    assert len({row.address.city for row in rows}) == 7
    assert {row.customer.preferred_language for row in rows} == {None, "hi", "en", "ta"}
    assert {row.attempt_no for row in rows} == {1, 2}
    ages = [fake_clock.now() - row.attempted_at for row in rows]
    assert min(ages) >= timedelta(0)
    assert max(ages) < timedelta(minutes=30)
    assert (past_the_end.data, past_the_end.next_page, past_the_end.total) == ([], None, 2000)


def test_seed_data_repeats_and_differs_only_by_prefix(fake_clock: FakeClock) -> None:
    def rows(key: str) -> tuple[str, str]:
        tms: FakeTms = create_fake_tms(fake_clock).state.tms
        tms.create_tenant(key, seeded=60)
        tenant = tms.tenants[key]
        return tenant.prefix, repr([item.ndr for item in tenant.shipments.values()])

    first_prefix, first = rows("one")
    other_prefix, other = rows("two")
    assert rows("one") == (first_prefix, first)
    assert first_prefix != other_prefix
    assert first.replace(first_prefix, other_prefix) == other


async def test_new_ndr_goes_last_and_a_booking_leaves_the_open_list(
    client: httpx.AsyncClient, tms: FakeTms, fake_clock: FakeClock
) -> None:
    created = await client.post("/v1/sandbox/ndr", json={"reason_code": "COD_NOT_READY"})
    assert created.status_code == 201
    before = await page(client, 1)
    assert before.data[-1].awb == created.json()["awb"]
    await book(client, fake_clock, awb_of(tms))
    after = await page(client, 1)
    assert after.total == before.total - 1
    assert awb_of(tms) not in {row.awb for row in after.data}


async def test_a_later_failed_attempt_reopens_the_same_shipment(
    client: httpx.AsyncClient, tms: FakeTms, fake_clock: FakeClock
) -> None:
    awb = awb_of(tms)
    old = (await page(client, 1)).data[0]
    await book(client, fake_clock, awb)
    fake_clock.advance(86_400)
    await tms.fail_again(awb, at=fake_clock.now())
    new = (await page(client, 1)).data[-1]
    assert (new.awb, new.attempt_no) == (awb, old.attempt_no + 1)
    assert new.ndr_id != old.ndr_id
    shipment = await view(client, awb)
    assert (shipment.status, shipment.next_attempt) == ("NDR", None)
    assert [entry.event for entry in shipment.timeline] == [
        "DELIVERY_FAILED",
        "REATTEMPT_SCHEDULED",
        "DELIVERY_FAILED",
    ]
    assert shipment.timeline[-1].at == fake_clock.now()


async def test_pincodes(client: httpx.AsyncClient) -> None:
    async def check(pincode: str) -> tuple[bool, bool]:
        reply = await client.get(f"/v1/pincodes/{pincode}")
        found = PincodeView.model_validate(reply.json())
        return found.valid, found.serviceable

    assert await check("999001") == (True, True)
    assert await check("560001") == (True, False)
    assert await check("12345") == (False, False)


# --- Idempotency


async def test_a_used_key_replays_the_first_answer_even_for_a_changed_body(
    client: httpx.AsyncClient, tms: FakeTms, fake_clock: FakeClock
) -> None:
    awb = awb_of(tms)
    first = await book(client, fake_clock, awb)
    same = await book(client, fake_clock, awb)
    changed = await book(client, fake_clock, awb, days=2)
    assert [reply.status_code for reply in (first, same, changed)] == [200] * 3
    assert first.json() == same.json() == changed.json()
    assert tms.bookings(awb) == 1
    assert len(tms.calls_log) == 3


async def test_a_new_key_books_a_second_time(
    client: httpx.AsyncClient, tms: FakeTms, fake_clock: FakeClock
) -> None:
    awb = awb_of(tms)
    await book(client, fake_clock, awb, "k1")
    second = await book(client, fake_clock, awb, "k2", days=2)
    booked = ShipmentState.model_validate(second.json()).next_attempt
    assert booked is not None
    assert booked.date == ist_date(fake_clock.now()) + timedelta(days=2)
    assert tms.bookings(awb) == 2


async def test_a_rejected_call_does_not_use_up_the_key(
    client: httpx.AsyncClient, tms: FakeTms, fake_clock: FakeClock
) -> None:
    awb = awb_of(tms)
    assert (await book(client, fake_clock, awb, days=9)).status_code == 422
    assert (await book(client, fake_clock, awb)).status_code == 200
    assert tms.bookings(awb) == 1


# --- Faults, in process and over a real socket


@pytest.mark.parametrize(
    ("fault", "status", "saved"),
    [
        (Fault.ERROR_BEFORE, 500, 0),
        (Fault.ERROR_AFTER, 500, 1),
        (Fault.RATE_LIMIT, 429, 0),
    ],
)
async def test_faults_that_answer(
    connect: Connect,
    app: FastAPI,
    tms: FakeTms,
    fake_clock: FakeClock,
    fault: Fault,
    status: int,
    saved: int,
) -> None:
    awb = awb_of(tms)
    tms.faults.next("write", fault)
    async with connect(app) as client:
        assert (await book(client, fake_clock, awb)).status_code == status
        assert tms.bookings(awb) == saved
        assert (await book(client, fake_clock, awb)).status_code == 200
    assert tms.bookings(awb) == 1
    assert [(call.fault, call.status) for call in tms.calls_log] == [(fault, status), (None, 200)]


async def test_drop_after_saves_and_then_breaks_the_connection(
    connect: Connect, app: FastAPI, tms: FakeTms, fake_clock: FakeClock
) -> None:
    awb = awb_of(tms)
    tms.faults.next("write", Fault.DROP_AFTER)
    async with connect(app) as client:
        with pytest.raises((httpx.RemoteProtocolError, httpx.ReadError)):
            await book(client, fake_clock, awb)
        assert tms.bookings(awb) == 1
        assert (await view(client, awb)).status == "REATTEMPT_SCHEDULED"
    assert [(call.path, call.status) for call in tms.calls_log] == [
        ("/v1/shipments/{awb}/reattempt", None),
        ("/v1/shipments/{awb}", 200),
    ]


async def test_slow_saves_and_outlasts_a_short_timeout(
    connect: Connect, app: FastAPI, tms: FakeTms, fake_clock: FakeClock
) -> None:
    awb = awb_of(tms)
    tms.faults.next("write", Fault.SLOW)
    async with connect(app, read_timeout=0.3) as client:
        with pytest.raises(httpx.ReadTimeout):
            await book(client, fake_clock, awb)
    assert tms.bookings(awb) == 1


async def test_slow_takes_ten_simulated_seconds(
    app: FastAPI, tms: FakeTms, fake_clock: FakeClock
) -> None:
    tms.faults.next("write", Fault.SLOW, Fault.SLOW)
    started = fake_clock.monotonic()
    async with in_process(app, read_timeout=None) as client:
        assert (await book(client, fake_clock, awb_of(tms))).status_code == 200
    assert fake_clock.monotonic() - started == 10
    async with in_process(app, read_timeout=3) as client:
        with pytest.raises(httpx.ReadTimeout):
            await book(client, fake_clock, awb_of(tms, 1))
    assert fake_clock.monotonic() - started == 13


async def test_slow_really_waits_on_a_socket(
    app: FastAPI, tms: FakeTms, fake_clock: FakeClock
) -> None:
    tms.faults.slow_seconds = 0.3
    tms.faults.next("write", Fault.SLOW)
    loop = asyncio.get_running_loop()
    async with over_socket(app) as client:
        started = loop.time()
        assert (await book(client, fake_clock, awb_of(tms))).status_code == 200
        assert loop.time() - started >= 0.25


@pytest.mark.parametrize("retry_after", [7, "Tue, 22 Dec 2026 12:00:30 GMT"])
async def test_retry_after_is_sent_as_given(
    connect: Connect, app: FastAPI, tms: FakeTms, retry_after: int | str
) -> None:
    tms.faults.retry_after = retry_after
    tms.faults.next("read", Fault.RATE_LIMIT)
    async with connect(app) as client:
        reply = await client.get("/v1/ndr")
    assert (reply.status_code, reply.headers["Retry-After"]) == (429, str(retry_after))


async def test_outage_lasts_until_it_is_switched_off(
    connect: Connect, app: FastAPI, tms: FakeTms, fake_clock: FakeClock
) -> None:
    awb = awb_of(tms)
    async with connect(app) as client:
        tms.faults.outage = Fault.ERROR_BEFORE
        for _ in range(3):
            assert (await book(client, fake_clock, awb)).status_code == 500
        tms.faults.outage = Fault.UNREACHABLE
        for _ in range(3):
            with pytest.raises(httpx.TransportError):
                await book(client, fake_clock, awb)
        assert tms.bookings(awb) == 0
        tms.faults.outage = None
        assert (await book(client, fake_clock, awb)).status_code == 200


async def test_unreachable_is_a_connect_error_in_process(
    client: httpx.AsyncClient, tms: FakeTms
) -> None:
    tms.faults.next("read", Fault.UNREACHABLE)
    with pytest.raises(httpx.ConnectError):
        await client.get("/v1/ndr")


# --- Choosing faults


async def test_a_queued_fault_waits_for_its_action(
    client: httpx.AsyncClient, tms: FakeTms, fake_clock: FakeClock
) -> None:
    awb = awb_of(tms)
    tms.faults.next("write", None, Fault.ERROR_BEFORE, action="opt-out")
    assert (await book(client, fake_clock, awb)).status_code == 200
    url = f"/v1/shipments/{awb}/opt-out"
    replies = [await client.post(url, json={"reason": "Synthetic"}) for _ in range(3)]
    assert [reply.status_code for reply in replies] == [200, 500, 200]
    assert tms.effects(awb)["CUSTOMER_OPTED_OUT"] == 2


def test_a_fault_that_could_never_fire_is_refused() -> None:
    plan = FaultPlan()
    with pytest.raises(ValueError, match="opt_out"):
        plan.next("write", Fault.SLOW, action="opt_out")
    with pytest.raises(ValueError, match="webhook_dup"):
        plan.next("write", Fault.WEBHOOK_DUP)


async def test_random_faults_are_finite_so_retries_book_once_each(
    app: FastAPI, tms: FakeTms, fake_clock: FakeClock
) -> None:
    tms.faults.randomize(seed=7, probability=0.8, per_shipment=3)
    awbs = [awb_of(tms, index) for index in range(AWBS)]

    async def until_booked(client: httpx.AsyncClient, awb: str) -> None:
        for _ in range(4):
            try:
                if (await book(client, fake_clock, awb, f"key-{awb}")).status_code == 200:
                    return
            except httpx.TransportError:
                continue
        pytest.fail("a shipment had more faults than its limit")

    async with in_process(app) as client:
        await asyncio.gather(*(until_booked(client, awb) for awb in awbs))
    assert {tms.bookings(awb) for awb in awbs} == {1}
    seen = {call.fault for call in tms.calls_log}
    assert seen == {
        None,
        Fault.ERROR_BEFORE,
        Fault.ERROR_AFTER,
        Fault.DROP_AFTER,
        Fault.SLOW,
        Fault.RATE_LIMIT,
    }


def test_random_faults_do_not_depend_on_call_order() -> None:
    def draw(awbs: list[str]) -> dict[str, list[Fault | None]]:
        plan = FaultPlan()
        plan.randomize(seed=1, probability=0.5)
        drawn: dict[str, list[Fault | None]] = {"A": [], "B": []}
        for awb in awbs:
            drawn[awb].append(plan.choose("write", "rto", awb))
        return drawn

    assert draw(["A"] * 9 + ["B"] * 9) == draw(["B", "A"] * 9)


# --- Webhooks


async def test_webhooks_arrive_once_five_times_or_never(fake_clock: FakeClock) -> None:
    received: list[tuple[str, dict[str, Any]]] = []

    async def deliver(url: str, payload: dict[str, Any]) -> None:
        received.append((url, payload))

    app = create_fake_tms(fake_clock, calls_per_minute=None, deliver=deliver)
    tms: FakeTms = app.state.tms
    tms.create_tenant(KEY, seeded=1)
    awb = awb_of(tms)
    async with in_process(app) as client:
        await tms.fail_again(awb, at=fake_clock.now())
        assert received == []  # nobody registered yet
        await client.post("/v1/webhooks", json={"url": "http://hook.test/x"})
        tms.faults.next("webhook", None, Fault.WEBHOOK_DUP, Fault.WEBHOOK_DROP)

        ndr = (await client.post("/v1/sandbox/ndr", json={"reason_code": "ADDRESS_ISSUE"})).json()
        data = {"awb": ndr["awb"], "ndr_id": ndr["ndr_id"]}
        once = ("http://hook.test/x", {"event": "ndr.created", "data": data})
        assert received == [once]

        again = await tms.fail_again(awb, at=fake_clock.now())
        assert [payload["data"]["ndr_id"] for _, payload in received[1:]] == [again["ndr_id"]] * 5

        lost = (await client.post("/v1/sandbox/ndr", json={"reason_code": "ADDRESS_ISSUE"})).json()
        assert len(received) == 6
        assert (await page(client, 1)).data[-1].awb == lost["awb"]
    assert tms.deliveries == received
