"""Whose data a signed-in person may see, and whose they may change.

A scope is only ever built from a stored session, never from anything in a request. Every
query of the console starts from `visible`, so a forgotten filter shows nothing instead of
somebody else's parcels.
"""

from collections.abc import Collection
from dataclasses import dataclass
from datetime import datetime
from hashlib import blake2s
from typing import Literal
from uuid import UUID

from sqlalchemy import ColumnElement, and_, false, or_, select
from sqlalchemy.orm import InstrumentedAttribute

from app.core.tenants import Source
from app.db.models import Tenant

Kind = Literal["demo", "staff"]
type TenantColumn = ColumnElement[UUID] | InstrumentedAttribute[UUID]


@dataclass(frozen=True, slots=True)
class Scope:
    session_id: UUID
    kind: Kind
    operator: str
    tenant_id: UUID  # the only tenant this person may change
    expires_at: datetime

    @property
    def own_source(self) -> Source:
        return Source.DEMO if self.kind == "demo" else Source.PILOT

    @property
    def actor(self) -> str:
        """The same form as current_actor() in app/core/locks.py."""
        return f"operator:{self.operator}"

    @property
    def mark(self) -> str:
        """The same for the same person with the same parcels. A page compares it, because
        another tab of the browser can enter as somebody else at any time."""
        who = f"{self.kind}/{self.tenant_id}/{self.operator}"
        return blake2s(who.encode(), digest_size=8).hexdigest()

    def may_change(self, tenant_id: UUID) -> bool:
        return tenant_id == self.tenant_id


def visible(
    scope: Scope, tenant_id: TenantColumn, sources: Collection[Source] | None = None
) -> ColumnElement[bool]:
    """A condition on the tenant column of any table.

    A visitor sees the own demo and nothing else, whatever `sources` says. Staff see their own
    pilot parcels by default, and demo or judge chats only when they ask for them.
    """
    wanted = {scope.own_source} if sources is None else set(sources)
    if scope.kind == "demo":
        return tenant_id == scope.tenant_id if Source.DEMO in wanted else false()
    others = wanted - {Source.PILOT}
    rules = [tenant_id == scope.tenant_id] if Source.PILOT in wanted else []
    if others:
        rules.append(tenant_id.in_(select(Tenant.id).where(Tenant.source.in_(others))))
    return or_(*rules) if rules else false()


def anywhere(scope: Scope, tenant_id: TenantColumn) -> ColumnElement[bool]:
    """Everything this person may open by its id."""
    return and_(visible(scope, tenant_id, tuple(Source)))
