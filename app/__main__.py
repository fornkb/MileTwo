"""Entry point: one process, one Uvicorn server, one event loop."""

import asyncio
import sys

import uvicorn

from app.config import ConfigurationRefused, load_settings
from app.logs import configure_logging
from app.main import create_app


def main() -> int:
    try:
        settings = load_settings()
    except ConfigurationRefused as exc:
        print(exc, file=sys.stderr)  # noqa: T201
        return 2
    configure_logging()
    server = uvicorn.Server(
        uvicorn.Config(
            create_app(settings),
            host=settings.host,
            port=settings.port,
            access_log=False,
            log_config=None,
            server_header=False,
            ws="none",  # unused, and the server would log raw WebSocket paths
            timeout_graceful_shutdown=10,
        )
    )
    # psycopg's async driver cannot use the Windows default (proactor) event loop.
    loop_factory = asyncio.SelectorEventLoop if sys.platform == "win32" else None
    asyncio.run(server.serve(), loop_factory=loop_factory)
    return 0 if server.started else 3


if __name__ == "__main__":
    raise SystemExit(main())
