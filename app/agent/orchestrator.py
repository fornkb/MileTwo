"""One customer message in, this turn's replies out.

    message -> STOP? -> queue behind earlier turns -> store it -> look -> decide -> act
                 |                                      ^                  |
                 +-> suppress, acknowledge once         +-- chat changed --+

Rules:
- STOP is checked first and never waits for the queue or for a running write.
- A decision is made outside any transaction, on a snapshot. It is applied only if the chat
  still has the version of that snapshot. Otherwise we look again.
- A confirmed write is sent at once and answered only when the TMS proved it. Everything,
  waiting included, fits into one time budget that starts when the message arrives.
- If the truth is still unknown then, the caller gets `NotSettled`, never a guess. Any later
  message joins the same write.
"""

import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field, replace
from uuid import UUID

from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncEngine

from app.agent.gate import STALE, still_the_same_chat
from app.agent.policy import (
    Book,
    NewOffer,
    Reply,
    ShowOutcome,
    Silence,
    contradicts,
    decide,
    reoffer,
)
from app.agent.states import State
from app.agent.store import ChatStore, Turn, View
from app.clock import Clock
from app.core.tenants import TenantContext, Tenants
from app.crypto import Keyring
from app.db.engine import repeat_lost_races
from app.language.types import Understood
from app.language.understand import understand
from app.logs import log_event
from app.outbox.dispatch import Dispatcher
from app.outbox.enqueue import Confirmation, Enqueued, Refused, enqueue_confirmed
from app.outbox.settle import take_outcome
from app.tms.client import TmsClient
from app.tms.limiter import UnknownCredential
from app.tms.types import Failure, Lane, TmsReadFailed

logger = logging.getLogger(__name__)

START_SECONDS = 25.0  # three tries of a slow read
RETRY_SOON_SECONDS = 5.0
# With less time than this a pass could only read nothing and count as a failed try.
_WORTH_TRYING_SECONDS = 1.0
_MAX_LOOKS = 6
_TIME_IS_OVER = frozenset({"date_past", "slot_over", "date_too_far", "sunday"})
_NOT_OURS_TO_ANSWER = frozenset({"suppressed", "not_owner", "paused", "tenant_expired"})


class KeyRefused(Exception):
    """The TMS does not accept this key."""


class UnknownParcel(Exception):
    """The TMS has no failed delivery for this AWB under this key."""


class TmsUnavailable(Exception):
    """The parcel could not be read, so there is no chat yet."""

    def __init__(self, retry_after: float | None = None) -> None:
        super().__init__()
        self.retry_after = retry_after or RETRY_SOON_SECONDS


class NotSettled(Exception):
    """The write may still complete. Say nothing about it, and let the caller ask again."""

    def __init__(self, retry_after: float | None = None) -> None:
        super().__init__()
        self.retry_after = retry_after or RETRY_SOON_SECONDS


@dataclass(frozen=True, slots=True)
class Started:
    conversation_id: UUID
    texts: list[str]


@dataclass(eq=False, slots=True)
class _Line:
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    people: int = 0


class TurnQueue:
    """One regular turn at a time per chat, in order of arrival.

    It lives in memory, because one process serves all traffic. When two overlap during a
    deploy, the version check still refuses stale work.
    """

    def __init__(self) -> None:
        self._lines: dict[UUID, _Line] = {}

    @asynccontextmanager
    async def place(self, conversation_id: UUID, seconds: float) -> AsyncIterator[int]:
        """Yields how many messages of this chat were still unanswered on arrival."""
        line = self._lines.setdefault(conversation_id, _Line())
        ahead = line.people
        line.people += 1
        try:
            try:
                async with asyncio.timeout(seconds):
                    await line.lock.acquire()
            except TimeoutError:
                raise NotSettled from None
            try:
                yield ahead
            finally:
                line.lock.release()
        finally:
            line.people -= 1
            if not line.people:
                del self._lines[conversation_id]


