"""Small reads and writes that every part of a chat shares. Callers hold the locks."""

import json
from datetime import date, datetime
from typing import Any, NotRequired, TypedDict
from uuid import UUID, uuid4

from sqlalchemy import Row, insert, select, update
from sqlalchemy.ext.asyncio import AsyncConnection

from app.agent.states import State
from app.agent.steps import Draft
from app.agent.wording import Said
from app.core.events import record_event
from app.core.locks import lock_conversation
from app.core.messages import add_message, message_context
from app.core.rules import AddressChange, Payload, Slot, parse_payload
from app.core.tenants import EVAL_LIFETIME, Source
from app.crypto import Keyring
from app.db.models import Case, Conversation, Outbox
from app.ingest.cases import case_context
from app.outbox.enqueue import FINAL_ACTIONS
from app.tms.types import Action


async def speak(
    connection: AsyncConnection,
    keyring: Keyring,
    chat: Row[Any],
    kind: str,
    template: str,
    said: Said,
    now: datetime,
    *,
    delivery_state: str = "delivered",
) -> UUID:
    return await add_message(
        connection,
        keyring,
        chat,
        sender="ai",
        kind=kind,
        template=template,
        text=said.text,
        display_text=said.shown,
        english=said.english,
        delivery_state=delivery_state,
        now=now,
    )


class OfferDetails(TypedDict):
    correlation_id: UUID
    changed_parts: NotRequired[str]


async def offer_details(
    connection: AsyncConnection,
    keyring: Keyring,
    chat: Row[Any],
    proposal_id: UUID,
    payload: Payload,
) -> OfferDetails:
    """Compare under the shipment lock, before a later sync can replace the address."""
    if not isinstance(payload, AddressChange):
        return {"correlation_id": proposal_id}
    sealed = await connection.scalar(
        select(Case.pii).where(Case.id == chat.case_id, Case.tenant_id == chat.tenant_id)
    )
    if sealed is None:
        raise LookupError("Missing case for address proposal")
    before = keyring.open_json(sealed, case_context(chat.case_id))["address"]
    # Only fixed field names may enter the event. Several offers can share a turn.
    changed = [
        part
        for part in ("line1", "landmark", "city", "pincode")
        if getattr(payload, part).strip() != (before.get(part) or "").strip()
    ]
    return {"correlation_id": proposal_id, "changed_parts": ".".join(changed)}


async def note(
    connection: AsyncConnection,
    event: str,
    chat: Row[Any],
    now: datetime,
    *,
    actor: str = "ai",
    **data: Any,
) -> None:
    await record_event(
        connection,
        event,
        tenant_id=chat.tenant_id,
        shipment_id=chat.shipment_id,
        case_id=chat.case_id,
        conversation_id=chat.id,
        actor=actor,
        at=now,
        turn=chat.turns,
        **data,
    )


async def insert_chat(
    connection: AsyncConnection,
    case: Row[Any],
    now: datetime,
    *,
    source: str,
    state: State,
    language: str | None,
    **values: Any,
) -> Row[Any]:
    """A new chat about this failed delivery. The caller holds lock_shipment."""
    conversation_id = uuid4()
    await connection.execute(
        insert(Conversation).values(
            id=conversation_id,
            tenant_id=case.tenant_id,
            shipment_id=case.shipment_id,
            case_id=case.id,
            source=source,
            state=state,
            owner="AI",
            version=1,
            turns=0,
            unclear_turns=0,
            redirects=0,
            language=language,
            created_at=now,
            updated_at=now,
            expires_at=chat_expiry(source, now),
            **values,
        )
    )
    return await lock_conversation(connection, case.tenant_id, conversation_id)


def chat_expiry(source: str, now: datetime) -> datetime | None:
    """A judge's chat ends by itself. Newer chats keep the tenant alive, but not the old ones."""
    return now + EVAL_LIFETIME if source == Source.EVAL else None


async def remember(
    connection: AsyncConnection, chat: Row[Any], now: datetime, **values: Any
) -> None:
    """What the next turn has to know. The reason and the unclear count end with each answer."""
    cleared = {"unresolved_reason": None, "unclear_turns": 0}
    await connection.execute(
        update(Conversation)
        .where(Conversation.id == chat.id)
        .values(**{**cleared, **values}, version=Conversation.version + 1, updated_at=now)
    )


def read_message(keyring: Keyring, message: Row[Any]) -> str:
    return keyring.open(message.body, message_context(message.id)).decode()


def request_digest(keyring: Keyring, tenant_id: UUID, *parts: str | None) -> str:
    """What a client id stands for, so that nobody can use the id again for something else."""
    return keyring.payload_digest(tenant_id, "message_request", json.dumps(parts).encode())


def is_same_request(
    keyring: Keyring, stored: Row[Any], digest: str | None, text: str | None
) -> bool:
    """A message from before we stored digests is compared by its text, if we have one."""
    if stored.request_digest is not None:
        return bool(stored.request_digest == digest)
    return text is None or one_line(read_message(keyring, stored)) == one_line(text)


def one_line(text: str) -> str:
    return " ".join(text.split())


async def proven_writes(connection: AsyncConnection, case_id: UUID) -> list[Row[Any]]:
    """Every change of this failed delivery that the TMS confirmed."""
    rows = await connection.execute(
        select(Outbox).where(
            Outbox.case_id == case_id,
            Outbox.action != Action.OPT_OUT,
            Outbox.state == "SUCCEEDED",
        )
    )
    return list(rows)


def final_write(proven: list[Row[Any]]) -> Row[Any] | None:
    """The booking or the return. After it the case is finished."""
    return next((write for write in proven if write.action in FINAL_ACTIONS), None)


def payload_of(keyring: Keyring, write: Row[Any] | None) -> Payload | None:
    if write is None or write.action == Action.OPT_OUT:
        return None
    raw = keyring.open(write.payload, f"outbox.payload:{write.id}")
    return parse_payload(Action(write.action), raw)


# --- The draft holds address parts, so it is stored encrypted


def seal_draft(keyring: Keyring, conversation_id: UUID, draft: Draft) -> bytes | None:
    if draft == Draft():
        return None
    value = {
        "day": draft.day.isoformat() if draft.day else None,
        "slot": draft.slot,
        "note": draft.note,
        "house": draft.house,
        "landmark": draft.landmark,
        "city": draft.city,
        "pincode": draft.pincode,
        "refused_pins": draft.refused_pins,
    }
    return keyring.seal_json(value, f"conversations.draft:{conversation_id}")


def open_draft(keyring: Keyring, chat: Row[Any]) -> Draft:
    if chat.draft is None:
        return Draft()
    value = keyring.open_json(chat.draft, f"conversations.draft:{chat.id}")
    return Draft(
        day=date.fromisoformat(value["day"]) if value["day"] else None,
        slot=Slot(value["slot"]) if value["slot"] else None,
        note=value["note"],
        house=value.get("house"),
        landmark=value.get("landmark"),
        city=value.get("city"),
        pincode=value.get("pincode"),
        refused_pins=value.get("refused_pins", 0),
    )
