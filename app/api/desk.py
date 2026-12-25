"""The desk's reads: the queue, one case and what changed. None of them calls the TMS."""

from datetime import datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query, Request
from pydantic import BaseModel, StringConstraints
from sqlalchemy import ColumnElement, or_, select
from sqlalchemy.ext.asyncio import AsyncConnection

from app.api.deps import Reader, database_trouble, services_of
from app.api.errors import ApiError
from app.clock import to_ist
from app.console.case import CaseNotFound, CaseView, read_case
from app.console.changes import BadCursor, Changes, Cursor, changes_after, current_cursor
from app.console.queue import (
    Facets,
    Filters,
    Owner,
    Queue,
    Tab,
    read_facets,
    read_queue,
)
from app.console.scope import Scope, anywhere, visible
from app.core.tenants import Source
from app.db.engine import short_transaction
from app.db.models import Case, Conversation, Event, Shipment

router = APIRouter(prefix="/api/desk")

Word = Annotated[str, StringConstraints(min_length=1, max_length=120)]
# Visible ASCII without spaces. LIKE wildcards are allowed here and escaped in the query.
AwbPart = Annotated[str, StringConstraints(pattern=r"^[!-~]{1,64}$")]


class Change(BaseModel):
    cursor: str  # everything up to and including this change
    at: datetime
    type: str
    case_id: UUID | None
    conversation_id: UUID | None
    awb: str | None


class ChangeFeed(BaseModel):
    cursor: str  # ask again with this one
    more: bool  # ask again at once
    mark: str  # whose feed it is, see Session
    changes: list[Change]


@router.get("/cases")
async def cases(
    request: Request,
    scope: Reader,
    tab: Tab = "needs_human",
    state: Word | None = None,
    reason: Word | None = None,
    brand: Word | None = None,
    city: Word | None = None,
    language: Word | None = None,
    owner: Owner | None = None,
    awb: AwbPart | None = None,
    needs_slot: bool = False,
    attempt_disputed: bool = False,
    second_attempt: bool = False,
    source: Annotated[list[Source] | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0, le=100_000)] = 0,
) -> Queue:
    services = services_of(request)
    filters = Filters(
        state=state,
        reason=reason,
        brand=brand,
        city=city,
        language=language,
        owner=owner,
        awb=awb,
        needs_slot=needs_slot,
        attempt_disputed=attempt_disputed,
        second_attempt=second_attempt,
        # A visitor has only the own demo, so there is nothing to choose.
        sources=None if scope.kind == "demo" else source,
    )
    with database_trouble():
        async with short_transaction(services.engine) as connection:
            return await read_queue(
                connection,
                services.keyring,
                scope,
                filters,
                tab,
                limit=limit,
                offset=offset,
                now=services.clock.now(),
            )


@router.get("/facets")
async def facets(
    request: Request,
    scope: Reader,
    source: Annotated[list[Source] | None, Query()] = None,
) -> Facets:
    """The brands and cities in this person's queue."""
    with database_trouble():
        async with short_transaction(services_of(request).engine) as connection:
            return await read_facets(connection, scope, None if scope.kind == "demo" else source)


@router.get("/cases/{case_id}")
async def one_case(case_id: UUID, request: Request, scope: Reader) -> CaseView:
    services = services_of(request)
    with database_trouble():
        async with short_transaction(services.engine) as connection:
            try:
                return await read_case(
                    connection, services.keyring, scope, case_id, now=services.clock.now()
                )
            except CaseNotFound:
                raise _not_found() from None


@router.get("/changes")
async def changes(
    request: Request,
    scope: Reader,
    after: Annotated[str | None, Query(max_length=64)] = None,
    case_id: UUID | None = None,
    source: Annotated[list[Source] | None, Query()] = None,
) -> ChangeFeed:
    """What happened after a cursor, for any way of updating a screen.

    Without `after` it only says where the feed stands now. `source` works like in the queue.
    With `case_id` it is not needed, because that case was opened by its id.
    """
    try:
        cursor = None if after is None else Cursor.parse(after)
    except BadCursor:
        raise _bad_cursor() from None
    with database_trouble():
        async with short_transaction(services_of(request).engine) as connection:
            if case_id is not None:
                where = await _of_case(connection, scope, case_id)
            else:
                chosen = None if scope.kind == "demo" else source
                where = visible(scope, Event.tenant_id, chosen)
            if cursor is None:
                now = await current_cursor(connection)
                return ChangeFeed(cursor=str(now), more=False, mark=scope.mark, changes=[])
            try:
                found = await changes_after(connection, cursor, where)
            except BadCursor:
                raise _bad_cursor() from None
            return ChangeFeed(
                cursor=str(found.cursor),
                more=found.more,
                mark=scope.mark,
                changes=await _safe_changes(connection, found),
            )


def _bad_cursor() -> ApiError:
    return ApiError(422, "bad_cursor", "This cursor is not valid. Reload the page.")


async def _of_case(connection: AsyncConnection, scope: Scope, case_id: UUID) -> ColumnElement[bool]:
    known = await connection.scalar(
        select(Case.id).where(Case.id == case_id, anywhere(scope, Case.tenant_id))
    )
    if known is None:
        raise _not_found()
    # Some events name only the chat.
    chats = select(Conversation.id).where(Conversation.case_id == case_id)
    of_case = or_(Event.case_id == case_id, Event.conversation_id.in_(chats))
    return anywhere(scope, Event.tenant_id) & of_case


async def _safe_changes(connection: AsyncConnection, found: Changes) -> list[Change]:
    """Ids, a type and a time. The caller has already limited the events to its own scope."""
    shipments = {event.shipment_id for event in found.events if event.shipment_id}
    chats = {event.conversation_id for event in found.events if event.conversation_id}
    awbs = await connection.execute(
        select(Shipment.id, Shipment.awb).where(Shipment.id.in_(shipments))
    )
    cases_of = await connection.execute(
        select(Conversation.id, Conversation.case_id).where(Conversation.id.in_(chats))
    )
    awb = {row.id: row.awb for row in awbs}
    case_of = {row.id: row.case_id for row in cases_of}
    return [
        Change(
            cursor=str(Cursor(event.tx, event.id)),
            at=to_ist(event.at),
            type=event.type,
            case_id=event.case_id or case_of.get(event.conversation_id),
            conversation_id=event.conversation_id,
            awb=awb.get(event.shipment_id),
        )
        for event in found.events
    ]


def _not_found() -> ApiError:
    return ApiError(404, "not_found", "Not found.")
