"""Numbers, settings, test reports and Sync now."""

import math
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Annotated, Any, cast
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel

from app.api.deps import Changer, Reader, database_trouble, services_of
from app.api.errors import ApiError
from app.clock import ist_date, to_ist
from app.console.costs import CostDetail, cost_metric, price, read_usage
from app.console.metrics import (
    Metrics,
    PlaceCount,
    TooManyParcels,
    never_allowed,
    read_parcels,
    read_places,
    summarize,
)
from app.console.reports import LATEST_REPORT, TestReport, latest_report
from app.console.scope import Scope
from app.console.settings import (
    ActionCode,
    LanguageCode,
    Mode,
    NothingLeft,
    SettingsPatch,
    Tone,
    UnknownBrand,
    change_settings,
    read_settings,
)
from app.console.sync import SyncCooldown, SyncView
from app.core.tenants import BrandPolicy, Source
from app.db.engine import short_transaction
from app.db.models import ALL_ACTIONS, ALL_LANGUAGES
from app.jobs.quiet import QuietHours
from app.services import Services
from app.worker import LeaderWorker

router = APIRouter(prefix="/api")

DEFAULT_DAYS = 7
MAX_DAYS = 92
Day = Annotated[date | None, Query(ge=date(2000, 1, 1), le=date(2100, 1, 1))]


# --- Numbers


class MetricsReply(BaseModel):
    from_day: date
    to_day: date
    timezone: str = "Asia/Kolkata"
    sources: list[Source]
    generated_at: datetime
    metrics: Metrics
    places: list[PlaceCount]
    cost_detail: CostDetail


@router.get("/desk/metrics")
async def metrics(
    request: Request,
    scope: Reader,
    from_day: Annotated[Day, Query(alias="from")] = None,
    to_day: Annotated[Day, Query(alias="to")] = None,
    source: Annotated[list[Source] | None, Query(max_length=3)] = None,
) -> MetricsReply:
    services = services_of(request)
    now = services.clock.now()
    last = to_day or ist_date(now)
    first = from_day or last - timedelta(days=DEFAULT_DAYS - 1)
    if first > last or (last - first).days >= MAX_DAYS:
        raise ApiError(422, "bad_range", f"Please choose a range of 1 to {MAX_DAYS} days.")
    sources = [each for each in Source if each in source] if source else [scope.own_source]
    try:
        with database_trouble():
            async with short_transaction(services.engine, timeout_ms=10_000) as connection:
                parcels = await read_parcels(connection, scope, sources, first, last)
                suppressed = await never_allowed(connection, parcels)
                places = await read_places(connection, services.keyring, parcels)
                usage = await read_usage(connection, parcels)
    except TooManyParcels:
        raise ApiError(422, "range_too_big", "Please choose a shorter range.") from None
    quiet = QuietHours.parse(services.settings.quiet_hours)
    detail = price(parcels, usage, services.settings.cost_assumptions)
    cost = cost_metric(detail)
    return MetricsReply(
        from_day=first,
        to_day=last,
        sources=sources,
        generated_at=to_ist(now),
        metrics=summarize(parcels, now, quiet=quiet, suppressed=suppressed, cost=cost),
        places=places,
        cost_detail=detail,
    )


# --- Settings


class Delay(BaseModel):
    value: int | None  # null: the default
    default: int


class AiUse(BaseModel):
    enabled: bool  # the switch of this tenant
    allowed_here: bool  # the server has AI at all
    in_use: bool


class QuietView(BaseModel):
    """Read-only. The server's environment sets it."""

    window: str | None
    timezone: str = "Asia/Kolkata"
    applies: bool  # demo messages do not wait
    quiet_now: bool


class BrandView(BaseModel):
    brand: str
    tone: Tone
    languages: list[LanguageCode]
    actions: list[ActionCode]
    is_default: bool


class SettingsReply(BaseModel):
    source: Source
    mode: Mode
    ai: AiUse
    remind_after_minutes: Delay
    hand_over_after_minutes: Delay
    quiet_hours: QuietView
    brands: list[BrandView]
    all_languages: list[LanguageCode]
    all_actions: list[ActionCode]
    notes: list[str]


_NOTES = [
    "A pause stops new automatic messages and bookings. An opt-out, the check of changes that "
    "are already on their way and the work of people go on.",
    "Test conversations always run automatically. Nothing here changes them.",
]


