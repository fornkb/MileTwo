"""What the console's routes share: the signed-in person, the CSRF check and honest errors.

`signed_in` is for reads and `changing` for everything that changes something. A route of the
console without one of them is a bug, and tests/test_api_access.py looks for it.
"""

import hmac
import logging
import math
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Annotated, cast
from urllib.parse import urlsplit

from fastapi import Depends, Request
from sqlalchemy.exc import SQLAlchemyError

from app.api.errors import ApiError
from app.config import Settings
from app.console.access import Access
from app.console.scope import Scope
from app.logs import log_event
from app.services import Services

logger = logging.getLogger(__name__)
CSRF_HEADER = "X-CSRF-Token"
RECIPIENT_CHANGED_TEXT = "The recipient of this parcel changed. Check who this is first."


def unavailable(retry_after: float = 5) -> ApiError:
    return ApiError(
        503,
        "try_again",
        "This is not available right now. Please try again.",
        headers={"Retry-After": str(max(1, math.ceil(retry_after)))},
    )


def too_many(retry_after: float) -> ApiError:
    return ApiError(
        429,
        "too_many_requests",
        "Too many requests. Please wait a moment.",
        headers={"Retry-After": str(max(1, math.ceil(retry_after)))},
    )


def demo_used_up() -> ApiError:
    return ApiError(429, "demo_limit", "This demo has reached its limit. Please start a new one.")


def services_of(request: Request) -> Services:
    services = cast("Services | None", request.app.state.services)
    if services is None:
        raise unavailable()
    return services


def access_of(request: Request) -> Access:
    access = services_of(request).access
    if access is None:  # DEMO_SESSION_SECRET is missing
        raise unavailable()
    return access


@contextmanager
def database_trouble() -> Iterator[None]:
    """A database outage is a 503 that says when to come back, never a 500."""
    try:
        yield
    except (SQLAlchemyError, OSError, TimeoutError) as error:
        log_event(logger, logging.WARNING, "database_trouble", error_type=type(error).__name__)
        raise unavailable() from None


def cookie_name(settings: Settings) -> str:
    """The __Host- prefix makes browsers refuse a cookie from another host or without TLS."""
    return "__Host-desk" if settings.is_production else "desk"


async def signed_in(request: Request) -> Scope:
    token = request.cookies.get(cookie_name(cast("Settings", request.app.state.settings)))
    scope = None
    if token:
        with database_trouble():
            scope = await access_of(request).who(token)
    if scope is None:
        raise ApiError(401, "not_signed_in", "Please enter the demo or sign in again.")
    return scope


def same_origin(request: Request) -> None:
    """Browsers always name the origin of a POST. A foreign page cannot fake it."""
    origin = request.headers.get("origin")
    site = request.headers.get("sec-fetch-site")
    foreign = origin is not None and urlsplit(origin).netloc != request.headers.get("host")
    if foreign or site in ("cross-site", "same-site"):
        raise ApiError(403, "wrong_origin", "This request came from another site.")


async def changing(request: Request, scope: Annotated[Scope, Depends(signed_in)]) -> Scope:
    same_origin(request)
    expected = access_of(request).csrf_token(scope)
    given = request.headers.get(CSRF_HEADER, "")
    if not hmac.compare_digest(given.encode(), expected.encode()):
        raise ApiError(403, "csrf", "The page is out of date. Please reload it.")
    wait = services_of(request).desk_calls.wait_for(str(scope.session_id))
    if wait is not None:
        raise too_many(wait)
    return scope


Reader = Annotated[Scope, Depends(signed_in)]
Changer = Annotated[Scope, Depends(changing)]
