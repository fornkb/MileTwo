"""The TMS over HTTP: one budgeted attempt per call, and a name for every way it can fail.

Rules:
- Every attempt, retries included, first takes a slot from the limiter.
- Reads retry here, because reading twice is harmless. Writes never do: after an unclear
  write the caller must look at the shipment before it decides anything.
- Only a reply that parses, for the shipment we asked about, counts as an answer.
- No error or log line carries the key, a body, a URL or the text of a library error.
"""

# ruff: noqa: ASYNC109 - callers choose a time per attempt, and the deadline can shorten it

import json
import logging
import random
import re
from asyncio import timeout as time_limit
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from functools import partial
from http.cookiejar import CookieJar, DefaultCookiePolicy
from typing import Protocol
from urllib.parse import quote
from uuid import UUID

import httpx
from pydantic import BaseModel, ValidationError
from sqlalchemy.ext.asyncio import AsyncConnection

from app.clock import Clock
from app.logs import log_event
from app.tms.limiter import BudgetExhausted
from app.tms.types import (
    AMBIGUOUS,
    Action,
    Credential,
    Failure,
    Lane,
    NdrPage,
    NdrRow,
    PincodeView,
    ShipmentState,
    ShipmentView,
    TmsReadFailed,
    WriteResult,
)

logger = logging.getLogger(__name__)

PER_PAGE = 50
READ_TIMEOUT_SECONDS = 8.0
READ_ATTEMPTS = 3
WRITE_TIMEOUT_SECONDS = 3.0
MAX_REPLY_BYTES = 2_000_000

BACKOFF_BASE_SECONDS = 0.5
BACKOFF_CAP_SECONDS = 4.0

RETRY_AFTER_DEFAULT = 60.0
RETRY_AFTER_MIN = 1.0
RETRY_AFTER_MAX = 3600.0

_RETRY_READS = AMBIGUOUS | {Failure.NOT_SENT, Failure.THROTTLED}
_ERROR_CODE = re.compile(r"[A-Za-z][A-Za-z0-9_]{0,63}")


class Limiter(Protocol):
    async def acquire(
        self, credential_id: UUID, lane: Lane, *, deadline: float | None = None
    ) -> int: ...

    async def renew(self, connection: AsyncConnection, call: int) -> bool: ...

    async def cool_down(self, credential_id: UUID, seconds: float) -> None: ...


@dataclass(eq=False, slots=True)
class Slot:
    """One call, already counted for this key. It pays for exactly one write."""

    cred: Credential
    call: int
    spent: bool = False


@dataclass(frozen=True, slots=True)
class _Answer[T]:
    status: int
    value: T = field(repr=False)


@dataclass(frozen=True, slots=True)
class _Failed:
    failure: Failure
    status: int | None = None
    code: str | None = None
    retry_after: float | None = None


def build_http(
    origin: str, *, transport: httpx.AsyncBaseTransport | None = None
) -> httpx.AsyncClient:
    """The origin must come from resolve_tms_origin. Keys are added per request."""
    return httpx.AsyncClient(
        base_url=origin,
        transport=transport,
        follow_redirects=False,
        trust_env=False,
        # Tenants share this client, so a cookie from one must never reach another.
        cookies=CookieJar(DefaultCookiePolicy(allowed_domains=[])),
        limits=httpx.Limits(max_connections=20, max_keepalive_connections=10),
        headers={"User-Agent": "delivery-recovery", "Accept": "application/json"},
    )


def parse_retry_after(value: str | None, now: datetime) -> float:
    """Seconds to wait, from a number of seconds or an HTTP date."""
    text = (value or "").strip()
    try:
        if re.fullmatch(r"-?[0-9]+", text):
            seconds = float(int(text))
        else:
            until = parsedate_to_datetime(text)
            if until.tzinfo is None:
                until = until.replace(tzinfo=UTC)
            seconds = (until - now).total_seconds()
    except (ValueError, TypeError, OverflowError):
        return RETRY_AFTER_DEFAULT
    return min(max(seconds, RETRY_AFTER_MIN), RETRY_AFTER_MAX)


