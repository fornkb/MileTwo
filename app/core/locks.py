"""The one lock order: contact, then shipment, then conversation, then its writes.

Everything that decides about a parcel starts here. STOP for a person locks that person,
so it cannot race with a booking on another of their parcels.

The locks are FOR NO KEY UPDATE. They exclude each other just the same, but they let other
transactions store rows that point to the parcel, such as events. With plain FOR UPDATE,
such a row waited for a STOP while the STOP waited for it, and Postgres killed one of them.
"""

from typing import Any
from uuid import UUID

from sqlalchemy import Row, or_, select
from sqlalchemy.ext.asyncio import AsyncConnection

from app.db.models import Contact, Conversation, Shipment


async def lock_shipment(
    connection: AsyncConnection, tenant_id: UUID, shipment_id: UUID
) -> Row[Any]:
    wanted = select(Shipment).where(Shipment.tenant_id == tenant_id, Shipment.id == shipment_id)
    before = (await connection.execute(wanted)).one()
    await _lock_contacts(connection, before)
    locked = (await connection.execute(wanted.with_for_update(key_share=True))).one()
    if _subjects(locked) != _subjects(before):
        # A newer failed delivery changed the contact while we waited. Rare, and Postgres
        # breaks the possible deadlock, after which the caller's work is simply retried.
        await _lock_contacts(connection, locked)
    return locked


async def lock_conversation(
    connection: AsyncConnection, tenant_id: UUID, conversation_id: UUID
) -> Row[Any]:
    """Call lock_shipment first."""
    return (
        await connection.execute(
            select(Conversation)
            .where(Conversation.tenant_id == tenant_id, Conversation.id == conversation_id)
            .with_for_update(key_share=True)
        )
    ).one()


def current_actor(conversation: Row[Any]) -> str:
    if conversation.owner == "AI":
        return "ai"
    return f"operator:{conversation.operator_id}"


def _subjects(shipment: Row[Any]) -> tuple[str | None, str | None]:
    return shipment.customer_subject, shipment.phone_subject


async def _lock_contacts(connection: AsyncConnection, shipment: Row[Any]) -> None:
    customer, phone = _subjects(shipment)
    if customer is None and phone is None:
        return
    await connection.execute(
        select(Contact.subject)
        .where(
            Contact.tenant_id == shipment.tenant_id,
            or_(
                (Contact.scope == "customer") & (Contact.subject == customer),
                (Contact.scope == "phone") & (Contact.subject == phone),
            ),
        )
        .order_by(Contact.scope, Contact.subject)
        .with_for_update(key_share=True)
    )
