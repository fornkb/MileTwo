"""What a person at the desk can do in a chat. app/api/desk_actions.py is the web side of it.

- Taking a chat over silences the automation at once: its open offer, its queued messages and
  its reminder end in the same transaction.
- A person's text passes the same promise guard as our templates. It never books anything.
- To change a parcel, a person makes an offer in fixed words. Only after the customer's own
  yes to it can they execute exactly that offer, through the same gate, outbox and key as the
  automation.
- Nothing reaches a customer who said STOP.
- After the TMS named another recipient, nothing is said, offered or executed until the person
  who owns the chat has checked who that is.
"""

import logging
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import Row, exists, or_, select, update
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from app.agent.demo_limits import no_messages_left
from app.agent.policy import action_of, offer_of
from app.agent.records import (
    final_write,
    is_same_request,
    note,
    offer_details,
    proven_writes,
    remember,
    request_digest,
)
from app.agent.situation import read_situation
from app.agent.states import State
from app.agent.steps import Situation
from app.agent.wording import Said, words_for
from app.clock import Clock
from app.core.locks import current_actor, lock_conversation, lock_shipment
from app.core.messages import add_message
from app.core.proposals import Ended, put_proposal, withdraw_offer
from app.core.rules import (
    AddressChange,
    Payload,
    canonical_payload,
    is_unpaid_handover,
    why_not_now,
)
from app.core.tenants import Tenants
from app.crypto import Keyring
from app.db.engine import repeat_lost_races, short_transaction
from app.db.models import UNSETTLED_STATES, Conversation, Message, Outbox, Proposal
from app.jobs.silence import cancel_silence_jobs
from app.language.display import safe_display
from app.logs import log_event
from app.outbox.dispatch import Dispatcher
from app.outbox.enqueue import (
    RECIPIENT_CHANGED,
    Confirmation,
    Enqueued,
    GateFacts,
    Refused,
    blocking_write,
    enqueue_confirmed,
)
from app.outbox.settle import DONE_AFTER_TAKEOVER, Ending, take_outcome
from app.safety.promises import PromiseBlocked, find_promise
from app.safety.suppression import is_suppressed
from app.tms.pincodes import Pincodes
from app.tms.types import Action, Lane, TmsReadFailed

logger = logging.getLogger(__name__)

MAX_TEXT = 1000
_CLOSED_TO_US = "suppressed"


