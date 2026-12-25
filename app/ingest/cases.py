"""Store NDR rows as cases. Safe to repeat, and safe from two readers at once.

A second NDR for a parcel we already handle is not trusted by itself. If a chat is open or
a write exists, the new case waits as `awaiting_evidence` until the TMS timeline proves a
newer failed attempt (see evidence.py). Otherwise a late or repeated row could reopen a
parcel that is already booked.
"""

import logging
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import Row, and_, exists, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncConnection

from app.core.events import record_event, record_events
from app.core.locks import lock_shipment
from app.core.tenants import TenantContext
from app.crypto import Keyring, canonical_json, normalize_phone
from app.db.models import (
    BLOCKING_STATES,
    CLOSED_CONVERSATION_STATES,
    Case,
    Contact,
    Conversation,
    Outbox,
    Shipment,
)
from app.ingest.recipient import is_another, suspend_chats
from app.jobs.store import add_job
from app.logs import log_event
from app.safety.masking import mask_remark
from app.safety.suppression import Identity, identify, suppressed_among
from app.tms.types import Action, NdrRow

logger = logging.getLogger(__name__)

FIRST_CONTACT_TARGET = timedelta(minutes=30)
OPENER = "opener"  # the kind of the job


@dataclass(frozen=True, slots=True)
class Imported:
    new: int = 0
    known: int = 0
    worst_lag_seconds: int = 0  # from the failed attempt until we saw it
    late: int = 0  # seen after the first-contact target had already passed
    elsewhere: int = 0  # parcels that another tenant with the same TMS key already handles


async def import_rows(
    connection: AsyncConnection,
    keyring: Keyring,
    tenant: TenantContext,
    rows: Sequence[NdrRow],
    *,
    now: datetime,
    discovered_by: str,
) -> Imported:
    # Sorted, so two readers of overlapping pages lock in the same order.
    unique = {row.ndr_id: row for row in rows}
    ordered = sorted(unique.values(), key=lambda row: (row.awb, row.attempted_at))
    seen = await _known_cases(connection, tenant.id, list(unique))
    fresh = [row for row in ordered if row.ndr_id not in seen]
    for row in ordered:
        old = seen.get(row.ndr_id)
        if old is not None and old.source_digest != _source_digest(keyring, tenant.id, row):
            await _refresh(connection, keyring, tenant, old, row, now)
    if not fresh:
        return Imported(known=len(ordered))

    identities = {
        row.ndr_id: identify(
            keyring, tenant.id, row.customer, phone_is_proof=tenant.spreads_stop_by_phone
        )
        for row in fresh
    }
    await _store_contacts(connection, tenant.id, identities.values(), now)
    shipments, created = await _store_shipments(connection, tenant, fresh, identities, now)
    elsewhere = sum(row.awb not in shipments for row in fresh)
    if elsewhere:
        log_event(logger, logging.INFO, "parcels_of_another_tenant", count=elsewhere)
    fresh = [row for row in fresh if row.awb in shipments]

    first_seen = [row for row in fresh if shipments[row.awb] in created]
    added = await _open_first_cases(
        connection, keyring, tenant, first_seen, shipments, now, discovered_by
    )
    for row in fresh:
        if shipments[row.awb] not in created and await _add_to_known_shipment(
            connection,
            keyring,
            tenant,
            row,
            identities[row.ndr_id],
            shipments[row.awb],
            now,
            discovered_by,
        ):
            added.append(row)
    lags = [max(0, int((now - row.attempted_at).total_seconds())) for row in added]
    return Imported(
        new=len(added),
        known=len(ordered) - len(added) - elsewhere,
        worst_lag_seconds=max(lags, default=0),
        late=sum(lag > FIRST_CONTACT_TARGET.total_seconds() for lag in lags),
        elsewhere=elsewhere,
    )


async def activate_case(
    connection: AsyncConnection,
    tenant: TenantContext,
    shipment: Row[Any],
    case_id: UUID,
    identity: Identity,
    now: datetime,
) -> None:
    """Make this the case we work on. The caller holds lock_shipment."""
    await connection.execute(
        update(Case)
        .where(Case.id == shipment.active_case_id, Case.status == "open")
        .values(status="superseded", updated_at=now)
    )
    await connection.execute(
        update(Case).where(Case.id == case_id).values(status="open", updated_at=now)
    )
    await connection.execute(
        update(Shipment)
        .where(Shipment.id == shipment.id)
        .values(
            active_case_id=case_id,
            customer_subject=identity.customer,
            phone_subject=identity.phone,
            version=Shipment.version + 1,
            updated_at=now,
        )
    )
    await queue_openers(connection, tenant, {shipment.id: case_id}, now)


