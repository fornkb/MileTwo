"""The last word before a confirmed offer becomes a write.

app/outbox/enqueue.py already refuses, under the same locks: STOP, a wrong owner, a paused or
expired tenant, a case that is no longer active, an action the brand does not allow, a changed
payload digest, a yes that is not later than the offer, an invalid date or slot, and a
conflicting write. This gate adds what only the conversation knows.
"""

from datetime import datetime

from sqlalchemy import select

from app.agent.states import State
from app.db.models import Message
from app.outbox.enqueue import Gate, GateFacts

# The chat moved on while we were thinking. Read it again instead of booking old news.
STALE = frozenset(
    {"state_changed", "newer_message", "stale_turn", "not_pending", "confirmed_before_shown"}
)


def still_the_same_chat(*, turn: int, version: int, received: datetime) -> Gate:
    """The yes must answer the chat exactly as it was when we decided to book.

    `received` is when the yes arrived. A yes that waited in the queue gets a later turn
    number than the offer made meanwhile, but its sender had not seen that offer.
    """

    async def gate(facts: GateFacts) -> str | None:
        chat = facts.conversation
        if chat.state != State.AWAITING_CONFIRMATION:
            return "state_changed"
        if chat.turns != turn:
            return "newer_message"
        if chat.version != version:
            return "stale_turn"
        if received < facts.proposal.created_at:
            return "confirmed_before_shown"
        shown = await facts.connection.scalar(
            select(Message.delivery_state).where(Message.id == facts.proposal.shown_message_id)
        )
        return None if shown == "delivered" else "offer_not_shown"

    return gate