class DeskRefused(Exception):
    """The code is safe to show and to log."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass(frozen=True, slots=True)
class Standing:
    """The chat after an action. The next action has to name this version."""

    version: int
    state: str
    owner: str
    operator: str | None


@dataclass(frozen=True, slots=True)
class Executed:
    standing: Standing
    ending: str  # an Ending, or UNRESOLVED while the TMS has not shown us the truth


class Desk:
    def __init__(
        self,
        engine: AsyncEngine,
        keyring: Keyring,
        clock: Clock,
        tenants: Tenants,
        dispatcher: Dispatcher,
        pincodes: Pincodes,
        *,
        budget_seconds: float,
    ) -> None:
        self._engine = engine
        self._keyring = keyring
        self._clock = clock
        self._tenants = tenants
        self._dispatcher = dispatcher
        self._pincodes = pincodes
        self._budget = budget_seconds

    # --- Who answers

    async def take_over(
        self, tenant_id: UUID, conversation_id: UUID, operator: str, *, version: int
    ) -> Standing:
        """`version` is the one on the person's screen, so two people cannot both take it."""

        async def once(connection: AsyncConnection) -> None:
            _, chat = await self._open(connection, tenant_id, conversation_id)
            if chat.owner == "HUMAN":
                if chat.operator_id != operator:
                    raise DeskRefused("already_taken")
                return  # a second click, or a lost reply
            _check_version(chat, version)
            now = self._clock.now()
            await withdraw_offer(connection, now, chat.id, Ended.TAKEN_OVER)
            silenced = await connection.execute(
                update(Message)
                .where(
                    Message.conversation_id == chat.id,
                    Message.sender == "ai",
                    Message.delivery_state == "queued",
                    Message.kind != "stop_ack",
                )
                .values(delivery_state="cancelled")
                .returning(Message.outbox_id)
            )
            await cancel_silence_jobs(connection, chat.id, now)
            state, reason = chat.state, chat.unresolved_reason
            untold = await _endings(connection, silenced.scalars().all())
            if Ending.SUCCEEDED in untold:
                state, reason = State.NEEDS_HUMAN, DONE_AFTER_TAKEOVER
            elif untold & {Ending.FAILED, Ending.CANCELLED}:
                state, reason = State.NEEDS_HUMAN, "not_done"
            elif state not in (State.WRITING, State.RESOLVED):
                state = State.NEEDS_HUMAN
            await remember(
                connection,
                chat,
                now,
                owner="HUMAN",
                operator_id=operator,
                state=state,
                unresolved_reason=reason,
            )
            await note(connection, "taken_over", chat, now, actor=_actor(operator))

        return await self._do(conversation_id, once)

    async def give_back(
        self, tenant_id: UUID, conversation_id: UUID, operator: str, *, version: int
    ) -> Standing:
        """The automation answers the next message again, from a clean start.

        It resumes no offer and no question, neither its own nor this person's.
        """

        async def once(connection: AsyncConnection) -> None:
            _, chat = await self._open(connection, tenant_id, conversation_id)
            self._check_owner(chat, operator)
            _check_recipient(chat.recipient_changed_at)
            _check_version(chat, version)
            if await _result_open(connection, chat.id):
                raise DeskRefused("write_running")
            now = self._clock.now()
            await withdraw_offer(connection, now, chat.id, Ended.GIVEN_BACK)
            finished = final_write(await proven_writes(connection, chat.case_id))
            await remember(
                connection,
                chat,
                now,
                owner="AI",
                operator_id=None,
                state=State.COLLECTING if finished is None else State.RESOLVED,
                last_question=None,
                redirects=0,
            )
            await note(connection, "given_back", chat, now, actor=_actor(operator))

        return await self._do(conversation_id, once)

    async def confirm_recipient(
        self, tenant_id: UUID, conversation_id: UUID, operator: str, *, version: int
    ) -> Standing:
        """This person has checked who gets the parcel now, so the chat may go on.

        Nothing else comes back. What was offered or agreed before stays dead.
        """

        async def once(connection: AsyncConnection) -> None:
            _, chat = await self._open(connection, tenant_id, conversation_id)
            self._check_owner(chat, operator)
            if chat.recipient_changed_at is None:
                return  # a second click, or a lost reply
            _check_version(chat, version)
            if await _result_open(connection, chat.id):
                raise DeskRefused("write_running")  # the old yes could be sent once more
            now = self._clock.now()
            await remember(connection, chat, now, recipient_changed_at=None)
            await note(connection, "recipient_confirmed", chat, now, actor=_actor(operator))

        return await self._do(conversation_id, once)

    # --- Words

    async def say(
        self,
        tenant_id: UUID,
        conversation_id: UUID,
        operator: str,
        text: str,
        *,
        version: int,
        client_id: str | None = None,
    ) -> Standing:
        """Raises PromiseBlocked for a discount, a refund and the like. That is on record.

        `client_id` marks one press on Send, so a retry after a lost reply sends nothing twice.
        With another text it is refused, because the person would believe that it was sent.
        """
        words = " ".join(text.split())
        if not words or len(words) > MAX_TEXT:
            raise DeskRefused("empty" if not words else "too_long")
        promise = find_promise(words)
        digest = request_digest(self._keyring, tenant_id, "say", words)

        async def once(connection: AsyncConnection) -> None:
            _, chat = await self._open(connection, tenant_id, conversation_id)
            self._check_owner(chat, operator)
            if await self._already_said(connection, chat.id, client_id, digest, words):
                return
            _check_recipient(chat.recipient_changed_at)
            _check_version(chat, version)
            now = self._clock.now()
            if promise is not None:
                await note(
                    connection, "promise_blocked", chat, now, actor=_actor(operator), code=promise
                )
                return
            await self._speak(connection, chat, Said(words, safe_display(words)), client_id, digest)
            await connection.execute(
                update(Conversation)
                .where(Conversation.id == chat.id)
                .values(version=Conversation.version + 1, updated_at=now)
            )
            await note(connection, "operator_replied", chat, now, actor=_actor(operator))

        standing = await self._do(conversation_id, once)
        if promise is not None:
            log_event(logger, logging.WARNING, "text_blocked", check=promise)
            raise PromiseBlocked(promise)
        return standing

    # --- Changes to the parcel

    async def offer(
        self,
        tenant_id: UUID,
        conversation_id: UUID,
        operator: str,
        payload: Payload,
        *,
        version: int,
        client_id: str | None = None,
    ) -> Standing:
        """Ask the customer, in fixed words, for a yes to exactly this change."""
        action, wanted = action_of(payload), canonical_payload(payload).decode()
        digest = request_digest(self._keyring, tenant_id, "offer", action, wanted)
        if isinstance(payload, AddressChange):
            # The lookup costs a call to the TMS, so first see whether the offer can count.
            async with short_transaction(self._engine) as connection:
                _, chat = await self._open(connection, tenant_id, conversation_id)
                self._check_owner(chat, operator)
                if await self._already_said(connection, chat.id, client_id, digest):
                    return await _standing(connection, conversation_id)
                _check_recipient(chat.recipient_changed_at)
                _check_version(chat, version)
            await self._check_pincode(tenant_id, payload.pincode)

        async def once(connection: AsyncConnection) -> None:
            shipment, chat = await self._open(connection, tenant_id, conversation_id)
            self._check_owner(chat, operator)
            if await self._already_said(connection, chat.id, client_id, digest):
                return
            _check_recipient(chat.recipient_changed_at)
            _check_version(chat, version)
            now = self._clock.now()
            proven = await proven_writes(connection, chat.case_id)
            situation = await read_situation(connection, self._keyring, shipment, chat, proven)
            reason = _why_not(situation, action) or why_not_now(payload, now)
            if reason is None and is_unpaid_handover(payload, situation.payment_mode):
                reason = "not_paid"
            if reason is None and await blocking_write(
                connection, chat.shipment_id, chat.case_id, action
            ):
                reason = "conflicting_write"
            if reason is not None:
                raise DeskRefused(reason)
            step = offer_of(situation, payload)
            said = words_for(step, situation, None)
            message_id = await self._speak(
                connection, chat, said, client_id, digest, template=step.template
            )
            proposal_id, _ = await put_proposal(
                connection,
                self._keyring,
                now,
                chat,
                action,
                payload,
                shown_message_id=message_id,
            )
            await remember(connection, chat, now, last_question=step.template)
            await note(
                connection,
                "offer_made",
                chat,
                now,
                actor=_actor(operator),
                action=action.value,
                code=step.template,
                **await offer_details(connection, self._keyring, chat, proposal_id, payload),
            )

        return await self._do(conversation_id, once)

    async def confirm(
        self,
        tenant_id: UUID,
        conversation_id: UUID,
        operator: str,
        proposal_id: UUID,
        *,
        version: int,
    ) -> Executed:
        """Execute the offer that the customer agreed to. Safe to repeat."""
        deadline = self._clock.monotonic() + self._budget
        async with short_transaction(self._engine) as connection:
            offer = (
                await connection.execute(
                    select(Proposal, Conversation.recipient_changed_at)
                    .join(Conversation, Conversation.id == Proposal.conversation_id)
                    .where(
                        Proposal.tenant_id == tenant_id,
                        Proposal.conversation_id == conversation_id,
                        Proposal.id == proposal_id,
                    )
                )
            ).one_or_none()
        if offer is None:
            raise DeskRefused("unknown_offer")
        if offer.agreed_turn is None:
            _check_recipient(offer.recipient_changed_at)
            raise DeskRefused("not_agreed")
        confirmation = Confirmation(
            tenant_id=tenant_id,
            conversation_id=conversation_id,
            proposal_id=proposal_id,
            digest=offer.digest,
            turn=offer.agreed_turn,
            actor=_actor(operator),
        )
        gate = _still_agreed(version, offer.agreed_turn)

        async def once() -> Enqueued | Refused:
            return await enqueue_confirmed(
                self._engine, self._keyring, self._clock, confirmation, gate
            )

        answer = await repeat_lost_races(self._clock, deadline, once)
        if isinstance(answer, Refused):
            raise DeskRefused(answer.reason)
        seconds = deadline - self._clock.monotonic()
        done = await self._dispatcher.run(
            answer.outbox_id, lane=Lane.INTERACTIVE, seconds=max(0.0, seconds)
        )
        if done.resolved:  # otherwise the worker proves it and tells the customer then
            await take_outcome(self._engine, self._keyring, self._clock, answer.outbox_id)
        async with short_transaction(self._engine) as connection:
            return Executed(await _standing(connection, conversation_id), done.state)

    # --- Shared

    async def _do(
        self, conversation_id: UUID, once: Callable[[AsyncConnection], Awaitable[None]]
    ) -> Standing:
        async def transaction() -> Standing:
            async with short_transaction(self._engine) as connection:
                await once(connection)
                return await _standing(connection, conversation_id)

        return await repeat_lost_races(
            self._clock, self._clock.monotonic() + self._budget, transaction
        )

    async def _open(
        self, connection: AsyncConnection, tenant_id: UUID, conversation_id: UUID
    ) -> tuple[Row[Any], Row[Any]]:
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
            raise DeskRefused(_CLOSED_TO_US)
        if shipment.active_case_id != chat.case_id:  # also when it ended with a booking
            raise DeskRefused("chat_is_over")
        return shipment, chat

    async def _speak(
        self,
        connection: AsyncConnection,
        chat: Row[Any],
        said: Said,
        client_id: str | None,
        digest: str,
        *,
        template: str | None = None,
    ) -> UUID:
        if await no_messages_left(connection, chat.tenant_id):
            raise DeskRefused("demo_limit")
        return await add_message(
            connection,
            self._keyring,
            chat,
            sender="operator",
            kind="reply",
            template=template,
            text=said.text,
            display_text=said.shown,
            english=said.english,
            delivery_state="delivered",
            client_event_id=_event_id(client_id),
            request_digest=None if client_id is None else digest,
            now=self._clock.now(),
        )

    async def _already_said(
        self,
        connection: AsyncConnection,
        conversation_id: UUID,
        client_id: str | None,
        digest: str,
        words: str | None = None,
    ) -> bool:
        if client_id is None:
            return False
        query = select(Message).where(
            Message.conversation_id == conversation_id,
            Message.client_event_id == _event_id(client_id),
        )
        known = (await connection.execute(query)).one_or_none()
        if known is None:
            return False
        if not is_same_request(self._keyring, known, digest, words):
            raise DeskRefused("message_id_reused")
        return True

    async def _check_pincode(self, tenant_id: UUID, pincode: str) -> None:
        tenant = await self._tenants.load(tenant_id)
        try:
            served = await self._pincodes.serviceable(
                tenant, pincode, deadline=self._clock.monotonic() + self._budget
            )
        except TmsReadFailed:
            raise DeskRefused("pincode_unchecked") from None
        if not served:
            raise DeskRefused("pincode_unserved")

    @staticmethod
    def _check_owner(chat: Row[Any], operator: str) -> None:
        if current_actor(chat) != _actor(operator):
            raise DeskRefused("not_owner")


