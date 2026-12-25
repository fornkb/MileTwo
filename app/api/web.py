"""Serves the built web app. Machine paths always answer JSON, never the HTML page."""

from pathlib import Path

from starlette.responses import FileResponse, Response
from starlette.types import Receive, Scope, Send

from app.api.errors import error_response

# The browser itself refuses every request to another server, and no other page can frame ours.
# Data addresses are only the paper texture in our own styles and the empty icon.
_ONLY_US = "; ".join(
    (
        "default-src 'self'",
        "img-src 'self' data:",
        "object-src 'none'",
        "base-uri 'none'",
        "form-action 'self'",
        "frame-ancestors 'none'",
    )
)
_MACHINE_PATHS = frozenset({"api", "assets", "healthz", "hooks", "readyz", "webhooks"})


class WebApp:
    """Fallback mounted last. No part of the request path is ever used to open a file."""

    def __init__(self, dist: Path) -> None:
        self._index = dist / "index.html"

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        await self._respond(scope)(scope, receive, send)

    def _respond(self, scope: Scope) -> Response:
        segments = [part for part in str(scope["path"]).split("/") if part]
        if segments and (segments[0].lower() in _MACHINE_PATHS or "." in segments[-1]):
            return error_response(404)
        if scope["method"] not in ("GET", "HEAD"):
            return error_response(405, headers={"Allow": "GET, HEAD"})
        if not self._index.is_file():
            return error_response(503, "web_not_built", "The web page has not been built.")
        headers = {"Cache-Control": "no-cache", "Content-Security-Policy": _ONLY_US}
        return FileResponse(self._index, headers=headers)
