"""How each TMS reply or failure is named, and what the client refuses to leak."""

import asyncio
import io
import json
import logging
from collections.abc import AsyncIterator, Callable, Iterator
from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

import httpx
import pytest
from pydantic import SecretStr
from sqlalchemy.ext.asyncio import AsyncConnection

from app.logs import SafeJsonFormatter
from app.tms.client import MAX_REPLY_BYTES, TmsClient, build_http, parse_retry_after
from app.tms.limiter import BudgetExhausted
from app.tms.types import Action, Credential, Failure, Lane, TmsReadFailed, WriteResult
from tests.conftest import FakeClock

ORIGIN = "http://127.0.0.1:9"
AWB = "AWB/1 ?#é"
KEY = "synthetic-key-value"
PHONE = "9000000001"
STREET = "1 Synthetic Road"
BODY = json.dumps({"line1": STREET, "phone": PHONE}, separators=(",", ":")).encode()
CRED = Credential(uuid4(), SecretStr(KEY))
STATE: dict[str, Any] = {
    "awb": AWB,
    "status": "REATTEMPT_SCHEDULED",
    "payment_mode": "COD",
    "next_attempt": {"date": "2026-12-23", "slot": "morning"},
    "address": {"line1": STREET, "city": "Pune", "pincode": "411001"},
    "opted_out": False,
}
ROW: dict[str, Any] = {
    "ndr_id": "N1",
    "awb": AWB,
    "brand": "Synthetic",
    "reason_code": "CUSTOMER_UNAVAILABLE",
    "attempt_no": 1,
    "attempted_at": "2026-12-22T10:00:00+05:30",
    "payment_mode": "COD",
    "customer": {"name": "Test", "phone": PHONE},
    "address": STATE["address"],
}
PAGE: dict[str, Any] = {"data": [ROW], "page": 2, "per_page": 50, "total": 51, "next_page": None}

Handler = Callable[[httpx.Request], httpx.Response]


class StubLimiter:
    def __init__(self, slots: int = 100) -> None:
        self.slots = slots
        self.lanes: list[Lane] = []
        self.cooldowns: list[float] = []

    async def acquire(self, _id: UUID, lane: Lane, *, deadline: float | None = None) -> int:
        if self.slots == 0:
            raise BudgetExhausted
        self.slots -= 1
        self.lanes.append(lane)
        return len(self.lanes)

    async def renew(self, _connection: AsyncConnection, _call: int) -> bool:
        return True

    async def cool_down(self, credential_id: UUID, seconds: float) -> None:
        assert credential_id == CRED.id
        self.cooldowns.append(seconds)


class Remote:
    """Answers with each step in turn and keeps repeating the last one."""

    def __init__(self, *steps: httpx.Response | Exception | Handler) -> None:
        self._steps = list(steps)
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        step = self._steps.pop(0) if len(self._steps) > 1 else self._steps[0]
        if isinstance(step, Exception):
            raise step
        if isinstance(step, httpx.Response):
            return httpx.Response(step.status_code, headers=step.headers, content=step.content)
        return step(request)


def connect(
    handler: Handler, clock: FakeClock, limiter: StubLimiter | None = None, jitter: float = 1.0
) -> TmsClient:
    http = build_http(ORIGIN, transport=httpx.MockTransport(handler))
    return TmsClient(http, limiter or StubLimiter(), clock, jitter=lambda: jitter)


async def book(client: TmsClient, **options: Any) -> WriteResult:
    slot = await client.reserve(CRED, Lane.INTERACTIVE)
    assert slot is not None
    return await client.write(slot, AWB, Action.PAYMENT_MODE, BODY, "stable-key", **options)


def error(status: int, code: str = "BAD_SLOT", **headers: str) -> httpx.Response:
    message = f"{PHONE} {STREET}"
    return httpx.Response(
        status, json={"error": {"code": code, "message": message}}, headers=headers
    )


def ok(content: Any) -> httpx.Response:
    return httpx.Response(200, json=content)


# --- Writes

