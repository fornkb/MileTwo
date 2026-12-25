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


async def finish_job(connection: AsyncConnection, job: Any, result: str, now: datetime) -> None:
    values = {"done_at": now, "result": result, "lease_expires_at": None}
    await _update_owned(connection, job, values)


async def postpone_job(
    connection: AsyncConnection,
    job: Any,
    due_at: datetime,
    *,
    payload: dict[str, Any] | None = None,
    failures: int = 0,
) -> None:
    """It is too early. The handler did its work, so earlier failures no longer count.

    A handler that could not even begin keeps them: `failures` are the ones before this try.
    """
    values: dict[str, Any] = {"due_at": due_at, "lease_expires_at": None, "attempts": failures}
    if payload is not None:
        values["payload"] = payload
    await _update_owned(connection, job, values)


async def retry_job(connection: AsyncConnection, job: Any, due_at: datetime) -> None:
    """The handler failed. `attempts` keeps counting.

    The job takes back the key it had when it was claimed. IntegrityError means that the
    same work was requested again meanwhile.
    """
    values = {"due_at": due_at, "lease_expires_at": None, "dedupe_key": job.claimed_key}
    await _update_owned(connection, job, values)


async def _update_owned(connection: AsyncConnection, job: Any, values: dict[str, Any]) -> None:
    changed = await connection.execute(
        update(Job)
        .where(Job.id == job.id, Job.lease_owner == job.lease_owner, Job.done_at.is_(None))
        .values(**values)
    )
    if changed.rowcount != 1:
        raise JobTaken
