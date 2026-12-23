"""Run due jobs, a bounded number per pass, on the leader only.

After a long sleep many jobs are overdue. Each handler checks its conditions again before
it acts, because a timer that fired proves nothing about the customer's situation now.

A job that keeps failing is never dropped, because its case or chat would then wait for
ever. It is tried once an hour, and an event says that it is stuck. Repeatable work is
different: a newer request for the same work or the next scan replaces it.
"""

import logging
from collections.abc import Awaitable, Callable, Collection, Mapping
from datetime import timedelta
from typing import Any
from uuid import uuid4

from sqlalchemy import Row, case, null, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncEngine

from app.clock import Clock
from app.core.events import record_event
from app.db.engine import short_transaction
from app.db.lease import LeaseLost, LeaseToken, assert_fence
from app.db.models import Job
from app.jobs.store import JobTaken, finish_job, retry_job
from app.logs import log_event

logger = logging.getLogger(__name__)

LEASE = timedelta(seconds=120)
LATE_AFTER = timedelta(minutes=5)
MAX_ATTEMPTS = 12

Handler = Callable[[Row[Any], LeaseToken], Awaitable[None]]
"""Does the work and ends the job with finish_job or postpone_job in its own transaction."""


class JobRunner:
    def __init__(
        self,
        engine: AsyncEngine,
        clock: Clock,
        handlers: Mapping[str, Handler],
        *,
        repeatable: Collection[str] = (),
    ) -> None:
        self._engine = engine
        self._clock = clock
        self._handlers = dict(handlers)
        self._repeatable = frozenset(repeatable)

    async def run_due(self, leader: LeaseToken, *, limit: int = 20) -> int:
        """Returns how many jobs were taken. A full batch means there may be more."""
        jobs = await self._claim(leader, limit)
        for job in jobs:
            try:
                await self._handlers[job.kind](job, leader)
            except LeaseLost:
                raise
            except JobTaken:
                log_event(logger, logging.INFO, "job_taken_over", check=job.kind)
            except Exception as exc:
                log_event(
                    logger,
                    logging.WARNING,
                    "job_failed",
                    check=job.kind,
                    error_type=type(exc).__name__,
                    attempt=job.attempts,
                )
                await self._retry_later(job)
        return len(jobs)

    async def _claim(self, leader: LeaseToken, limit: int) -> list[Row[Any]]:
        now, owner = self._clock.now(), uuid4()
        async with short_transaction(self._engine) as connection:
            await assert_fence(connection, leader)
            due = (
                select(Job.id, Job.dedupe_key)
                .where(
                    Job.done_at.is_(None),
                    Job.due_at <= now,
                    Job.kind.in_(list(self._handlers)),
                    or_(Job.lease_expires_at.is_(None), Job.lease_expires_at <= now),
                )
                .order_by(Job.due_at, Job.id)
                .limit(limit)
                .with_for_update(skip_locked=True)
                .cte("due")
            )
            rows = (
                await connection.execute(
                    update(Job)
                    .where(Job.id == due.c.id)
                    .values(
                        lease_owner=owner,
                        lease_expires_at=now + LEASE,
                        attempts=Job.attempts + 1,
                        # From here on a new request needs its own job, because this one
                        # may already have read the old state.
                        dedupe_key=case(
                            (Job.kind.in_(self._repeatable), null()), else_=Job.dedupe_key
                        ),
                    )
                    .returning(Job, due.c.dedupe_key.label("claimed_key"))
                )
            ).all()
            for job in rows:
                late = now - job.due_at
                if job.attempts == 1 and late > LATE_AFTER:
                    await record_event(
                        connection,
                        "job_late",
                        tenant_id=job.tenant_id,
                        shipment_id=job.shipment_id,
                        conversation_id=job.conversation_id,
                        actor="worker",
                        at=now,
                        kind=job.kind,
                        late_seconds=int(late.total_seconds()),
                    )
                # Stored with the count itself, so a crash during this try cannot skip it.
                if job.attempts == MAX_ATTEMPTS and job.kind not in self._repeatable:
                    await record_event(
                        connection,
                        "job_stuck",
                        tenant_id=job.tenant_id,
                        shipment_id=job.shipment_id,
                        conversation_id=job.conversation_id,
                        actor="worker",
                        at=now,
                        kind=job.kind,
                    )
        return sorted(rows, key=lambda job: job.due_at)

    async def _retry_later(self, job: Row[Any]) -> None:
        now, result = self._clock.now(), "failed"
        if job.attempts < MAX_ATTEMPTS or job.kind not in self._repeatable:
            wait = timedelta(seconds=min(3600, 30 * 2 ** min(job.attempts - 1, 10)))
            try:
                async with short_transaction(self._engine) as connection:
                    await retry_job(connection, job, now + wait)
                return
            except IntegrityError:
                result = "replaced"  # one open job for the same work is enough
        async with short_transaction(self._engine) as connection:
            await finish_job(connection, job, result, now)