HTML = httpx.Response(404, html="<html>CDN error</html>")
OUTCOMES: dict[str, tuple[httpx.Response | Exception, Failure, str | None]] = {
    "other shipment": (ok({**STATE, "awb": "OTHER"}), Failure.MALFORMED, None),
    "missing field": (ok({"awb": AWB}), Failure.MALFORMED, None),
    "not json": (httpx.Response(200, text="<html>"), Failure.MALFORMED, None),
    "empty": (httpx.Response(204), Failure.MALFORMED, None),
    "redirect": (httpx.Response(307, headers={"Location": "/x"}), Failure.MALFORMED, None),
    "rejected": (error(422), Failure.REJECTED, "BAD_SLOT"),
    "opted out": (error(409, "OPTED_OUT"), Failure.REJECTED, "OPTED_OUT"),
    "html 404": (HTML, Failure.MALFORMED, None),
    "code that is text": (error(422, f"call {PHONE}"), Failure.MALFORMED, None),
    "json list": (httpx.Response(400, json=[1]), Failure.MALFORMED, None),
    "401": (error(401, "UNAUTHORIZED"), Failure.UNAUTHORIZED, None),
    "403": (httpx.Response(403, html="<html>"), Failure.UNAUTHORIZED, None),
    "429": (error(429, "SLOW"), Failure.THROTTLED, None),
    "500": (error(500), Failure.SERVER_ERROR, None),
    "503 html": (httpx.Response(503, html="<html>"), Failure.SERVER_ERROR, None),
    "connect": (httpx.ConnectError(ORIGIN), Failure.NOT_SENT, None),
    "connect timeout": (httpx.ConnectTimeout(ORIGIN), Failure.NOT_SENT, None),
    "pool timeout": (httpx.PoolTimeout(ORIGIN), Failure.NOT_SENT, None),
    "read timeout": (httpx.ReadTimeout(ORIGIN), Failure.TIMEOUT, None),
    "write timeout": (httpx.WriteTimeout(ORIGIN), Failure.TIMEOUT, None),
    "reset": (httpx.ReadError(ORIGIN), Failure.DISCONNECTED, None),
    "closed early": (httpx.RemoteProtocolError(ORIGIN), Failure.DISCONNECTED, None),
    "undecodable": (httpx.DecodingError(ORIGIN), Failure.MALFORMED, None),
}


@pytest.fixture
def log() -> Iterator[io.StringIO]:
    """Everything any library logs, as our formatter would print it."""
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    handler.setFormatter(SafeJsonFormatter())
    root = logging.getLogger()
    level = root.level
    root.addHandler(handler)
    root.setLevel(logging.DEBUG)
    yield stream
    root.removeHandler(handler)
    root.setLevel(level)


def assert_no_secrets(*texts: str) -> None:
    for text in texts:
        for secret in (KEY, PHONE, STREET, AWB, "AWB%2F1", ORIGIN, "stable-key"):
            assert secret not in text


@pytest.mark.parametrize(("reply", "failure", "code"), OUTCOMES.values(), ids=OUTCOMES.keys())
async def test_failed_write_is_named_once_and_leaks_nothing(
    reply: httpx.Response | Exception,
    failure: Failure,
    code: str | None,
    fake_clock: FakeClock,
    log: io.StringIO,
) -> None:
    remote, limiter = Remote(reply), StubLimiter()
    result = await book(connect(remote, fake_clock, limiter))
    assert (result.failure, result.code, result.accepted) == (failure, code, None)
    assert result.status == (reply.status_code if isinstance(reply, httpx.Response) else None)
    assert len(remote.requests) == 1
    assert limiter.lanes == [Lane.INTERACTIVE]
    assert "tms_call_failed" in log.getvalue()
    assert_no_secrets(repr(result), str(result), log.getvalue())


async def test_accepted_write_sends_the_exact_body_and_key(
    fake_clock: FakeClock, log: io.StringIO
) -> None:
    remote = Remote(ok({**STATE, "payment_link": "https://pay.invalid/x"}))
    result = await book(connect(remote, fake_clock))
    assert result.failure is None
    assert result.accepted is not None
    assert result.accepted.awb == AWB
    [request] = remote.requests
    assert request.method == "POST"
    assert request.content == BODY
    assert request.url.raw_path == b"/v1/shipments/AWB%2F1%20%3F%23%C3%A9/payment-mode"
    assert request.headers["Content-Type"] == "application/json"
    assert request.headers["Idempotency-Key"] == "stable-key"
    assert request.headers["Authorization"] == f"Bearer {KEY}"
    assert_no_secrets(repr(result), log.getvalue())


