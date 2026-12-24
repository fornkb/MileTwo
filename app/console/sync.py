"""Sync now: one shared, low-priority look at the TMS that people can watch."""

from typing import Any

from sqlalchemy import Row
from sqlalchemy.ext.asyncio import AsyncEngine

from app.clock import Clock
from app.db.lease import LeaseToken
from app.ingest.hints import Hints
from app.ingest.scan import Scanner

DEMO_SYNC = "demo_sync"  # the kind of the job


class Syncs:
    def __init__(self, engine: AsyncEngine, scanner: Scanner, hints: Hints, clock: Clock) -> None:
        self._engine = engine
        self._scanner = scanner
        self._hints = hints
        self._clock = clock

    async def refresh_demo(self, job: Row[Any], leader: LeaseToken) -> None:
        raise NotImplementedError
