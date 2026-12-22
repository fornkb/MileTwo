"""The jobs table. A job's effect and its end belong in one transaction."""

from datetime import datetime
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncConnection

from app.db.models import Job


class JobTaken(Exception):
    """The job ended or moved to another worker while we were busy. Roll back."""


async def add_job(
    connection: AsyncConnection,
    kind: str,
    *,
    tenant_id: UUID,
    dedupe_key: str,
    due_at: datetime,
    now: datetime,
    shipment_id: UUID | None = None,
    conversation_id: UUID | None = None,
    payload: dict[str, Any] | None = None,
) -> bool:
    """False when the same job already exists. Payloads hold ids only.

    A job with a shipment_id is cancelled when that shipment is stopped.
    """
    added = await connection.scalar(
        insert(Job)
        .values(
            id=uuid4(),
            tenant_id=tenant_id,
            shipment_id=shipment_id,
            conversation_id=conversation_id,
            kind=kind,
            dedupe_key=dedupe_key,
            payload=payload or {},
            created_at=now,
            due_at=due_at,
            attempts=0,
        )
        .on_conflict_do_nothing(index_elements=["kind", "dedupe_key"])
        .returning(Job.id)
    )
    return added is not None


async def finish_job(
    connection: AsyncConnection,
    job: Any,
    result: str,
    now: datetime,
    *,
    may_repeat: bool = False,
) -> None:
    """`may_repeat` frees the dedupe key, for work such as re-reading a parcel."""
    values: dict[str, Any] = {"done_at": now, "result": result, "lease_expires_at": None}
    if may_repeat:
        values["dedupe_key"] = None
    await _update_owned(connection, job, values)


async def postpone_job(connection: AsyncConnection, job: Any, due_at: datetime) -> None:
    await _update_owned(connection, job, {"due_at": due_at, "lease_expires_at": None})


async def _update_owned(connection: AsyncConnection, job: Any, values: dict[str, Any]) -> None:
    changed = await connection.execute(
        update(Job)
        .where(Job.id == job.id, Job.lease_owner == job.lease_owner, Job.done_at.is_(None))
        .values(**values)
    )
    if changed.rowcount != 1:
        raise JobTaken