def _actor(operator: str) -> str:
    return f"operator:{operator}"


def _check_version(chat: Row[Any], version: int) -> None:
    if chat.version != version:
        raise DeskRefused("changed_meanwhile")


def _check_recipient(changed_at: datetime | None) -> None:
    if changed_at is not None:
        raise DeskRefused(RECIPIENT_CHANGED)


def _event_id(client_id: str | None) -> str | None:
    """An own name space, so a customer's message id can never hide a person's message."""
    return None if client_id is None else f"desk:{client_id}"


async def _endings(connection: AsyncConnection, outbox_ids: Sequence[UUID | None]) -> set[str]:
    written = [each for each in outbox_ids if each is not None]
    rows = await connection.execute(select(Outbox.state).where(Outbox.id.in_(written)))
    return set(rows.scalars())


async def _result_open(connection: AsyncConnection, conversation_id: UUID) -> bool:
    """A write is running, or the customer has not got its result yet."""
    running = exists().where(
        Outbox.conversation_id == conversation_id, Outbox.state.in_(UNSETTLED_STATES)
    )
    untold = exists().where(
        Message.conversation_id == conversation_id,
        Message.kind == "outcome",
        Message.delivery_state == "queued",
    )
    return bool(await connection.scalar(select(or_(running, untold))))


