"""Liveness and readiness are separate on purpose.

/healthz only proves the process can answer, so an uptime ping costs nothing downstream and
a database outage does not make the host restart a healthy process. /readyz is the one that
proves the database, schema and worker.
"""

from typing import cast

from fastapi import APIRouter, Request
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncEngine
from starlette.responses import JSONResponse

from app.config import Settings
from app.db.readiness import check_readiness

router = APIRouter()


class Meta(BaseModel):
    display_name: str
    revision: str


@router.head("/healthz", include_in_schema=False)
@router.get("/healthz")
async def healthz() -> dict[str, str]:
    return {"status": "ok"}


@router.get("/readyz")
async def readyz(request: Request) -> JSONResponse:
    result = await check_readiness(cast("AsyncEngine | None", request.app.state.engine))
    return JSONResponse(
        {
            "status": "ready" if result.ready else "unavailable",
            "checks": {
                "database": result.database,
                "schema": result.schema,
                "worker": result.worker,
            },
        },
        status_code=200 if result.ready else 503,
    )


@router.get("/api/meta")
async def meta(request: Request) -> Meta:
    settings = cast("Settings", request.app.state.settings)
    return Meta(display_name=settings.display_name, revision=settings.revision[:12])