async def test_write_without_time_is_never_sent(fake_clock: FakeClock) -> None:
    remote = Remote(ok(STATE))
    late = await book(connect(remote, fake_clock), deadline=fake_clock.monotonic())
    assert late.failure is Failure.BUDGET
    assert not late.ambiguous
    assert remote.requests == []


async def test_deadline_shortens_the_attempt(fake_clock: FakeClock) -> None:
    remote = Remote(ok(STATE))
    client = connect(remote, fake_clock)
    await book(client, deadline=fake_clock.monotonic() + 1)
    await book(client, deadline=fake_clock.monotonic() + 60)
    limits = [request.extensions["timeout"]["read"] for request in remote.requests]
    assert limits == pytest.approx([1.0, 3.0])


async def test_slow_trickle_ends_at_the_total_time_limit(fake_clock: FakeClock) -> None:
    async def trickle() -> AsyncIterator[bytes]:
        while True:
            yield b" "
            await asyncio.sleep(0.01)

    client = connect(lambda _: httpx.Response(200, content=trickle()), fake_clock)
    assert (await book(client, timeout=0.1)).failure is Failure.TIMEOUT


async def test_cancel_propagates(fake_clock: FakeClock) -> None:
    async def never() -> AsyncIterator[bytes]:
        await asyncio.sleep(60)
        yield b""

    client = connect(lambda _: httpx.Response(200, content=never()), fake_clock)
    task = asyncio.create_task(book(client))
    await asyncio.sleep(0.05)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task


async def test_oversized_reply_is_malformed_and_not_read_to_the_end(
    fake_clock: FakeClock,
) -> None:
    sent = 0

    async def flood() -> AsyncIterator[bytes]:
        nonlocal sent
        while True:
            sent += 100_000
            yield b" " * 100_000

    client = connect(lambda _: httpx.Response(200, content=flood()), fake_clock)
    assert (await book(client)).failure is Failure.MALFORMED
    assert sent <= MAX_REPLY_BYTES + 200_000


async def test_throttled_write_cools_the_key_down(fake_clock: FakeClock) -> None:
    limiter = StubLimiter()
    result = await book(connect(Remote(error(429, **{"Retry-After": "7"})), fake_clock, limiter))
    assert result.retry_after == 7
    assert limiter.cooldowns == [7]


# --- The shared connection


async def test_redirect_is_not_followed_even_to_the_same_host(fake_clock: FakeClock) -> None:
    remote = Remote(httpx.Response(302, headers={"Location": f"{ORIGIN}/elsewhere"}))
    with pytest.raises(TmsReadFailed) as caught:
        await connect(remote, fake_clock).shipment(CRED, AWB, lane=Lane.START, attempts=1)
    assert caught.value.failure is Failure.MALFORMED
    assert len(remote.requests) == 1


async def test_cookies_are_neither_kept_nor_sent(fake_clock: FakeClock) -> None:
    remote = Remote(httpx.Response(200, json=STATE, headers={"Set-Cookie": "session=1; Path=/"}))
    http = build_http(ORIGIN, transport=httpx.MockTransport(remote))
    client = TmsClient(http, StubLimiter(), fake_clock)
    await book(client)
    await book(client)
    assert len(http.cookies.jar) == 0
    assert all("Cookie" not in request.headers for request in remote.requests)
    assert "Authorization" not in http.headers


@pytest.mark.parametrize("key", ["ключ-secret", "line\nbreak-secret"])
async def test_odd_key_never_shows_in_an_error(
    key: str, fake_clock: FakeClock, log: io.StringIO
) -> None:
    cred = Credential(CRED.id, SecretStr(key))
    # The real transport, against a port where nothing listens.
    async with build_http(ORIGIN) as http:
        with pytest.raises(TmsReadFailed) as caught:
            await TmsClient(http, StubLimiter(), fake_clock).shipment(
                cred, AWB, lane=Lane.START, attempts=1
            )
    assert caught.value.__context__ is None
    assert "secret" not in repr(caught.value) + log.getvalue()


@pytest.mark.parametrize("awb", ["..", ".", "../ndr"])
async def test_awb_cannot_leave_its_path_segment(awb: str, fake_clock: FakeClock) -> None:
    remote = Remote(error(404, "NOT_FOUND"))
    with pytest.raises(TmsReadFailed):
        await connect(remote, fake_clock).shipment(CRED, awb, lane=Lane.START)
    path = remote.requests[0].url.raw_path
    assert path.startswith(b"/v1/shipments/%2E")
    assert path.count(b"/") == 3


