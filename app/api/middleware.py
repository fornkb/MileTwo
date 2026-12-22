"""Request logging, safe failure and basic headers. Touches no database or network."""

import logging
import time
from uuid import uuid4

from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.api.errors import error_response
from app.logs import log_event

logger = logging.getLogger("app.http")
_QUIET_ROUTES = frozenset({"/healthz", "/readyz"})


def _route_template(scope: Scope) -> str:
    """The declared pattern such as /items/{id}. The real path can hold tokens or secrets."""
    path = getattr(scope.get("route"), "path", None)
    return path if isinstance(path, str) and path else "unmatched"


class RequestBoundary:
    def __init__(self, app: ASGIApp) -> None:
        self._app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self._app(scope, receive, send)
            return

        request_id = uuid4().hex
        started = time.monotonic()
        status: int | None = None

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
            await self._app(scope, receive, send_with_headers)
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