async def _standing(connection: AsyncConnection, conversation_id: UUID) -> Standing:
    row = (
        await connection.execute(
            select(
                Conversation.version,
                Conversation.state,
                Conversation.owner,
                Conversation.operator_id,
            ).where(Conversation.id == conversation_id)
        )
    ).one()
    return Standing(row.version, row.state, row.owner, row.operator_id)


def _why_not(chat: Situation, action: Action) -> str | None:
    if chat.state is State.WRITING:
        return "write_running"
    if chat.finished:
        return "already_done"
    if not chat.case_open or chat.superseded:
        return "case_not_active"
    if action not in chat.actions:
        return "action_not_allowed"
    if action is Action.PAYMENT_MODE and (chat.paid or action in chat.done):
        return "already_prepaid"
    return None


def _still_agreed(version: int, agreed_turn: int) -> Callable[[GateFacts], Awaitable[str | None]]:
    """The last word before the write. The customer may have changed their mind meanwhile."""

    async def gate(facts: GateFacts) -> str | None:
        if facts.conversation.state != State.AWAITING_CONFIRMATION:
            return "state_changed"
        if facts.proposal.agreed_turn != agreed_turn:
            return "not_agreed"
        if facts.conversation.version != version:
            return "changed_meanwhile"
        shown = await facts.connection.scalar(
            select(Message.delivery_state).where(Message.id == facts.proposal.shown_message_id)
        )
        return None if shown == "delivered" else "offer_not_shown"

    return gate