@router.get("/desk/settings")
async def settings(request: Request, scope: Reader) -> SettingsReply:
    return await _settings(services_of(request), scope, None)


@router.patch("/desk/settings")
async def change(body: SettingsPatch, request: Request, scope: Changer) -> SettingsReply:
    try:
        return await _settings(services_of(request), scope, body)
    except UnknownBrand:
        raise ApiError(422, "unknown_brand", "None of your parcels has this brand.") from None
    except NothingLeft:
        raise ApiError(
            422, "nothing_left", "A brand needs at least one language and one choice for customers."
        ) from None


async def _settings(services: Services, scope: Scope, patch: SettingsPatch | None) -> SettingsReply:
    now, environment = services.clock.now(), services.settings
    with database_trouble():
        async with short_transaction(services.engine) as connection:
            if patch is not None:
                await change_settings(connection, scope, patch, now)
            stored = await read_settings(connection, scope)
    allowed = services.classifier is not None
    quiet = QuietHours.parse(environment.quiet_hours)
    applies = quiet is not None and stored.source == Source.PILOT
    values: dict[str, Any] = {
        "source": stored.source,
        "mode": stored.mode,
        "ai": AiUse(
            enabled=stored.ai_enabled, allowed_here=allowed, in_use=allowed and stored.ai_enabled
        ),
        "remind_after_minutes": Delay(
            value=stored.remind_after_minutes, default=environment.reminder_after_minutes
        ),
        "hand_over_after_minutes": Delay(
            value=stored.hand_over_after_minutes, default=environment.handover_after_minutes
        ),
        "quiet_hours": QuietView(
            window=None if quiet is None else environment.quiet_hours,
            applies=applies,
            quiet_now=applies and quiet is not None and quiet.ends_after(now) is not None,
        ),
        "brands": [
            {
                "brand": name,
                "tone": policy.tone,
                "languages": policy.languages,
                "actions": policy.actions,
                "is_default": policy == BrandPolicy(),
            }
            for name, policy in stored.brands.items()
        ],
        "all_languages": ALL_LANGUAGES,
        "all_actions": ALL_ACTIONS,
        "notes": _NOTES,
    }
    return SettingsReply.model_validate(values)


# --- Sync now


class SyncReply(BaseModel):
    job_id: UUID | None  # null: nobody has pressed yet
    state: str
    done: int
    total: int | None
    failed: int
    requested_at: datetime | None
    last_success_at: datetime | None
    cooldown_seconds: int | None
    retryable: bool


@router.post("/ops/sync", status_code=202)
async def start_sync(request: Request, scope: Changer) -> SyncReply:
    try:
        with database_trouble():
            view = await services_of(request).syncs.press(scope)
    except SyncCooldown as cooldown:
        raise ApiError(
            429,
            "sync_cooldown",
            "This was refreshed a moment ago. Please wait a little.",
            headers={"Retry-After": str(max(1, math.ceil(cooldown.seconds)))},
        ) from None
    worker = cast("LeaderWorker | None", request.app.state.worker)
    if worker is not None:
        worker.wake()
    return _sync(view)


@router.get("/ops/sync")
async def latest_sync(request: Request, scope: Reader) -> SyncReply:
    with database_trouble():
        return _sync(await services_of(request).syncs.latest(scope))


@router.get("/ops/sync/{job_id}")
async def one_sync(job_id: UUID, request: Request, scope: Reader) -> SyncReply:
    with database_trouble():
        view = await services_of(request).syncs.find(scope, job_id)
    if view is None:
        raise ApiError(404, "not_found", "There is no such refresh.")
    return _sync(view)


def _sync(view: SyncView) -> SyncReply:
    return SyncReply(
        job_id=view.job_id,
        state=view.state,
        done=view.done,
        total=view.total,
        failed=view.failed,
        requested_at=to_ist(view.requested_at) if view.requested_at else None,
        last_success_at=to_ist(view.last_success_at) if view.last_success_at else None,
        cooldown_seconds=math.ceil(view.cooldown_seconds) or None,
        retryable=view.retryable,
    )


# --- Test reports


def report_path() -> Path:
    """Tests replace this dependency."""
    return LATEST_REPORT


@router.get("/desk/tests")
async def tests(_scope: Reader, path: Annotated[Path, Depends(report_path)]) -> TestReport:
    return await latest_report(path)