def _model[M: BaseModel](model: type[M], body: bytes) -> M:
    """Read a reply. Raises ValueError when it makes no sense."""
    try:
        return model.model_validate_json(body)
    except ValidationError:
        pass
    # One broken character, such as half an emoji where a remark was cut off, makes the strict
    # parser refuse the whole page. Replace such characters and try once more.
    try:
        reply = json.loads(body.decode("utf-8", "replace"))
    except RecursionError:
        raise ValueError("nested too deeply") from None
    text = json.dumps(reply, ensure_ascii=False)
    return model.model_validate_json(text.encode("utf-8", "replace"))


class TmsClient:
    def __init__(
        self,
        http: httpx.AsyncClient,
        limiter: Limiter,
        clock: Clock,
        *,
        jitter: Callable[[], float] = random.random,
    ) -> None:
        self._http = http
        self._limiter = limiter
        self._clock = clock
        self._jitter = jitter

    # --- Reads. They return a trusted answer or raise TmsReadFailed.

    async def open_ndrs(
        self, cred: Credential, page: int, *, lane: Lane, deadline: float | None = None
    ) -> NdrPage:
        params = {"status": "open", "page": str(page), "per_page": str(PER_PAGE)}
        return await self._read(
            cred,
            "/v1/ndr",
            partial(_model, NdrPage),
            params=params,
            lane=lane,
            deadline=deadline,
        )

    async def ndrs_for_awb(
        self, cred: Credential, awb: str, *, lane: Lane, deadline: float | None = None
    ) -> list[NdrRow]:
        """Every NDR of one shipment, open and closed."""

        def parse(body: bytes) -> list[NdrRow]:
            page = _model(NdrPage, body)
            if page.unreadable:  # leaving it out would look like "no failed delivery"
                raise ValueError("unreadable row")
            if any(row.awb != awb for row in page.data):
                raise ValueError("another shipment")
            return page.data

        return await self._read(
            cred, "/v1/ndr", parse, params={"awb": awb}, lane=lane, deadline=deadline
        )

    async def shipment(
        self,
        cred: Credential,
        awb: str,
        *,
        lane: Lane,
        deadline: float | None = None,
        timeout: float = READ_TIMEOUT_SECONDS,
        attempts: int = READ_ATTEMPTS,
    ) -> ShipmentView:
        def parse(body: bytes) -> ShipmentView:
            view = _model(ShipmentView, body)
            if view.awb != awb:
                raise ValueError("another shipment")
            return view

        return await self._read(
            cred,
            f"/v1/shipments/{_part(awb)}",
            parse,
            lane=lane,
            deadline=deadline,
            timeout=timeout,
            attempts=attempts,
        )

    async def pincode(
        self,
        cred: Credential,
        pincode: str,
        *,
        lane: Lane,
        deadline: float | None = None,
        timeout: float = READ_TIMEOUT_SECONDS,
        attempts: int = READ_ATTEMPTS,
    ) -> PincodeView:
        return await self._read(
            cred,
            f"/v1/pincodes/{_part(pincode)}",
            partial(_model, PincodeView),
            lane=lane,
            deadline=deadline,
            timeout=timeout,
            attempts=attempts,
        )

    # --- Writes

    async def reserve(
        self, cred: Credential, lane: Lane, *, deadline: float | None = None
    ) -> Slot | None:
        """Wait for a call slot. None means that there is none before the deadline.

        This is separate from write(), so that a caller can do its last checks after the
        wait. The wait can take many seconds, and a customer may say STOP in that time.
        """
        try:
            return Slot(cred, await self._limiter.acquire(cred.id, lane, deadline=deadline))
        except BudgetExhausted:
            return None

    async def renew(self, connection: AsyncConnection, slot: Slot) -> bool:
        """Count the slot from now on, in the transaction of the last checks.

        False means: do not send. The key was paused, or the checks took too long.
        """
        return await self._limiter.renew(connection, slot.call)

    async def write(
        self,
        slot: Slot,
        awb: str,
        action: Action,
        body: bytes,
        idempotency_key: str,
        *,
        deadline: float | None = None,
        timeout: float = WRITE_TIMEOUT_SECONDS,
    ) -> WriteResult:
        """One attempt, sent at once. Remote trouble is returned, never raised.

        Our own database errors raise.
        """
        if slot.spent:
            raise RuntimeError("every request needs its own call slot")
        slot.spent = True

        def parse(reply: bytes) -> ShipmentState:
            state = _model(ShipmentState, reply)
            if state.awb != awb:
                raise ValueError("another shipment")
            return state

        reply = await self._send(
            slot.cred,
            "POST",
            f"/v1/shipments/{_part(awb)}/{action.path}",
            parse,
            content=body,
            headers={"Content-Type": "application/json", "Idempotency-Key": idempotency_key},
            deadline=deadline,
            timeout=timeout,
        )
        if isinstance(reply, _Answer):
            return WriteResult(accepted=reply.value, status=reply.status)
        return WriteResult(
            failure=reply.failure,
            status=reply.status,
            code=reply.code,
            retry_after=reply.retry_after,
        )

    # --- The sandbox

    async def create_sandbox_ndr(
        self,
        cred: Credential,
        *,
        reason_code: str,
        language: str,
        customer_name: str,
        lane: Lane,
        deadline: float | None = None,
    ) -> NdrRow:
        """One new synthetic parcel with a failed delivery. Only for the public demo.

        One attempt, never repeated here. A lost reply may leave a parcel on the sandbox that
        nobody uses, and a later call simply creates another one. That harms nobody.
        """
        if await self.reserve(cred, lane, deadline=deadline) is None:
            raise TmsReadFailed(Failure.BUDGET)
        body = {"reason_code": reason_code, "language": language, "customer_name": customer_name}
        reply = await self._send(
            cred,
            "POST",
            "/v1/sandbox/ndr",
            partial(_model, NdrRow),
            content=json.dumps(body).encode(),
            headers={"Content-Type": "application/json"},
            deadline=deadline,
            timeout=READ_TIMEOUT_SECONDS,
        )
        if isinstance(reply, _Answer):
            return reply.value
        raise TmsReadFailed(
            reply.failure, status=reply.status, code=reply.code, retry_after=reply.retry_after
        )

    # --- Shared

    async def _read[T](
        self,
        cred: Credential,
        path: str,
        parse: Callable[[bytes], T],
        *,
        params: Mapping[str, str] | None = None,
        lane: Lane,
        deadline: float | None,
        timeout: float = READ_TIMEOUT_SECONDS,
        attempts: int = READ_ATTEMPTS,
    ) -> T:
        error = TmsReadFailed(Failure.BUDGET)
        for attempt in range(1, attempts + 1):
            reply = await self._attempt(
                cred,
                "GET",
                path,
                parse,
                params=params,
                lane=lane,
                deadline=deadline,
                timeout=timeout,
            )
            if isinstance(reply, _Answer):
                return reply.value
            failure = reply.failure
            if failure is Failure.BUDGET and attempt > 1:
                break  # the retry was never sent, so the earlier failure is the news
            error = TmsReadFailed(
                failure, status=reply.status, code=reply.code, retry_after=reply.retry_after
            )
            if failure not in _RETRY_READS or attempt == attempts:
                break
            if failure is not Failure.THROTTLED:  # there the limiter does the waiting
                longest = min(BACKOFF_CAP_SECONDS, BACKOFF_BASE_SECONDS * 2 ** (attempt - 1))
                delay = self._jitter() * longest
                if deadline is not None and self._clock.monotonic() + delay >= deadline:
                    break
                await self._clock.sleep(delay)
        raise error

    async def _attempt[T](
        self,
        cred: Credential,
        method: str,
        path: str,
        parse: Callable[[bytes], T],
        *,
        params: Mapping[str, str] | None = None,
        lane: Lane,
        deadline: float | None,
        timeout: float,
    ) -> _Answer[T] | _Failed:
        """Take a slot and send once."""
        if await self.reserve(cred, lane, deadline=deadline) is None:
            return _Failed(Failure.BUDGET)
        return await self._send(
            cred, method, path, parse, params=params, deadline=deadline, timeout=timeout
        )

    async def _send[T](
        self,
        cred: Credential,
        method: str,
        path: str,
        parse: Callable[[bytes], T],
        *,
        params: Mapping[str, str] | None = None,
        content: bytes | None = None,
        headers: Mapping[str, str] | None = None,
        deadline: float | None,
        timeout: float,
    ) -> _Answer[T] | _Failed:
        """Send once and classify. The caller has a slot. Raises only for our own database."""
        started = self._clock.monotonic()
        if deadline is not None:
            timeout = min(timeout, deadline - started)
            if timeout <= 0:
                return _Failed(Failure.BUDGET)
        # As bytes, so an odd character in a key cannot raise an error that quotes the key.
        authorization = b"Bearer " + cred.key.get_secret_value().encode()
        request = self._http.build_request(
            method,
            path,
            params=params,
            content=content,
            headers=[
                (b"Authorization", authorization),
                *((name.encode(), value.encode()) for name, value in (headers or {}).items()),
            ],
            # Opening gets half the time, so a dead host shows as NOT_SENT, not as TIMEOUT.
            timeout=httpx.Timeout(timeout, connect=timeout / 2, pool=timeout / 2),
        )
        reply = await _guard(self._exchange(request, timeout))
        if isinstance(reply, _Answer):
            try:
                return _Answer(reply.status, parse(reply.value))
            except ValueError:  # pydantic's error is one too
                reply = _Failed(Failure.MALFORMED, reply.status)
        if reply.retry_after is not None:
            await self._limiter.cool_down(cred.id, reply.retry_after)
        log_event(
            logger,
            logging.WARNING,
            "tms_call_failed",
            error_type=reply.failure.value,
            status=reply.status,
            duration_ms=round((self._clock.monotonic() - started) * 1000),
        )
        return reply

    async def _exchange(self, request: httpx.Request, timeout: float) -> _Answer[bytes] | _Failed:
        # httpx limits each read. A slow trickle needs a limit on the whole exchange.
        async with time_limit(timeout):
            response = await self._http.send(request, stream=True)
            try:
                status = response.status_code
                if status == 429:
                    wait = parse_retry_after(response.headers.get("Retry-After"), self._clock.now())
                    return _Failed(Failure.THROTTLED, status, retry_after=wait)
                if status in (401, 403):
                    return _Failed(Failure.UNAUTHORIZED, status)
                if status >= 500:
                    return _Failed(Failure.SERVER_ERROR, status)
                if not (200 <= status < 300 or 400 <= status < 500):
                    return _Failed(Failure.MALFORMED, status)
                body = bytearray()
                async for chunk in response.aiter_bytes():
                    body += chunk
                    if len(body) > MAX_REPLY_BYTES:
                        return _Failed(Failure.MALFORMED, status)
            finally:
                await response.aclose()
        if status < 300:
            return _Answer(status, bytes(body))
        # Without an error code this may be a page from the CDN, not a decision by the TMS.
        code = _error_code(bytes(body))
        return _Failed(Failure.REJECTED if code else Failure.MALFORMED, status, code)


async def _guard(exchange: Awaitable[_Answer[bytes] | _Failed]) -> _Answer[bytes] | _Failed:
    """Turn library errors into a name. Their text can quote a URL or a header."""
    try:
        return await exchange
    except (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout):
        return _Failed(Failure.NOT_SENT)
    except (httpx.TimeoutException, TimeoutError):
        return _Failed(Failure.TIMEOUT)
    except httpx.TransportError:
        return _Failed(Failure.DISCONNECTED)
    except httpx.DecodingError:
        return _Failed(Failure.MALFORMED)


def _part(value: str) -> str:
    """One path segment. A dot is encoded too, because httpx resolves ".." by itself."""
    return quote(value, safe="").replace(".", "%2E")


def _error_code(body: bytes) -> str | None:
    try:
        code = json.loads(body)["error"]["code"]
    except (ValueError, LookupError, TypeError, RecursionError):
        return None
    return code if isinstance(code, str) and _ERROR_CODE.fullmatch(code) else None
