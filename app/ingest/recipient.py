"""The TMS names another recipient for a failed delivery that we already talk about.

A new phone or customer id does not prove that this is another person. It is reason enough to
stop, because the earlier yes may come from somebody who no longer gets this parcel. So every
chat of the parcel is suspended until a person has checked who the recipient is.
"""

from datetime import datetime
from typing import Any

from sqlalchemy import Row, select, update
from sqlalchemy.ext.asyncio import AsyncConnection

from app.core.events import record_event
from app.core.proposals import Ended, withdraw_offer
from app.db.models import Conversation, Message
from app.jobs.silence import cancel_silence_jobs
from app.outbox.enqueue import RECIPIENT_CHANGED


def is_another(
    old_customer: str | None, new_customer: str | None, old_phone: str | None, new_phone: str | None
) -> bool:
    """A value that we never knew cannot change. One that disappears did change."""
    return bool(
        (old_customer and old_customer != new_customer) or (old_phone and old_phone != new_phone)
    )


async def suspend_chats(connection: AsyncConnection, shipment: Row[Any], now: datetime) -> None:
    """End everything that rests on the earlier recipient. The caller holds lock_shipment."""
    chats = await connection.execute(
        select(Conversation)
        .where(Conversation.shipment_id == shipment.id, Conversation.state != "OPTED_OUT")
        .order_by(Conversation.id)
        .with_for_update(key_share=True)
    )
    for chat in chats.all():
        await withdraw_offer(connection, now, chat.id, Ended.RECIPIENT_CHANGED)
        await cancel_silence_jobs(connection, chat.id, now)
        await connection.execute(
            update(Message)
            .where(
                Message.conversation_id == chat.id,
                Message.delivery_state == "queued",
                Message.kind != "stop_ack",
            )
            .values(delivery_state="cancelled")
        )
        values: dict[str, Any] = {
            "recipient_changed_at": now,
            "chat_token_hash": None,
            "draft": None,  # it can hold parts of the earlier person's address
        }
        # A chat that ended politely would open again with the next message, so it is suspended
        # as well, but nobody has to look at it before that. The same goes for the chats of
        # earlier failed deliveries.
        if chat.state != "CLOSED" and chat.case_id == shipment.active_case_id:
            values["unresolved_reason"] = RECIPIENT_CHANGED
            if chat.state != "WRITING":  # only the end of that write may move it
                values["state"] = "NEEDS_HUMAN"
        await connection.execute(
            update(Conversation)
            .where(Conversation.id == chat.id)
            .values(**values, version=Conversation.version + 1, updated_at=now)
        )
        await record_event(
            connection,
            "recipient_changed",
            tenant_id=chat.tenant_id,
            shipment_id=chat.shipment_id,
            case_id=chat.case_id,
            conversation_id=chat.id,
            actor="tms",
            at=now,
        )
