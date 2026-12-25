"""Request logging, a size limit, safe failure and basic headers. No database or network."""

import logging
import time
from collections.abc import Callable
from uuid import uuid4

from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.api.errors import ApiError, error_response
from app.logs import log_event

logger = logging.getLogger("app.http")
_QUIET_ROUTES = frozenset({"/healthz", "/readyz"})
_IDLE_SECONDS = 300.0
MAX_BODY_BYTES = 64 * 1024


def _route_template(scope: Scope) -> str:
    """The declared pattern such as /items/{id}. The real path can hold tokens or secrets."""
    path = getattr(scope.get("route"), "path", None)
    return path if isinstance(path, str) and path else "unmatched"


class RequestBoundary:
    """`on_first_after_idle` runs when real traffic returns after a quiet time.

    The host may have been asleep. Health checks do not count, and the callback only sets a
    signal, so the waiting request is not slowed down.
    """

    def __init__(self, app: ASGIApp, on_first_after_idle: Callable[[], None]) -> None:
        self._app = app
        self._on_first_after_idle = on_first_after_idle
        self._last_request = time.time()

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self._app(scope, receive, send)
            return

        if scope["path"] not in _QUIET_ROUTES:
            # Wall time, because a monotonic clock can stand still while the host sleeps.
            now = time.time()
            if now - self._last_request > _IDLE_SECONDS:
                self._on_first_after_idle()
            self._last_request = now
        request_id = uuid4().hex
        started = time.monotonic()
        status: int | None = None
        received = 0

        async def receive_limited() -> Message:
            """Raises inside the route that reads the body, so nothing larger is ever held."""
            nonlocal received
            message = await receive()
            received += len(message.get("body", b""))
            if received > MAX_BODY_BYTES:
                raise ApiError(413, "too_large", "The request is too large.")
            return message

        async def send_with_headers(message: Message) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
                headers = MutableHeaders(scope=message)
                headers["X-Request-ID"] = request_id
                headers["X-Content-Type-Options"] = "nosniff"
                headers["Referrer-Policy"] = "no-referrer"
                headers.setdefault("Cache-Control", "no-store")
            await send(message)

        try:
            await self._app(scope, receive_limited, send_with_headers)
        except Exception as exc:
            # Logged without its message, and not re-raised, so the server cannot print it.
            logger.error(
                "request_failed",
                exc_info=exc,
                extra={"safe_fields": {"request_id": request_id, "route": _route_template(scope)}},
            )
            if status is None:
                await error_response(500)(scope, receive, send_with_headers)
        finally:
            route = _route_template(scope)
            if route not in _QUIET_ROUTES or (status or 500) >= 500:
                log_event(
                    logger,
                    logging.INFO,
                    "request",
                    request_id=request_id,
                    method=scope["method"],
                    route=route,
                    status=status,
                    duration_ms=round((time.monotonic() - started) * 1000, 1),
                )
