"""Enter the demo, sign in, leave. The cookie is the only thing that proves who somebody is."""

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime
from ipaddress import ip_address, ip_network
from typing import Annotated, Literal, cast

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, Field, SecretStr, StringConstraints

from app.api.deps import (
    Changer,
    Reader,
    access_of,
    cookie_name,
    database_trouble,
    same_origin,
    services_of,
    signed_in,
    too_many,
    unavailable,
)
from app.api.errors import ApiError
from app.config import Settings
from app.console.access import AccessRefused, SignedIn
from app.console.scope import Scope
from app.worker import LeaderWorker

router = APIRouter(prefix="/api")


class Session(BaseModel):
    kind: Literal["demo", "staff"]
    operator: str
    expires_at: datetime
    csrf_token: str  # send it back as X-CSRF-Token with every change
    mark: str  # changes when somebody else, or a new demo, uses this browser


class StaffLogin(BaseModel):
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=40)]
    code: Annotated[SecretStr, Field(min_length=1, max_length=200)]


@router.post("/demo/session", status_code=201, dependencies=[Depends(same_origin)])
async def enter_demo(request: Request, response: Response) -> Session:
    """A visitor who already has a demo keeps it, so a reload does not create parcels again.

    Only if none of them could be created, this starts them once more.
    """
    try:
        scope = await signed_in(request)
    except ApiError as error:
        if error.status_code != 401:
            raise
    else:
        if scope.kind == "demo":
            with database_trouble():
                if await services_of(request).demo.try_again(scope.tenant_id):
                    _wake(request)
            response.status_code = 200
            return _session(request, scope)
    with database_trouble(), _refusals():
        entered = await access_of(request).enter_demo(_address(request))
    _wake(request)  # the worker creates the first parcels
    return _remember(request, response, entered)


@router.post("/staff/session", status_code=201, dependencies=[Depends(same_origin)])
async def sign_in(body: StaffLogin, request: Request, response: Response) -> Session:
    """Only wrong codes count for the limit, so nobody can lock out the people who know theirs.

    The codes are long and random. That stops guessing, and the limit only saves us work.
    """
    services, access = services_of(request), access_of(request)
    code = body.code.get_secret_value()
    if not access.knows(body.name, code):
        wait = services.staff_attempts.wait_for("staff")
        if wait is not None:
            raise too_many(wait)
    with database_trouble(), _refusals():
        pilot = await services.pilot_tenant()
        entered = await access.sign_in(body.name, code, pilot.id if pilot else None)
    return _remember(request, response, entered)


@router.get("/session")
async def session(request: Request, scope: Reader) -> Session:
    return _session(request, scope)


@router.post("/session/end", status_code=204)
async def leave(request: Request, response: Response, scope: Changer) -> None:
    with database_trouble():
        await access_of(request).leave(scope)
    settings = cast("Settings", request.app.state.settings)
    response.delete_cookie(cookie_name(settings), path="/", secure=settings.is_production)


def _wake(request: Request) -> None:
    worker = cast("LeaderWorker | None", request.app.state.worker)
    if worker is not None:
        worker.wake()


def _address(request: Request) -> str | None:
    """The visitor's address as the host reports it. An IPv6 home has 2^64 of them, so its net."""
    header = cast("Settings", request.app.state.settings).client_ip_header
    given = request.headers.get(header, "") if header else ""
    try:
        address = ip_address(given.strip())
    except ValueError:
        return None
    return str(ip_network((address, 64), strict=False) if address.version == 6 else address)


def _session(request: Request, scope: Scope) -> Session:
    return Session(
        kind=scope.kind,
        operator=scope.operator,
        expires_at=scope.expires_at,
        csrf_token=access_of(request).csrf_token(scope),
        mark=scope.mark,
    )


def _remember(request: Request, response: Response, entered: SignedIn) -> Session:
    settings = cast("Settings", request.app.state.settings)
    now = services_of(request).clock.now()
    response.set_cookie(
        cookie_name(settings),
        entered.token,
        max_age=int((entered.scope.expires_at - now).total_seconds()),
        path="/",
        httponly=True,
        secure=settings.is_production,
        samesite="strict",
    )
    return _session(request, entered.scope)


@contextmanager
def _refusals() -> Iterator[None]:
    try:
        yield
    except AccessRefused as refused:
        if refused.code == "wrong_code":
            raise ApiError(401, "wrong_code", "The name or the code is wrong.") from None
        if refused.code == "demo_full":
            raise ApiError(
                429,
                "demo_full",
                "Many people try it right now. Please try again in a few minutes.",
                headers={"Retry-After": str(int(refused.retry_after or 60))},
            ) from None
        if refused.code == "demo_unavailable":
            raise ApiError(503, "demo_unavailable", "Sample parcels are not set up here.") from None
        raise unavailable(60) from None