# --- Reads


async def test_ndr_reads(fake_clock: FakeClock) -> None:
    remote = Remote(ok(PAGE))
    client = connect(remote, fake_clock)
    page = await client.open_ndrs(CRED, 2, lane=Lane.POLL)
    rows = await client.ndrs_for_awb(CRED, AWB, lane=Lane.RECONCILE)
    assert page.total == 51
    assert [row.ndr_id for row in rows] == ["N1"]
    first, second = (dict(request.url.params) for request in remote.requests)
    assert first == {"status": "open", "page": "2", "per_page": "50"}
    assert second == {"awb": AWB}
    assert_no_secrets(repr(page), repr(rows))


@pytest.mark.parametrize("broken", [rb"\ud83d", b"\xe9"], ids=["half an emoji", "not UTF-8"])
async def test_a_broken_character_does_not_hide_the_page(
    broken: bytes, fake_clock: FakeClock
) -> None:
    text = json.dumps({**PAGE, "data": [{**ROW, "courier_remark": "gate @@ closed"}]})
    body = text.encode().replace(b"@@", broken)
    client = connect(Remote(httpx.Response(200, content=body)), fake_clock)
    (row,) = (await client.open_ndrs(CRED, 1, lane=Lane.POLL)).data
    assert row.ndr_id == "N1"
    assert row.courier_remark is not None
    row.courier_remark.encode()  # Postgres can store it


async def test_a_reply_nested_without_end_is_malformed(fake_clock: FakeClock) -> None:
    client = connect(Remote(httpx.Response(200, content=b"[" * 100_000)), fake_clock)
    with pytest.raises(TmsReadFailed) as failed:
        await client.open_ndrs(CRED, 1, lane=Lane.POLL)
    assert failed.value.failure is Failure.MALFORMED


async def test_shipment_read(fake_clock: FakeClock) -> None:
    client = connect(Remote(ok({**STATE, "timeline": []})), fake_clock)
    view = await client.shipment(CRED, AWB, lane=Lane.INTERACTIVE)
    assert view.status == "REATTEMPT_SCHEDULED"


async def test_answer_about_another_shipment_is_malformed(fake_clock: FakeClock) -> None:
    other = {**PAGE, "data": [{**ROW, "awb": "OTHER"}]}
    remote = Remote(ok({**STATE, "awb": "OTHER", "timeline": []}), ok(other))
    client = connect(remote, fake_clock)
    with pytest.raises(TmsReadFailed) as shipment:
        await client.shipment(CRED, AWB, lane=Lane.START, attempts=1)
    with pytest.raises(TmsReadFailed) as rows:
        await client.ndrs_for_awb(CRED, AWB, lane=Lane.START)
    assert shipment.value.failure is rows.value.failure is Failure.MALFORMED


async def test_pincode(fake_clock: FakeClock) -> None:
    client = connect(
        Remote(ok({"valid": True, "serviceable": False}), error(404, "NOT_FOUND"), HTML),
        fake_clock,
    )
    known = await client.pincode(CRED, "560001", lane=Lane.INTERACTIVE)
    assert (known.valid, known.serviceable) == (True, False)
    for _ in range(2):  # neither a missing route nor a CDN page says "not served"
        with pytest.raises(TmsReadFailed):
            await client.pincode(CRED, "560001", lane=Lane.INTERACTIVE)


@pytest.mark.parametrize(
    "trouble",
    [
        error(500),
        httpx.ReadTimeout("x"),
        httpx.ReadError("x"),
        httpx.ConnectError("x"),
        httpx.Response(200, text="<html>"),
    ],
    ids=["500", "timeout", "disconnect", "refused", "malformed"],
)
async def test_unclear_reads_are_retried_with_backoff(
    trouble: httpx.Response | Exception, fake_clock: FakeClock
) -> None:
    limiter = StubLimiter()
    remote = Remote(trouble, trouble, ok({**STATE, "timeline": []}))
    await connect(remote, fake_clock, limiter).shipment(CRED, AWB, lane=Lane.START)
    assert limiter.lanes == [Lane.START] * 3  # each attempt takes a slot
    assert fake_clock.monotonic() == pytest.approx(1000 + 0.5 + 1.0)


