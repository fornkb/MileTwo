"""What a person at the desk can do in a chat. The web console for it comes in phase 5B.

Taking a chat over silences the automation at once: its open offer, its queued messages and
its reminder end in the same transaction. A person's text passes the same promise guard as
our templates, and nothing reaches a customer who said STOP.
"""

import logging
from typing import Any
from uuid import UUID

from sqlalchemy import Row, func, select, update
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from app.agent.records import note, remember
from app.agent.states import State
from app.clock import Clock
from app.core.locks import current_actor, lock_conversation, lock_shipment
from app.core.messages import add_message
from app.core.proposals import withdraw_offer
from app.crypto import Keyring
from app.db.engine import short_transaction
from app.db.models import UNSETTLED_STATES, Conversation, Message, Outbox
from app.jobs.silence import cancel_silence_jobs
from app.language.display import safe_display
from app.logs import log_event
from app.safety.promises import PromiseBlocked, find_promise
from app.safety.suppression import is_suppressed

logger = logging.getLogger(__name__)


class DeskRefused(Exception):
    """The code is safe to show and to log."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class Desk:
    def __init__(self, engine: AsyncEngine, keyring: Keyring, clock: Clock) -> None:
        self._engine = engine
        self._keyring = keyring
        self._clock = clock

    async def take_over(
        self, tenant_id: UUID, conversation_id: UUID, operator: str, *, version: int
    ) -> None:
        """`version` is the one on the person's screen, so two people cannot both take it."""
        async with short_transaction(self._engine) as connection:
            chat = await self._open(connection, tenant_id, conversation_id, version)
            if chat.owner == "HUMAN" and chat.operator_id != operator:
                raise DeskRefused("already_taken")
            now = self._clock.now()
            await withdraw_offer(connection, now, chat.id)
            await connection.execute(
                update(Message)
                .where(
                    Message.conversation_id == chat.id,
                    Message.sender == "ai",
                    Message.delivery_state == "queued",
                    Message.kind != "stop_ack",
                )
                .values(delivery_state="cancelled")
            )
            await cancel_silence_jobs(connection, chat.id, now)
            state = chat.state if chat.state in (State.WRITING, State.RESOLVED) else "NEEDS_HUMAN"
            await remember(
                connection,
                chat,
                now,
                owner="HUMAN",
                operator_id=operator,
                state=state,
                unresolved_reason=chat.unresolved_reason,
            )
            await note(connection, "taken_over", chat, now, actor="operator")

    async def give_back(
        self, tenant_id: UUID, conversation_id: UUID, operator: str, *, version: int
    ) -> None:
        """The automation answers the next message again. It never resumes an old offer."""
        async with short_transaction(self._engine) as connection:
            chat = await self._open(connection, tenant_id, conversation_id, version)
            self._check_owner(chat, operator)
            running = await connection.scalar(
                select(func.count())
                .select_from(Outbox)
                .where(Outbox.conversation_id == chat.id, Outbox.state.in_(UNSETTLED_STATES))
            )
            if running:
                raise DeskRefused("write_running")
            now = self._clock.now()
            state = chat.state if chat.state == State.RESOLVED else State.COLLECTING
            await remember(
                connection, chat, now, owner="AI", operator_id=None, state=state, redirects=0
            )
            await note(connection, "given_back", chat, now, actor="operator")

    async def say(
        self, tenant_id: UUID, conversation_id: UUID, operator: str, text: str, *, version: int
    ) -> None:
        """Raises PromiseBlocked for a discount, a refund and the like. That is on record."""
        words = " ".join(text.split())
        if not words:
            raise DeskRefused("empty")
        promise = find_promise(words)
        async with short_transaction(self._engine) as connection:
            chat = await self._open(connection, tenant_id, conversation_id, version)
            self._check_owner(chat, operator)
            now = self._clock.now()
            if promise is None:
                await add_message(
                    connection,
                    self._keyring,
                    chat,
                    sender="operator",
                    kind="reply",
                    text=words,
                    display_text=safe_display(words),
                    delivery_state="delivered",
                    now=now,
                )
                await connection.execute(
                    update(Conversation)
                    .where(Conversation.id == chat.id)
                    .values(version=Conversation.version + 1, updated_at=now)
                )
                await note(connection, "operator_replied", chat, now, actor="operator")
            else:
                await note(connection, "promise_blocked", chat, now, actor="operator", code=promise)
        if promise is not None:
            log_event(logger, logging.WARNING, "text_blocked", check=promise)
            raise PromiseBlocked(promise)

    async def _open(
        self, connection: AsyncConnection, tenant_id: UUID, conversation_id: UUID, version: int
    ) -> Row[Any]:
        shipment_id = await connection.scalar(
            select(Conversation.shipment_id).where(
                Conversation.tenant_id == tenant_id, Conversation.id == conversation_id
            )
        )
        if shipment_id is None:
            raise DeskRefused("unknown_chat")
        shipment = await lock_shipment(connection, tenant_id, shipment_id)
        chat = await lock_conversation(connection, tenant_id, conversation_id)
        if chat.state == State.OPTED_OUT or await is_suppressed(connection, shipment):
            raise DeskRefused("suppressed")
        if chat.state == State.CLOSED and shipment.active_case_id != chat.case_id:
            raise DeskRefused("chat_is_over")
        if chat.version != version:
            raise DeskRefused("changed_meanwhile")
        return chat

    @staticmethod
    def _check_owner(chat: Row[Any], operator: str) -> None:
        if current_actor(chat) != f"operator:{operator}":
            raise DeskRefused("not_owner")
