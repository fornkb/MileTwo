"""The masked history. Values are codes, counts and times, never text a person wrote."""

import re
from datetime import datetime
from typing import Any, Final
from uuid import UUID

from sqlalchemy import insert
from sqlalchemy.ext.asyncio import AsyncConnection

from app.db.models import Event

_ALLOWED_DATA: Final = frozenset(
    {
        "action",
        "attempt_no",
        "changed_parts",
        "code",
        "count",
        "digits",
        "discovered_by",
        "dispatches",
        "elapsed_ms",
        "failure",
        "from_state",
        "given",
        "http_status",
        "kind",
        "late_seconds",
        "passes",
        "reason",
        "revision",
        "scope",
        "to_state",
        "turn",
        "verdict",
        "via",
        "wish_day",
        "wish_slot",
    }
)
_CODE = re.compile(r"[A-Za-z0-9_.:\-]{0,64}")


async def record_event(
    connection: AsyncConnection,
    type_: str,
    *,
    tenant_id: UUID,
    actor: str,
    at: datetime,
    shipment_id: UUID | None = None,
    case_id: UUID | None = None,
    conversation_id: UUID | None = None,
    outbox_id: UUID | None = None,
    correlation_id: UUID | None = None,
    **data: str | int | float | None,
) -> None:
    """Write in the same transaction as the change it describes."""
    check_event_data(data)
    await connection.execute(
        insert(Event).values(
            tenant_id=tenant_id,
            shipment_id=shipment_id,
            case_id=case_id,
            conversation_id=conversation_id,
            outbox_id=outbox_id,
            correlation_id=correlation_id,
            actor=actor,
            type=type_,
            data=data,
            at=at,
        )
    )


async def record_events(connection: AsyncConnection, rows: list[dict[str, Any]]) -> None:
    """Many at once, for imports. Each row holds the columns of Event."""
    for row in rows:
        check_event_data(row["data"])
    if rows:
        await connection.execute(insert(Event).values(rows))


def check_event_data(data: dict[str, Any]) -> None:
    unknown = data.keys() - _ALLOWED_DATA
    if unknown:
        raise ValueError(f"event data not on the allowlist: {sorted(unknown)}")
    for name, value in data.items():
        if isinstance(value, str) and not _CODE.fullmatch(value):
            raise ValueError(f"event data {name} must be a short code")
