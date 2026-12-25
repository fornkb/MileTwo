"""What both providers share: one bounded POST, and a short name for every way it can end.

No error, reply or log line carries the key, a body, a URL or the text of a library error.
"""

import json
from asyncio import timeout as time_limit
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from http.cookiejar import CookieJar, DefaultCookiePolicy
from typing import Any, Final, Protocol

import httpx
from pydantic import SecretStr, ValidationError

from app.ai.types import Classified
from app.tms.client import parse_retry_after

MAX_REPLY_BYTES: Final = 100_000
# The answer needs about 80 tokens. The rest is room for the thinking that both models count.
MAX_OUTPUT_TOKENS: Final = 1024


class Outcome(StrEnum):
    """How one request ended, or why there was none. Safe to store and to log."""

    OK = "ok"
    TIMEOUT = "timeout"
    QUOTA = "quota"
    UNAVAILABLE = "unavailable"
    REJECTED = "rejected"  # our key, model or request is not accepted
    BAD_REPLY = "bad_reply"  # not a complete, valid form
    UNSUPPORTED_LANGUAGE = "unsupported_language"
    REFUSED = "refused"  # the provider blocked the content. Nobody else may be asked
    # Not sent at all:
    NOT_CONFIGURED = "not_configured"
    NOT_MASKED = "not_masked"
    OWN_CAP = "own_cap"
    COOLING_DOWN = "cooling_down"
    CIRCUIT_OPEN = "circuit_open"
    BUSY = "busy"
    INTERNAL_ERROR = "internal_error"


@dataclass(frozen=True, slots=True)
class Reply:
    """The end of one request. `result` is set exactly when the outcome is OK."""

    outcome: Outcome
    result: Classified | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None
    retry_after: float | None = None


@dataclass(frozen=True, slots=True)
class Body:
    """A complete reply with status 200."""

    content: bytes = field(repr=False)


class Provider(Protocol):
    @property
    def name(self) -> str: ...

    @property
    def model(self) -> str: ...

    async def ask(self, system: str, user: str, *, seconds: float, now: datetime) -> Reply:
        """Send one request, once. Never raises for anything that the provider does."""
        ...

    async def aclose(self) -> None: ...


def build_http(
    origin: str, *, transport: httpx.AsyncBaseTransport | None = None
) -> httpx.AsyncClient:
    """The origin is fixed in our code or checked by the settings, never taken from a user."""
    return httpx.AsyncClient(
        base_url=origin,
        transport=transport,
        follow_redirects=False,
        trust_env=False,
        cookies=CookieJar(DefaultCookiePolicy(allowed_domains=[])),
        limits=httpx.Limits(max_connections=10, max_keepalive_connections=2),
        headers={"User-Agent": "delivery-recovery", "Accept": "application/json"},
    )


async def post(
    http: httpx.AsyncClient,
    path: str,
    body: Mapping[str, Any],
    *,
    key_header: str,
    key: SecretStr,
    key_prefix: str = "",
    seconds: float,
    now: datetime,
) -> Body | Reply:
    """One attempt. The key goes in the provider's own header, never in the URL."""
    request = http.build_request(
        "POST",
        path,
        content=json.dumps(body).encode(),
        headers=[
            (b"Content-Type", b"application/json"),
            # As bytes, so an odd character in a key cannot raise an error that quotes the key.
            (key_header.encode(), (key_prefix + key.get_secret_value()).encode()),
        ],
        timeout=httpx.Timeout(seconds),
    )
    try:
        # httpx limits each read. A slow trickle needs a limit on the whole exchange.
        async with time_limit(seconds):
            return await _exchange(http, request, now)
    except (httpx.TimeoutException, TimeoutError):
        return Reply(Outcome.TIMEOUT)
    except httpx.DecodingError:
        return Reply(Outcome.BAD_REPLY)
    except httpx.HTTPError:
        return Reply(Outcome.UNAVAILABLE)


async def _exchange(http: httpx.AsyncClient, request: httpx.Request, now: datetime) -> Body | Reply:
    response = await http.send(request, stream=True)
    try:
        status = response.status_code
        if status == httpx.codes.TOO_MANY_REQUESTS:
            wait = parse_retry_after(response.headers.get("Retry-After"), now)
            return Reply(Outcome.QUOTA, retry_after=wait)
        if status != httpx.codes.OK:
            refused_by_them = 400 <= status < 500 and status != httpx.codes.REQUEST_TIMEOUT
            return Reply(Outcome.REJECTED if refused_by_them else Outcome.UNAVAILABLE)
        content = bytearray()
        async for chunk in response.aiter_bytes():
            content += chunk
            if len(content) > MAX_REPLY_BYTES:
                return Reply(Outcome.BAD_REPLY)
        return Body(bytes(content))
    finally:
        await response.aclose()


def read_form(
    text: str, *, input_tokens: int | None = None, output_tokens: int | None = None
) -> Reply:
    """Every field, no other field, only known values. Anything else is not an answer."""
    try:
        result = Classified.model_validate_json(text)
    except ValidationError:
        return Reply(Outcome.BAD_REPLY, None, input_tokens, output_tokens)
    return Reply(Outcome.OK, result, input_tokens, output_tokens)
