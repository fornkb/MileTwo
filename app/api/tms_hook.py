"""POST /hooks/tms/{secret}: the TMS says that something is new.

The body is only a hint. We queue a re-read of that parcel and answer at once. The path
holds a secret, so logs show the route pattern only, and a wrong secret looks like any
unknown path. The router exists only when WEBHOOK_SECRET is set.
"""

import hmac
import json
from typing import cast

from fastapi import APIRouter, Request
from sqlalchemy.exc import SQLAlchemyError

from app.api.errors import ApiError
from app.config import Settings
from app.ingest.hints import find_awb
from app.services import Services
from app.worker import LeaderWorker

router = APIRouter()
MAX_BODY_BYTES = 64 * 1024


@router.post("/hooks/tms/{secret}", status_code=202, include_in_schema=False)
async def tms_hook(secret: str, request: Request) -> dict[str, str]:
    expected = cast("Settings", request.app.state.settings).webhook_secret
    if expected is None or not hmac.compare_digest(
        secret.encode(), expected.get_secret_value().encode()
    ):
        raise ApiError(404, "not_found", "Not found.")
    awb = find_awb(await _json_body(request))
    services = cast("Services | None", request.app.state.services)
    if services is None:
        raise ApiError(503, "unavailable", "This is not available right now.")
    try:
        tenant = await services.pilot_tenant()
        if tenant is None:
            raise ApiError(503, "unavailable", "This is not available right now.")
        if awb is None or not await services.hints.accept(tenant.id, awb):
            await services.scanner.check_tail_soon(tenant.id)
    except (SQLAlchemyError, OSError, TimeoutError):
        # Not stored, so ask the sender to try again. The scans would find it anyway.
        raise ApiError(503, "unavailable", "This is not available right now.") from None
    worker = cast("LeaderWorker | None", request.app.state.worker)
    if worker is not None:
        worker.wake()
    return {"status": "accepted"}


async def _json_body(request: Request) -> object:
    body = b""
    async for chunk in request.stream():
        body += chunk
        if len(body) > MAX_BODY_BYTES:
            raise ApiError(413, "too_large", "The request is too large.")
    try:
        return json.loads(body)
    except (ValueError, RecursionError):
        return None
