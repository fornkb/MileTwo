"""What people at the desk may change about their own tenant.

A pause and the AI switch only concern new automation. STOP, the check of writes that are
already on their way and the work of people do not look at them, and nothing here may change
that. Every save touches only the fields that were sent, under a lock on the tenant, so two
people who save at the same time both keep their change.
"""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime
from typing import Annotated, Any, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictInt, model_validator
from sqlalchemy import select, union, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncConnection

from app.console.scope import Scope, visible
from app.core.events import record_event
from app.core.tenants import BrandPolicy, load_brand_policy
from app.db.models import ALL_ACTIONS, ALL_LANGUAGES, BrandSettings, Case, Tenant

MAX_BRANDS = 200

Mode = Literal["autonomous", "paused"]
Tone = Literal["friendly", "formal"]
LanguageCode = Literal["en", "hi", "hi-Latn", "ta"]
ActionCode = Literal["reattempt", "address", "payment_mode", "rto"]
Minutes = Annotated[StrictInt, Field(ge=1, le=1440)]


class UnknownBrand(Exception):
    """None of this tenant's parcels has that brand."""


class NothingLeft(Exception):
    """A brand needs at least one language and one action."""


class BrandPatch(BaseModel):
    """At least one language, because the opener needs one. The defaults are never read.

    `turn_on` and `turn_off` name single entries. A page uses them, because a whole list would
    bring back what somebody else has just taken out.
    """

    model_config = ConfigDict(extra="forbid")

    brand: Annotated[str, Field(min_length=1, max_length=120)]
    tone: Tone = "friendly"
    languages: Annotated[list[LanguageCode], Field(min_length=1, max_length=4)] = ["en"]
    actions: Annotated[list[ActionCode], Field(min_length=1, max_length=4)] = ["reattempt"]
    turn_on: Annotated[list[LanguageCode | ActionCode], Field(max_length=8)] = []
    turn_off: Annotated[list[LanguageCode | ActionCode], Field(max_length=8)] = []


class SettingsPatch(BaseModel):
    """Only fields that were sent count. For the minutes null means the default again."""

    model_config = ConfigDict(extra="forbid")

    mode: Mode = "autonomous"
    ai_enabled: StrictBool = True
    remind_after_minutes: Minutes | None = None
    hand_over_after_minutes: Minutes | None = None
    brands: Annotated[list[BrandPatch], Field(max_length=50)] = []

    @model_validator(mode="after")
    def _each_brand_once(self) -> Self:
        if len({each.brand for each in self.brands}) < len(self.brands):
            raise ValueError("a brand appears twice")
        return self


@dataclass(frozen=True, slots=True)
class TenantSettings:
    source: str
    mode: str
    ai_enabled: bool
    remind_after_minutes: int | None
    hand_over_after_minutes: int | None
    brands: dict[str, BrandPolicy]


async def read_settings(connection: AsyncConnection, scope: Scope) -> TenantSettings:
    tenant = (await connection.execute(select(Tenant).where(visible(scope, Tenant.id)))).one()
    known = union(
        select(Case.brand).where(visible(scope, Case.tenant_id)),
        select(BrandSettings.brand).where(visible(scope, BrandSettings.tenant_id)),
    ).subquery()
    names = (
        await connection.execute(select(known.c.brand).order_by(known.c.brand).limit(MAX_BRANDS))
    ).scalars()
    rows = await connection.execute(
        select(BrandSettings).where(visible(scope, BrandSettings.tenant_id))
    )
    stored = {
        row.brand: BrandPolicy(tuple(row.languages), tuple(row.actions), row.tone) for row in rows
    }
    return TenantSettings(
        source=tenant.source,
        mode=tenant.mode,
        ai_enabled=tenant.ai_enabled,
        remind_after_minutes=tenant.remind_after_minutes,
        hand_over_after_minutes=tenant.hand_over_after_minutes,
        brands={name: stored.get(name, BrandPolicy()) for name in names},
    )


async def change_settings(
    connection: AsyncConnection, scope: Scope, patch: SettingsPatch, now: datetime
) -> None:
    """Each real change leaves one event. Saving the same value again leaves none."""
    tenant = (
        await connection.execute(
            select(Tenant).where(Tenant.id == scope.tenant_id).with_for_update(key_share=True)
        )
    ).one()
    sent = patch.model_dump(include=patch.model_fields_set - {"brands"})
    changed = {name: value for name, value in sent.items() if getattr(tenant, name) != value}
    if changed:
        await connection.execute(
            update(Tenant).where(Tenant.id == scope.tenant_id).values(**changed)
        )
    for name, value in changed.items():
        await _note(connection, scope, now, name, getattr(tenant, name), value)
    for brand in patch.brands:
        await _change_brand(connection, scope, brand, now)


async def _change_brand(
    connection: AsyncConnection, scope: Scope, patch: BrandPatch, now: datetime
) -> None:
    if not await _is_known(connection, scope, patch.brand):
        raise UnknownBrand
    before = await load_brand_policy(connection, scope.tenant_id, patch.brand)
    single = {"turn_on", "turn_off"}
    sent: dict[str, Any] = patch.model_dump(include=patch.model_fields_set - {"brand", *single})
    for name, order in (("languages", ALL_LANGUAGES), ("actions", ALL_ACTIONS)):
        wanted = {*sent.get(name, getattr(before, name)), *patch.turn_on} - {*patch.turn_off}
        # One order, so that the same choice is the same value.
        sent[name] = tuple(each for each in order if each in wanted)
        if not sent[name]:
            raise NothingLeft
    changed = {name: value for name, value in sent.items() if getattr(before, name) != value}
    if not changed:
        return
    whole = {
        "languages": before.languages,
        "actions": before.actions,
        "tone": before.tone,
        **changed,
    }
    columns = {
        name: value if isinstance(value, str) else list(value) for name, value in whole.items()
    }
    await connection.execute(
        insert(BrandSettings)
        .values(tenant_id=scope.tenant_id, brand=patch.brand, updated_at=now, **columns)
        .on_conflict_do_update(
            index_elements=["tenant_id", "brand"],
            set_={"updated_at": now, **{name: columns[name] for name in changed}},
        )
    )
    for name, value in changed.items():
        await _note(connection, scope, now, f"brand_{name}", getattr(before, name), value)


async def _is_known(connection: AsyncConnection, scope: Scope, brand: str) -> bool:
    for table in (BrandSettings, Case):
        found = await connection.scalar(
            select(table.brand)
            .where(table.tenant_id == scope.tenant_id, table.brand == brand)
            .limit(1)
        )
        if found is not None:
            return True
    return False


async def _note(
    connection: AsyncConnection, scope: Scope, now: datetime, field: str, before: Any, after: Any
) -> None:
    """The brand's name is text from the TMS, so the event does not hold it."""
    await record_event(
        connection,
        "settings_changed",
        tenant_id=scope.tenant_id,
        actor=scope.actor,
        at=now,
        kind=field,
        from_state=_code(before),
        to_state=_code(after),
    )


def _code(value: Any) -> str:
    if value is None:
        return "default"
    if isinstance(value, bool):
        return "on" if value else "off"
    if isinstance(value, Iterable) and not isinstance(value, str):
        return ".".join(value)
    return str(value)