async def queue_openers(
    connection: AsyncConnection, tenant: TenantContext, cases: dict[UUID, UUID], now: datetime
) -> None:
    """One opener per case, only where the tenant opted in. app/agent/opening.py sends them."""
    if not tenant.openers_enabled or not cases:
        return
    silent = await suppressed_among(connection, list(cases))
    for shipment_id, case_id in cases.items():
        if shipment_id not in silent:
            await add_job(
                connection,
                OPENER,
                tenant_id=tenant.id,
                dedupe_key=str(case_id),
                shipment_id=shipment_id,
                payload={"case_id": str(case_id)},
                due_at=now,
                now=now,
            )


async def _known_cases(
    connection: AsyncConnection, tenant_id: UUID, ndr_ids: list[str]
) -> dict[str, Row[Any]]:
    rows = await connection.execute(
        select(Case.id, Case.ndr_id, Case.shipment_id, Case.source_digest, Case.status).where(
            Case.tenant_id == tenant_id, Case.ndr_id.in_(ndr_ids)
        )
    )
    return {row.ndr_id: row for row in rows}


async def _store_contacts(
    connection: AsyncConnection, tenant_id: UUID, identities: Any, now: datetime
) -> None:
    subjects = {("customer", who.customer) for who in identities if who.customer}
    subjects |= {("phone", who.phone) for who in identities if who.phone}
    if subjects:
        await connection.execute(
            insert(Contact)
            .values(
                [
                    {"tenant_id": tenant_id, "scope": scope, "subject": subject, "created_at": now}
                    for scope, subject in sorted(subjects)
                ]
            )
            .on_conflict_do_nothing()
        )


async def _store_shipments(
    connection: AsyncConnection,
    tenant: TenantContext,
    rows: list[NdrRow],
    identities: dict[str, Identity],
    now: datetime,
) -> tuple[dict[str, UUID], set[UUID]]:
    """Returns this tenant's shipment ids by AWB, and which of them we just created."""
    newest = {row.awb: row for row in rows}  # rows are sorted by attempt time
    created = (
        await connection.execute(
            insert(Shipment)
            .values(
                [
                    {
                        "id": uuid4(),
                        "tenant_id": tenant.id,
                        "credential_id": tenant.credential.id,
                        "awb": awb,
                        "version": 1,
                        "customer_subject": identities[row.ndr_id].customer,
                        "phone_subject": identities[row.ndr_id].phone,
                        "created_at": now,
                        "updated_at": now,
                    }
                    for awb, row in newest.items()
                ]
            )
            .on_conflict_do_nothing()
            .returning(Shipment.id)
        )
    ).scalars()
    created_ids = set(created)
    found = await connection.execute(
        select(Shipment.awb, Shipment.id).where(
            Shipment.tenant_id == tenant.id, Shipment.awb.in_(list(newest))
        )
    )
    return {row.awb: row.id for row in found}, created_ids


async def _open_first_cases(
    connection: AsyncConnection,
    keyring: Keyring,
    tenant: TenantContext,
    rows: list[NdrRow],
    shipments: dict[str, UUID],
    now: datetime,
    discovered_by: str,
) -> list[NdrRow]:
    """Parcels nobody else can know yet, so they are written in bulk."""
    if not rows:
        return []
    newest = {row.awb: row.ndr_id for row in rows}
    values = [
        _case_values(
            keyring,
            tenant.id,
            row,
            shipments[row.awb],
            status="open" if newest[row.awb] == row.ndr_id else "superseded",
            now=now,
            discovered_by=discovered_by,
        )
        for row in rows
    ]
    await connection.execute(insert(Case).values(values))
    active = {value["shipment_id"]: value["id"] for value in values if value["status"] == "open"}
    await connection.execute(
        update(Shipment)
        .where(
            Shipment.id == Case.shipment_id,
            Shipment.id.in_(list(active)),
            Case.id.in_(list(active.values())),
        )
        .values(active_case_id=Case.id)
    )
    await record_events(connection, [_event("case_opened", value, now) for value in values])
    await queue_openers(connection, tenant, active, now)
    return rows


async def _add_to_known_shipment(
    connection: AsyncConnection,
    keyring: Keyring,
    tenant: TenantContext,
    row: NdrRow,
    identity: Identity,
    shipment_id: UUID,
    now: datetime,
    discovered_by: str,
) -> bool:
    shipment = await lock_shipment(connection, tenant.id, shipment_id)
    current = (
        await connection.execute(select(Case).where(Case.id == shipment.active_case_id))
    ).one()
    newer = row.attempted_at > current.attempted_at
    busy = newer and await _in_use(connection, shipment_id)
    values = _case_values(
        keyring,
        tenant.id,
        row,
        shipment_id,
        status="awaiting_evidence" if newer else "superseded",
        now=now,
        discovered_by=discovered_by,
    )
    stored = await connection.scalar(
        insert(Case).values(values).on_conflict_do_nothing().returning(Case.id)
    )
    if stored is None:
        return False  # another reader stored the same NDR first
    await record_events(connection, [_event("case_added", values, now)])
    if busy:
        await add_job(
            connection,
            "verify_failure",
            tenant_id=tenant.id,
            dedupe_key=str(stored),
            shipment_id=None,
            payload={"case_id": str(stored)},
            due_at=now,
            now=now,
        )
    elif newer:
        await activate_case(connection, tenant, shipment, stored, identity, now)
    return True


