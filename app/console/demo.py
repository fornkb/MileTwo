"""The synthetic parcels of a demo visitor. They are created on the real sandbox."""

from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import Row
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from app.clock import Clock
from app.core.tenants import Tenants
from app.crypto import Keyring
from app.db.lease import LeaseToken
from app.tms.client import TmsClient

DEMO_CASE = "demo_case"  # the kind of the job


async def queue_first_cases(connection: AsyncConnection, tenant_id: UUID, now: datetime) -> None:
    """One parcel for each reason of a failed delivery. The worker creates them."""


class DemoCases:
    def __init__(
        self,
        engine: AsyncEngine,
        client: TmsClient,
        tenants: Tenants,
        keyring: Keyring,
        clock: Clock,
    ) -> None:
        self._engine = engine
        self._client = client
        self._tenants = tenants
        self._keyring = keyring
        self._clock = clock

    async def create(self, job: Row[Any], leader: LeaseToken) -> None:
        raise NotImplementedError
