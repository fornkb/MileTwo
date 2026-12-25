"""Application factory: wires settings, database, worker, routes and the web page."""

import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from sqlalchemy.exc import OperationalError
from sqlalchemy.ext.asyncio import AsyncEngine
from starlette.exceptions import HTTPException
from starlette.staticfiles import StaticFiles

from app.ai.types import Classifier
from app.api import (
    chat,
    demo,
    desk,
    desk_actions,
    eval_hooks,
    health,
    ops,
    session,
    tms_hook,
)
from app.api.errors import handle_http_error, handle_validation_error
from app.api.middleware import RequestBoundary
from app.api.web import WebApp
from app.clock import Clock, SystemClock
from app.config import Settings
from app.db.engine import create_engine
from app.db.migrate import expected_head, upgrade_to_head
from app.logs import log_event
from app.services import Services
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


def _catch_up(app: FastAPI) -> None:
    worker: LeaderWorker | None = app.state.worker
    if worker is not None:
        worker.wake()


def create_app(
    settings: Settings,
    *,
    clock: Clock | None = None,
    web_dist: Path = WEB_DIST,
    tms_transport: httpx.AsyncBaseTransport | None = None,
    classifier: Classifier | None = None,
) -> FastAPI:
    """Tests inject the clock, the TMS transport and a classifier. A deployment uses none."""

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        url = settings.sqlalchemy_url
        engine: AsyncEngine | None = create_engine(url) if url is not None else None
        services: Services | None = None
        worker: LeaderWorker | None = None
        if engine is not None:
            services = Services.build(
                settings,
                engine,
                app.state.clock,
                transport=tms_transport,
                classifier=classifier,
            )
            pending_migration = settings.migrate_on_start and not await _migrate_before_traffic(
                settings
            )
            worker = LeaderWorker(
                engine,
                app.state.clock,
                ensure_schema=(lambda: _migrate(settings)) if pending_migration else None,
                duties=services.duties() if services is not None else (),
            )
            worker.start()
        app.state.engine = engine
        app.state.services = services
        app.state.worker = worker
        log_event(logger, logging.INFO, "started", revision=settings.revision[:12])
        try:
            yield
        finally:
            if worker is not None:
                await worker.stop()
            if services is not None:
                await services.close()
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
    app.state.services = None
    app.state.worker = None

    app.add_middleware(RequestBoundary, on_first_after_idle=lambda: _catch_up(app))
    app.add_exception_handler(HTTPException, handle_http_error)
    app.add_exception_handler(RequestValidationError, handle_validation_error)
    app.include_router(health.router)
    for console in (session, desk, desk_actions, chat, demo, ops):
        app.include_router(console.router)
    app.include_router(desk_actions.writes)
    if settings.webhook_secret is not None:
        app.include_router(tms_hook.router)
    if settings.eval_hooks_enabled:
        app.include_router(eval_hooks.router)
    app.mount("/assets", StaticFiles(directory=web_dist / "assets", check_dir=False))
    app.mount("/", WebApp(web_dist))
    return app
