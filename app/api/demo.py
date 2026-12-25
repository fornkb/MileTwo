"""Tools that only exist in a visitor's own demo.

Staff are refused everywhere here. Above all they get no customer link, so nobody at the desk
can answer in the name of a real customer.
"""

from typing import Literal, cast
from uuid import UUID

from fastapi import APIRouter, Request
from pydantic import BaseModel

from app.api.chat import chats_of
from app.api.deps import (
    RECIPIENT_CHANGED_TEXT,
    Changer,
    Reader,
    database_trouble,
    services_of,
)
from app.api.errors import ApiError
from app.console.chat import RecipientChanged
from app.console.demo import MAX_CASES, DemoLimit
from app.console.scope import Scope
from app.jobs.silence import fast_forward
from app.worker import LeaderWorker

router = APIRouter(prefix="/api/demo")


class CustomerLink(BaseModel):
    path: str  # holds the key to the chat. It is shown once and cannot be read again


class NewCase(BaseModel):
    reason_code: Literal[
        "CUSTOMER_NOT_REACHABLE",
        "ADDRESS_ISSUE",
        "COD_NOT_READY",
        "FUTURE_DELIVERY_REQUESTED",
        "CUSTOMER_REFUSED",
    ]
    language: Literal["en", "hi", "ta"]


class Preparing(BaseModel):
    preparing: int


class DemoState(BaseModel):
    prepared: int
    pending: int
    retrying: int  # those of the pending ones that failed before and will be tried again
    failed: int
    limit: int


class Moved(BaseModel):
    moved: bool  # false when nothing was waiting


@router.post("/chats/{conversation_id}/link")
async def new_link(conversation_id: UUID, request: Request, scope: Changer) -> CustomerLink:
    """A new link each time. The one before it stops working at once."""
    _demo_only(scope)
    try:
        with database_trouble():
            token = await chats_of(request).new_link(scope, conversation_id)
    except RecipientChanged:
        raise ApiError(409, "recipient_changed", RECIPIENT_CHANGED_TEXT) from None
    if token is None:
        raise _unknown_chat()
    return CustomerLink(path=f"/chat/{token}")


@router.post("/chats/{conversation_id}/skip-wait")
async def skip_wait(conversation_id: UUID, request: Request, scope: Changer) -> Moved:
    """The reminder, or the handover after it, comes now instead of in an hour."""
    _demo_only(scope)
    services = services_of(request)
    with database_trouble():
        if not await chats_of(request).is_own_demo(scope, conversation_id):
            raise _unknown_chat()
        moved = await fast_forward(services.engine, services.clock, conversation_id)
    if moved:
        _wake(request)
    return Moved(moved=moved)


@router.post("/cases", status_code=202)
async def add_case(body: NewCase, request: Request, scope: Changer) -> Preparing:
    _demo_only(scope)
    try:
        with database_trouble():
            status = await services_of(request).demo.add(
                scope.tenant_id, body.reason_code, body.language
            )
    except DemoLimit:
        raise ApiError(
            409, "demo_limit", f"You can have {MAX_CASES} sample parcels at most."
        ) from None
    _wake(request)
    return Preparing(preparing=status.pending)


@router.get("/status")
async def status(request: Request, scope: Reader) -> DemoState:
    _demo_only(scope)
    with database_trouble():
        found = await services_of(request).demo.status(scope.tenant_id)
    return DemoState(
        prepared=found.prepared,
        pending=found.pending,
        retrying=found.retrying,
        failed=found.failed,
        limit=MAX_CASES,
    )


def _demo_only(scope: Scope) -> None:
    if scope.kind != "demo":
        raise ApiError(403, "demo_only", "This works only for sample parcels.")


def _unknown_chat() -> ApiError:
    return ApiError(404, "unknown_chat", "No such chat.")


def _wake(request: Request) -> None:
    worker = cast("LeaderWorker | None", request.app.state.worker)
    if worker is not None:
        worker.wake()