@pytest.mark.parametrize(("reply", "failure", "code"), OUTCOMES.values(), ids=OUTCOMES.keys())
async def test_failed_read_stops_after_its_attempts_and_leaks_nothing(
    reply: httpx.Response | Exception,
    failure: Failure,
    code: str | None,
    fake_clock: FakeClock,
    log: io.StringIO,
) -> None:
    remote = Remote(reply)
    with pytest.raises(TmsReadFailed) as caught:
        await connect(remote, fake_clock).shipment(CRED, AWB, lane=Lane.START)
    final = failure in {Failure.REJECTED, Failure.UNAUTHORIZED}
    assert len(remote.requests) == (1 if final else 3)
    assert (caught.value.failure, caught.value.code) == (failure, code)
    assert caught.value.__context__ is None
    assert_no_secrets(repr(caught.value), str(caught.value), log.getvalue())


async def test_read_never_starts_an_attempt_after_the_deadline(fake_clock: FakeClock) -> None:
    def slow(_: httpx.Request) -> httpx.Response:
        fake_clock.advance(2)
        return error(500)

    remote = Remote(slow)
    with pytest.raises(TmsReadFailed) as caught:
        await connect(remote, fake_clock).shipment(
            CRED, AWB, lane=Lane.START, deadline=fake_clock.monotonic() + 3, attempts=9
        )
    # Two attempts of 2 s with 0.5 s between them. The second got the 0.5 s that were left.
    assert caught.value.failure is Failure.SERVER_ERROR
    assert [r.extensions["timeout"]["read"] for r in remote.requests] == pytest.approx([3.0, 0.5])


async def test_throttled_read_leaves_the_waiting_to_the_limiter(fake_clock: FakeClock) -> None:
    limiter = StubLimiter()
    throttled = error(429, **{"Retry-After": "9"})
    remote = Remote(throttled, ok({**STATE, "timeline": []}))
    await connect(remote, fake_clock, limiter).shipment(CRED, AWB, lane=Lane.START)
    assert limiter.cooldowns == [9]
    assert fake_clock.monotonic() == 1000


async def test_refused_retry_reports_the_failure_that_was_seen(fake_clock: FakeClock) -> None:
    throttled = error(429, **{"Retry-After": "9"})
    with pytest.raises(TmsReadFailed) as seen:
        await connect(Remote(throttled), fake_clock, StubLimiter(1)).shipment(
            CRED, AWB, lane=Lane.START
        )
    assert (seen.value.failure, seen.value.status) == (Failure.THROTTLED, 429)
    assert seen.value.retry_after == 9
    with pytest.raises(TmsReadFailed) as unsent:
        await connect(Remote(throttled), fake_clock, StubLimiter(0)).shipment(
            CRED, AWB, lane=Lane.START
        )
    assert unsent.value.failure is Failure.BUDGET


@pytest.mark.parametrize(
    ("value", "seconds"),
    [
        ("12", 12),
        (" 12 ", 12),
        ("0", 1),
        ("-5", 1),
        ("999999", 3600),
        ("9" * 5000, 60),
        ("Tue, 22 Dec 2026 12:00:30 GMT", 30),
        ("Tue, 22 Dec 2026 11:00:00 GMT", 1),
        ("Tue, 22 Dec 2026 12:00:30 -0000", 30),
        ("Fri, 01 Jan 2100 00:00:00 GMT", 3600),
        ("Tue, 99 Dec 2026 12:00:30 GMT", 60),
        ("1.5", 60),
        ("soon", 60),
        ("", 60),
        (None, 60),
    ],
)
def test_retry_after(value: str | None, seconds: float) -> None:
    assert parse_retry_after(value, datetime(2026, 12, 22, 12, tzinfo=UTC)) == seconds


async def test_a_call_slot_pays_for_one_request(fake_clock: FakeClock) -> None:
    remote = Remote(httpx.Response(500))
    client = connect(remote, fake_clock, StubLimiter(slots=1))
    slot = await client.reserve(CRED, Lane.INTERACTIVE)
    assert slot is not None
    await client.write(slot, AWB, Action.PAYMENT_MODE, BODY, "stable-key")
    with pytest.raises(RuntimeError, match="slot"):
        await client.write(slot, AWB, Action.PAYMENT_MODE, BODY, "stable-key")
    assert len(remote.requests) == 1
    assert await client.reserve(CRED, Lane.INTERACTIVE) is None
