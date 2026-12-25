"""Store a message in its conversation. Callers hold the conversation lock."""

from datetime import datetime
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import Row, func, insert, select
from sqlalchemy.ext.asyncio import AsyncConnection

from app.crypto import Keyring
from app.db.models import Message
from app.safety.promises import guard


async def add_message(
    connection: AsyncConnection,
    keyring: Keyring,
    conversation: Row[Any],
    *,
    sender: str,
    kind: str,
    text: str,
    display_text: str,
    english: str | None = None,
    now: datetime,
    delivery_state: str,
    template: str | None = None,
    outbox_id: UUID | None = None,
    client_event_id: str | None = None,
    classifier_input: str | None = None,
    classifier_skip_reason: str | None = None,
    request_digest: str | None = None,
    saw: int | None = None,
    received_at: datetime | None = None,
) -> UUID:
    """`display_text` is what staff lists and logs may show. It holds no personal data.
    `english` says the same as `display_text`, for our own texts only.

    Raises PromiseBlocked for an offer of money, from our templates and from people alike.
    """
    if sender != "customer":
        guard(text)
    message_id = uuid4()
    last = await connection.scalar(
        select(func.max(Message.seq)).where(Message.conversation_id == conversation.id)
    )
    await connection.execute(
        insert(Message).values(
            id=message_id,
            tenant_id=conversation.tenant_id,
            conversation_id=conversation.id,
            seq=(last or 0) + 1,
            turn=conversation.turns,
            sender=sender,
            kind=kind,
            template=template,
            body=keyring.seal(text.encode(), message_context(message_id)),
            display_text=display_text,
            english=english,
            classifier_input=classifier_input,
            classifier_skip_reason=classifier_skip_reason,
            client_event_id=client_event_id,
            request_digest=request_digest,
            saw=saw,
            received_at=received_at,
            outbox_id=outbox_id,
            delivery_state=delivery_state,
            created_at=now,
            delivered_at=now if delivery_state == "delivered" else None,
        )
    )
    return message_id


def message_context(message_id: UUID) -> str:
    return f"messages.body:{message_id}"
