"""Application factory: wires settings, database, worker, routes and the web page."""

import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from sqlalchemy.exc import OperationalError
from sqlalchemy.ext.asyncio import AsyncEngine
from starlette.exceptions import HTTPException
from starlette.staticfiles import StaticFiles

from app.api import eval_hooks, health
from app.api.errors import handle_http_error, handle_validation_error
from app.api.middleware import RequestBoundary
from app.api.web import WebApp
from app.clock import Clock, SystemClock
from app.config import Settings
from app.db.engine import create_engine
from app.db.migrate import expected_head, upgrade_to_head
from app.logs import log_event
from app.worker import LeaderWorker

logger = logging.getLogger(__name__)
WEB_DIST = Path(__file__).resolve().parent.parent / "web" / "dist"


async def _migrate(settings: Settings) -> None:
    url = settings.sqlalchemy_url
    if url is not None:
        await asyncio.to_thread(upgrade_to_head, url)
        log_event(logger, logging.INFO, "schema_ready", revision=expected_head())


async def _migrate_before_traffic(settings: Settings) -> bool:
    """True when the schema is ready.

    An unreachable database is not fatal: the process stays alive, /readyz reports it and
    the worker keeps retrying. A broken migration is fatal, so a bad deploy stops here.
    """
    try:
        await _migrate(settings)
    except OperationalError as exc:
        log_event(
            logger, logging.WARNING, "database_unreachable_at_start", error_type=type(exc).__name__
        )
        return False
    return True


def create_app(
    settings: Settings, *, clock: Clock | None = None, web_dist: Path = WEB_DIST
) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        url = settings.sqlalchemy_url
        engine: AsyncEngine | None = create_engine(url) if url is not None else None
        worker: LeaderWorker | None = None
        if engine is not None:
            pending_migration = settings.migrate_on_start and not await _migrate_before_traffic(
                settings
            )
            worker = LeaderWorker(
                engine,
                app.state.clock,
                ensure_schema=(lambda: _migrate(settings)) if pending_migration else None,
            )
            worker.start()
        app.state.engine = engine
        app.state.worker = worker
        log_event(logger, logging.INFO, "started", revision=settings.revision[:12])
        try:
            yield
        finally:
            if worker is not None:
                await worker.stop()
            if engine is not None:
                await engine.dispose()
            log_event(logger, logging.INFO, "stopped")

    docs = None if settings.is_production else "/api/docs"
    app = FastAPI(
        title=settings.display_name,
        lifespan=lifespan,
        docs_url=docs,
        redoc_url=None,
        openapi_url=None if settings.is_production else "/api/openapi.json",
        redirect_slashes=False,
    )
    app.state.settings = settings
    app.state.clock = clock or SystemClock()
    app.state.engine = None
    app.state.worker = None

    app.add_middleware(RequestBoundary)
    app.add_exception_handler(HTTPException, handle_http_error)
    app.add_exception_handler(RequestValidationError, handle_validation_error)
    app.include_router(health.router)
    if settings.eval_hooks_enabled:
        app.include_router(eval_hooks.router)
    app.mount("/assets", StaticFiles(directory=web_dist / "assets", check_dir=False))
    app.mount("/", WebApp(web_dist))
    return app
