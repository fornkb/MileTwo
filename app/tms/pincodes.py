"""Does the courier deliver to this pincode? Answers are reused for 24 hours per tenant.

Only a real yes or no from the TMS is stored. A failed lookup raises, so a TMS problem can
never turn into "we do not deliver there".
"""

import re
from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncEngine

from app.clock import Clock
from app.core.tenants import TenantContext
from app.crypto import Keyring
from app.db.engine import short_transaction
from app.db.models import PincodeCheck
from app.tms.client import TmsClient
from app.tms.types import Lane

KEEP = timedelta(hours=24)
_PINCODE = re.compile(r"[1-9][0-9]{5}", re.ASCII)


class Pincodes:
    def __init__(
        self, engine: AsyncEngine, client: TmsClient, keyring: Keyring, clock: Clock
    ) -> None:
        self._engine = engine
        self._client = client
        self._keyring = keyring
        self._clock = clock

    async def serviceable(
        self,
        tenant: TenantContext,
        pincode: str,
        *,
        lane: Lane = Lane.INTERACTIVE,
        deadline: float | None = None,
        within: timedelta = KEEP,
    ) -> bool:
        """Raises TmsReadFailed when we could not find out. `within`: how old an answer may be."""
        if not _PINCODE.fullmatch(pincode):
            return False
        digest = self._keyring.payload_digest(tenant.id, "pincode", pincode.encode())
        async with short_transaction(self._engine) as connection:
            known = await connection.scalar(
                select(PincodeCheck.serviceable).where(
                    PincodeCheck.tenant_id == tenant.id,
                    PincodeCheck.pin_digest == digest,
                    PincodeCheck.checked_at > self._clock.now() - within,
                )
            )
        if known is not None:
            return bool(known)
        view = await self._client.pincode(tenant.credential, pincode, lane=lane, deadline=deadline)
        values = {"serviceable": view.valid and view.serviceable, "checked_at": self._clock.now()}
        async with short_transaction(self._engine) as connection:
            await connection.execute(
                insert(PincodeCheck)
                .values(tenant_id=tenant.id, pin_digest=digest, **values)
                .on_conflict_do_update(index_elements=["tenant_id", "pin_digest"], set_=values)
            )
        return values["serviceable"] is True