async def _in_use(connection: AsyncConnection, shipment_id: UUID) -> bool:
    """An open chat, or a write that is not finally over."""
    found = await connection.scalar(
        select(
            exists().where(
                Conversation.shipment_id == shipment_id,
                Conversation.state.not_in(CLOSED_CONVERSATION_STATES),
            )
            | exists().where(
                and_(
                    Outbox.shipment_id == shipment_id,
                    Outbox.action != Action.OPT_OUT,
                    Outbox.state.in_(BLOCKING_STATES),
                    Outbox.guard_released_at.is_(None),
                )
            )
        )
    )
    return bool(found)


async def _refresh(
    connection: AsyncConnection,
    keyring: Keyring,
    tenant: TenantContext,
    old: Row[Any],
    row: NdrRow,
    now: datetime,
) -> None:
    """The TMS changed details of an NDR we have, for example its address or phone."""
    shipment = await lock_shipment(connection, tenant.id, old.shipment_id)
    values = _details(keyring, tenant.id, old.id, row)
    # Read under the lock, because another reader may have stored the same change just now.
    before = (await connection.execute(select(Case).where(Case.id == old.id))).one()
    known = keyring.open_json(before.pii, case_context(old.id))
    await connection.execute(update(Case).where(Case.id == old.id).values(**values, updated_at=now))
    if shipment.active_case_id == old.id:
        identity = identify(
            keyring, tenant.id, row.customer, phone_is_proof=tenant.spreads_stop_by_phone
        )
        await _store_contacts(connection, tenant.id, [identity], now)
        await connection.execute(
            update(Shipment)
            .where(Shipment.id == shipment.id)
            .values(
                customer_subject=identity.customer,
                phone_subject=identity.phone,
                version=Shipment.version + 1,
                updated_at=now,
            )
        )
        # The digest of the phone is stored for every tenant. The identity above is not, because
        # it says whom a STOP silences, and for that a sandbox phone proves nothing.
        if is_another(
            known["customer_id"],
            row.customer.customer_id,
            before.phone_subject,
            values["phone_subject"],
        ):
            await suspend_chats(connection, shipment, now)
    await record_event(
        connection,
        "case_updated",
        tenant_id=tenant.id,
        shipment_id=old.shipment_id,
        case_id=old.id,
        actor="tms",
        at=now,
    )


def _case_values(
    keyring: Keyring,
    tenant_id: UUID,
    row: NdrRow,
    shipment_id: UUID,
    *,
    status: str,
    now: datetime,
    discovered_by: str,
) -> dict[str, Any]:
    case_id = uuid4()
    return {
        "id": case_id,
        "tenant_id": tenant_id,
        "shipment_id": shipment_id,
        "ndr_id": row.ndr_id,
        "attempt_no": row.attempt_no,
        "attempted_at": row.attempted_at,
        "status": status,
        "discovered_by": discovered_by,
        "first_seen_at": now,
        "updated_at": now,
        **_details(keyring, tenant_id, case_id, row),
    }


def _details(keyring: Keyring, tenant_id: UUID, case_id: UUID, row: NdrRow) -> dict[str, Any]:
    phone = normalize_phone(row.customer.phone)
    private = {
        "name": row.customer.name,
        "phone": phone,
        "customer_id": row.customer.customer_id,
        "address": row.address.model_dump(),
        "remark": row.courier_remark,
        "items": row.items,
    }
    return {
        "brand": row.brand,
        "reason_code": row.reason_code,
        "remark_masked": mask_remark(
            row.courier_remark, known=[row.customer.name, row.address.line1]
        ),
        "city": (row.address.city or "")[:120] or None,
        "cod_amount": None if row.cod_amount is None else Decimal(str(row.cod_amount)),
        "payment_mode": row.payment_mode,
        "language": (row.customer.preferred_language or "")[:16] or None,
        "pii": keyring.seal_json(private, case_context(case_id)),
        "phone_subject": keyring.contact_subject(tenant_id, "phone", phone) if phone else None,
        "source_digest": _source_digest(keyring, tenant_id, row),
    }


def case_context(case_id: UUID) -> str:
    return f"cases.pii:{case_id}"


def _source_digest(keyring: Keyring, tenant_id: UUID, row: NdrRow) -> str:
    # The row's own open or closed status changes with our bookings, so it is left out.
    content = canonical_json(row.model_dump(mode="json", exclude={"status"}))
    return keyring.payload_digest(tenant_id, "ndr-row", content)


def _event(event: str, case: dict[str, Any], now: datetime) -> dict[str, Any]:
    return {
        "type": event,
        "tenant_id": case["tenant_id"],
        "shipment_id": case["shipment_id"],
        "case_id": case["id"],
        "actor": "worker",
        "at": now,
        "data": {
            "discovered_by": case["discovered_by"],
            "to_state": case["status"],
            "attempt_no": case["attempt_no"],
        },
    }