class Orchestrator:
    def __init__(
        self,
        engine: AsyncEngine,
        keyring: Keyring,
        clock: Clock,
        client: TmsClient,
        tenants: Tenants,
        dispatcher: Dispatcher,
        store: ChatStore,
        *,
        budget_seconds: float,
    ) -> None:
        self._engine = engine
        self._keyring = keyring
        self._clock = clock
        self._client = client
        self._tenants = tenants
        self._dispatcher = dispatcher
        self._store = store
        self._budget = budget_seconds
        self._queue = TurnQueue()

    # --- Start

    async def start(self, tenant: TenantContext, awb: str) -> Started:
        """Open the chat about this parcel, or show again where it stands."""
        deadline = self._clock.monotonic() + START_SECONDS
        try:
            rows = await self._client.ndrs_for_awb(
                tenant.credential, awb, lane=Lane.START, deadline=deadline
            )
        except UnknownCredential:
            raise KeyRefused from None  # another request just learned that and removed the key
        except TmsReadFailed as error:
            if error.failure is Failure.UNAUTHORIZED:
                await self._forget(tenant)
                raise KeyRefused from None
            if error.failure is Failure.REJECTED:
                raise UnknownParcel from None
            raise TmsUnavailable(error.retry_after) from None
        if not rows:
            raise UnknownParcel
        opened = await self._store.open_chat(tenant, awb, rows, deadline=deadline)
        texts = opened.texts
        if opened.outcome is not None:
            told = await take_outcome(self._engine, self._keyring, self._clock, opened.outcome)
            texts = [told] if told else []
        return Started(opened.conversation_id, texts)

    async def _forget(self, tenant: TenantContext) -> None:
        """Tidying up. If it fails, the caller still has to hear that the key is wrong."""
        try:
            await self._tenants.forget_refused(tenant)
        except (SQLAlchemyError, OSError, TimeoutError) as error:
            log_event(logger, logging.WARNING, "key_not_forgotten", error_type=type(error).__name__)

    # --- A customer message

    async def receive(
        self, conversation_id: UUID, text: str, *, source: str, client_event_id: str | None = None
    ) -> list[str]:
        """Only this turn's replies, in order. Raises NotSettled or UnknownConversation.

        `client_event_id` marks a delivery that may be a repeat. Without it, the same text
        again is a new message, because customers do say yes twice.
        """
        received = self._clock.now()
        deadline = self._clock.monotonic() + self._budget
        heard = understand(text)
        if heard.stop:
            return await self._stop(conversation_id, text, heard, source, client_event_id, deadline)
        async with self._queue.place(conversation_id, self._budget) as ahead:
            turn = await self._store.accept(
                conversation_id,
                source,
                text,
                heard,
                client_event_id=client_event_id,
                ahead=ahead,
                received=received,
                deadline=deadline,
            )
            if turn.silent:
                return []
            if turn.repeats is not None:
                return await self._answer_again(turn, heard)
            return await self._answer(turn, heard)

    async def _stop(
        self,
        conversation_id: UUID,
        text: str,
        heard: Understood,
        source: str,
        client_event_id: str | None,
        deadline: float,
    ) -> list[str]:
        """Silence is already stored when we call the TMS, so its trouble changes nothing here."""
        taken = await self._store.take_stop(
            conversation_id,
            source,
            text,
            heard,
            client_event_id=client_event_id,
            deadline=deadline,
        )
        if taken.opt_out_id is not None and self._time_left(deadline) > 0:
            try:
                await self._dispatcher.run(
                    taken.opt_out_id, lane=Lane.OPT_OUT, seconds=self._time_left(deadline)
                )
            except (SQLAlchemyError, OSError, TimeoutError) as error:
                # The opt-out is stored. The worker sends it.
                log_event(
                    logger, logging.WARNING, "opt_out_postponed", error_type=type(error).__name__
                )
        acknowledgement = await self._store.take_acknowledgement(taken.turn)
        return [acknowledgement] if acknowledgement else []

    async def _answer(self, turn: Turn, heard: Understood) -> list[str]:
        told: list[str] = []
        taken_back = False
        for _ in range(_MAX_LOOKS):
            view = await self._store.look(turn)
            if view is None:
                return []
            if view.write is not None:
                # A write is running, or it ended while nobody was listening.
                if (
                    view.writing is not None
                    and contradicts(view.writing, heard, turn.received)
                    and await self._store.take_back(turn, view.write)
                ):
                    taken_back = True
                    continue
                outcome = await self._finish(turn, view.write)
                if outcome is None:
                    continue  # no news: we must be silent, or the customer had refused it
                told = [outcome]
                if not _says_something_new(heard):
                    return told
                continue
            view = replace(view, chat=replace(view.chat, taken_back=taken_back))
            replies = await self._act(turn, view, heard, told)
            if replies is not None:
                return replies
        raise NotSettled

    async def _act(
        self, turn: Turn, view: View, heard: Understood, told: list[str]
    ) -> list[str] | None:
        """All replies of this turn. None: the chat changed under us, so look again."""
        now = self._clock.now()
        step = decide(view.chat, heard, saw=turn.saw, received=turn.received, now=now)
        if isinstance(step, Silence):
            return told
        if isinstance(step, ShowOutcome):
            return told or await self._repeat_outcome(view)
        if isinstance(step, Book):
            booked = await self._book(turn, view, step)
            return None if booked is None else told + booked
        text = await self._store.apply(turn, view.chat, step)
        return None if text is None else [*told, text]

    async def _repeat_outcome(self, view: View) -> list[str]:
        assert view.outcome is not None  # noqa: S101 - `finished` was read together with it
        text = await take_outcome(self._engine, self._keyring, self._clock, view.outcome)
        return [text] if text else []

    async def _book(self, turn: Turn, view: View, step: Book) -> list[str] | None:
        confirmation = Confirmation(
            tenant_id=turn.tenant_id,
            conversation_id=turn.conversation_id,
            proposal_id=step.offer.id,
            digest=step.offer.digest,
            turn=turn.number,
        )
        gate = still_the_same_chat(turn=turn.number, version=view.chat.version, saw=turn.saw)

        async def once() -> Enqueued | Refused:
            return await enqueue_confirmed(
                self._engine, self._keyring, self._clock, confirmation, gate
            )

        answer = await repeat_lost_races(self._clock, turn.deadline, once)
        if isinstance(answer, Enqueued):
            text = await self._finish(turn, answer.outbox_id)
            return [text] if text else []
        if answer.reason in _NOT_OURS_TO_ANSWER:
            return []
        if answer.reason in STALE:
            return None
        other: Reply | NewOffer = Reply("handover", State.NEEDS_HUMAN, answer.reason)
        if answer.reason in _TIME_IS_OVER:
            other = reoffer(view.chat, step.offer.payload, self._clock.now())
        said = await self._store.apply(turn, view.chat, other)
        return None if said is None else [said]

    async def _finish(self, turn: Turn, write: UUID) -> str | None:
        """Work on the write until it is proven, then take its one message.

        None: there is nothing to tell. The time budget is the same one the message came with.
        """
        seconds = self._time_left(turn.deadline)
        if seconds >= _WORTH_TRYING_SECONDS:
            done = await self._dispatcher.run(write, lane=Lane.INTERACTIVE, seconds=seconds)
        else:
            done = await self._dispatcher.status(write)
        if done.resolved:
            return await take_outcome(self._engine, self._keyring, self._clock, write)
        if not await self._store.may_speak(turn):
            return None
        raise NotSettled(done.tms_wait)

    async def _answer_again(self, turn: Turn, heard: Understood) -> list[str]:
        """The same delivery twice. Never repeat an answer that a later turn made stale."""
        assert turn.repeats is not None  # noqa: S101 - checked by the caller
        if turn.repeats != turn.number:
            return []
        said = await self._store.said_in(turn, turn.repeats)
        return said or await self._answer(turn, heard)

    def _time_left(self, deadline: float) -> float:
        return deadline - self._clock.monotonic()


def _says_something_new(heard: Understood) -> bool:
    """Is there more in it than a yes, a nudge or a retry of the message that started a write?"""
    return heard.names_time or heard.no or heard.want is not None or heard.note is not None
