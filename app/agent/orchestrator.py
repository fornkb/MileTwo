"""One customer message in, this turn's replies out.

    message -> STOP? -> queue behind earlier turns -> store it -> look -> decide -> act
                 |                                      ^                  |
                 +-> suppress, acknowledge once         +-- chat changed --+

"Decide" may need one fact from outside: whether a pincode is served, or how a model reads a
masked message that the rules could not place. Then it decides once more with that fact.

Rules:
- STOP is checked first and never waits for the queue or for a running write.
- A decision is made outside any transaction, on a snapshot. It is applied only if the chat
  still has the version of that snapshot. Otherwise we look again.
- A confirmed write is sent at once and answered only when the TMS proved it. Everything,
  waiting included, fits into one time budget that starts when the message arrives.
- If the truth is still unknown then, a judge gets `NotSettled`, never a guess, and our own
  chats say once that we are confirming it. Any later message joins the same write.
"""

import asyncio
import logging
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass, field, replace
from datetime import timedelta
from uuid import UUID

from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncEngine

from app.agent.buttons import BOUND, BUTTONS
from app.agent.gate import STALE, still_the_same_chat
from app.agent.guess import from_model, repeats_refusal, worth_asking
from app.agent.opening import Openings
from app.agent.policy import (
    PAUSED_REASON,
    action_of,
    after_change,
    after_pincode,
    asked_by,
    asked_for,
    contradicts,
    decide,
    known_day,
    reoffer,
    says_more,
    with_details,
)
from app.agent.states import State
from app.agent.steps import (
    Book,
    CheckPincode,
    NewOffer,
    Reply,
    ShowOutcome,
    Silence,
    Situation,
)
from app.agent.store import ChatStore, Turn, View
from app.ai.types import Classifier, SafeInput
from app.clock import Clock
from app.core.rules import Payload, Reattempt
from app.core.tenants import Source, TenantContext, Tenants
from app.crypto import Keyring
from app.db.engine import repeat_lost_races
from app.language.address import Asked, find_address
from app.language.types import Understood, Want
from app.language.understand import understand
from app.logs import log_event
from app.outbox.dispatch import Dispatcher
from app.outbox.enqueue import (
    RECIPIENT_CHANGED,
    Confirmation,
    Enqueued,
    Refused,
    enqueue_confirmed,
)
from app.outbox.recheck import Finding, Rechecks
from app.outbox.settle import Ending, drop_outcome, take_outcome
from app.tms.client import TmsClient
from app.tms.limiter import UnknownCredential
from app.tms.pincodes import Pincodes
from app.tms.types import Failure, Lane, NdrRow, ShipmentView, TmsReadFailed

logger = logging.getLogger(__name__)

START_SECONDS = 25.0  # three tries of a slow read
RETRY_SOON_SECONDS = 5.0
# For the second read of a start: at most so long, and so long after the first one is back.
_OPT_OUT_READ_SECONDS = 3.0
_OPT_OUT_GRACE_SECONDS = 1.0
# With less time than this a pass could only read nothing and count as a failed try.
_WORTH_TRYING_SECONDS = 1.0
# Kept back from a lookup or a model, so that there is still time to answer.
_KEEP_SECONDS = 2.0
_MAX_LOOKS = 6
_JUDGE_WAITS = timedelta(minutes=30)  # like the worker. Then a person has to look
_TIME_IS_OVER = frozenset({"date_past", "slot_over", "date_too_far", "sunday"})
_NOT_OURS_TO_ANSWER = frozenset({"suppressed", "not_owner", "tenant_expired", RECIPIENT_CHANGED})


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


@dataclass(slots=True)
class _Words:
    """What the customer sent. The same text can mean more once we know what we asked."""

    text: str = field(repr=False)
    pressed: Understood | None = None  # a button has a fixed meaning
    button: str | None = None
    offer_id: UUID | None = None  # the offer beside a yes or no button
    counts: bool = False  # that offer, or its write, was still open when we looked
    guess: Understood | None = None  # a model's reading, asked for at most once
    asked: bool = False

    def read(self, view: View) -> Understood:
        chat = view.chat
        if self.pressed is not None:
            return self._press(chat.offer.id if chat.offer is not None else view.write_offer)
        payload = chat.offer.payload if chat.offer is not None else view.writing
        return self._hear(asked_for(chat), payload)

    def beside(self, writing: Payload, question: str | None, offer_id: UUID | None) -> Understood:
        """What they mean while this write is still open. Asked while they are stored."""
        if self.pressed is not None:
            return self._press(offer_id)
        return self._hear(asked_by(question), writing)

    def _press(self, on_screen: UUID | None) -> Understood:
        """A yes or no counts only for its own offer. `on_screen` is the open one.

        A no to a write stays a no after that write has ended, so that a person hears of it.
        """
        assert self.pressed is not None  # noqa: S101 - checked by the callers
        if self.button not in BOUND:
            return self.pressed
        if on_screen is not None or self.button == "yes":
            self.counts = on_screen is not None and self.offer_id == on_screen
        return self.pressed if self.counts else Understood(empty=True)

    def _hear(self, asked: Asked | None, payload: Payload | None) -> Understood:
        found = find_address(self.text, asked=asked)
        offered = action_of(payload) if payload is not None else None
        whole = understand(self.text, offered=offered)
        if found.unclear:  # an old or a refused address: ask for the one that counts
            return replace(whole, want=Want.ADDRESS, yes=False, empty=False)
        if found.parts is None:
            return whole
        rest = understand(found.rest, offered=offered)
        # A clear STOP was handled before this. A doubtful one must not get lost in an address.
        doubtful = whole.maybe_stop or rest.maybe_stop or rest.stop
        return replace(rest, address=found.parts, empty=False, stop=False, maybe_stop=doubtful)


@dataclass(frozen=True, slots=True)
class _Told:
    """What a write came to. `open` means that our own chat has to wait for the result."""

    texts: list[str]
    open: bool = False


class TurnQueue:
    """One regular turn at a time per chat, in order of arrival.

    It lives in memory, because one process serves all traffic. When two overlap during a
    deploy, the version check still refuses stale work.
    """

    def __init__(self) -> None:
        self._lines: dict[UUID, list[asyncio.Event]] = {}

    @asynccontextmanager
    async def place(
        self,
        conversation_id: UUID,
        seconds: float,
        meanwhile: Callable[[], Awaitable[None]] | None = None,
    ) -> AsyncIterator[int]:
        """Yields how many messages of this chat were still unanswered on arrival.

        `meanwhile` runs if somebody is ahead, and ends before the turn begins. It may wait for
        the database, so the place is taken and counted first. Otherwise the answer before it
        could finish meanwhile, and a yes would seem to mean an offer that nobody had seen.

        A repeat with a known client id counts as well, although it adds no turn. Whoever sends
        a message again has perhaps not seen its answer, so a yes behind it is asked once more.
        """
        until = asyncio.get_running_loop().time() + seconds
        line = self._lines.setdefault(conversation_id, [])
        ahead, my_turn = len(line), asyncio.Event()
        line.append(my_turn)
        line[0].set()
        try:
            if ahead and meanwhile is not None:
                await meanwhile()
            try:
                async with asyncio.timeout_at(until):
                    await my_turn.wait()
            except TimeoutError:
                raise NotSettled from None
            yield ahead
        finally:
            line.remove(my_turn)
            if line:
                line[0].set()
            else:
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
        openings: Openings,
        rechecks: Rechecks,
        pincodes: Pincodes,
        classifier: Classifier | None,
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
        self._openings = openings
        self._rechecks = rechecks
        self._pincodes = pincodes
        self._classifier = classifier
        self._budget = budget_seconds
        self._queue = TurnQueue()

    # --- Start

    async def start(self, tenant: TenantContext, awb: str) -> Started:
        """Open the chat about this parcel, or show again where it stands."""
        deadline = self._clock.monotonic() + START_SECONDS
        try:
            rows, view = await self._read_parcel(tenant, awb, deadline)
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
        opened = await self._openings.open_chat(tenant, awb, rows, view, deadline=deadline)
        texts = opened.texts
        if opened.outcome is not None:
            told = await take_outcome(self._engine, self._keyring, self._clock, opened.outcome)
            texts = [told] if told else []
        return Started(opened.conversation_id, texts)

    async def _read_parcel(
        self, tenant: TenantContext, awb: str, deadline: float
    ) -> tuple[list[NdrRow], ShipmentView | None]:
        """The failed deliveries, and beside them the parcel itself if it answers in time.

        Only the first read has to succeed, so only its errors count.
        """
        known = await self._openings.has_chat(tenant, awb)
        second = None if known else asyncio.create_task(self._read_for_opt_out(tenant, awb))
        try:
            rows = await self._client.ndrs_for_awb(
                tenant.credential, awb, lane=Lane.START, deadline=deadline
            )
            if not rows:
                return rows, None
            if second is None:
                newest = max(rows, key=lambda row: row.attempted_at)
                if await self._openings.has_chat(tenant, awb, newest.ndr_id):
                    return rows, None
                second = asyncio.create_task(self._read_for_opt_out(tenant, awb))
            await asyncio.wait({second}, timeout=_OPT_OUT_GRACE_SECONDS)
            if second.done():
                return rows, second.result()
            log_event(logger, logging.INFO, "opt_out_not_checked", error_type="slow")
            return rows, None
        finally:
            if second is not None:
                second.cancel()
                await asyncio.gather(second, return_exceptions=True)

    async def _read_for_opt_out(self, tenant: TenantContext, awb: str) -> ShipmentView | None:
        """Did the customer opt out at the courier? None: we do not know.

        Without an answer the chat starts all the same, because every booking reads the parcel
        again. A failed delivery that has a chat is not read for this, because a key has only
        28 calls a minute and a start is often repeated.
        """
        try:
            return await self._client.shipment(
                tenant.credential,
                awb,
                lane=Lane.POLL,  # it may never take the call that somebody else's start needs
                deadline=self._clock.monotonic() + _OPT_OUT_READ_SECONDS,
                attempts=1,
            )
        except TmsReadFailed as error:
            reason = error.failure.value
        except (UnknownCredential, SQLAlchemyError, OSError, TimeoutError) as error:
            reason = type(error).__name__
        log_event(logger, logging.INFO, "opt_out_not_checked", error_type=reason)
        return None

    async def _forget(self, tenant: TenantContext) -> None:
        """Tidying up. If it fails, the caller still has to hear that the key is wrong."""
        try:
            await self._tenants.forget_refused(tenant)
        except (SQLAlchemyError, OSError, TimeoutError) as error:
            log_event(logger, logging.WARNING, "key_not_forgotten", error_type=type(error).__name__)

    # --- A customer message

    async def receive(
        self,
        conversation_id: UUID,
        text: str,
        *,
        source: str,
        button: str | None = None,
        client_event_id: str | None = None,
        seen: int | None = None,
    ) -> list[str]:
        """Only this turn's replies, in order. Raises NotSettled or UnknownConversation.

        `client_event_id` marks a delivery that may be a repeat. Without it, the same text
        again is a new message, because customers do say yes twice.
        With another message behind it, it raises MessageIdReused.
        `seen` is the number of the last message on their screen, for pages that know it.
        `button` is the name of a button whose label goes the way of a typed text.
        """
        words = _Words(text, button=button)
        return await self._take(
            conversation_id, words, understand(text), source, client_event_id, seen, by="rules"
        )

    async def press(
        self,
        conversation_id: UUID,
        button: str,
        *,
        source: str,
        offer_id: UUID | None = None,
        client_event_id: str | None = None,
        seen: int | None = None,
    ) -> list[str]:
        """A tap goes the same way as a message. `offer_id` is the offer beside a yes or no."""
        chosen = BUTTONS[button]
        offer_id = offer_id if button in BOUND else None
        words = _Words(chosen.label, pressed=chosen.means, button=button, offer_id=offer_id)
        return await self._take(
            conversation_id, words, chosen.means, source, client_event_id, seen, by="buttons"
        )

    async def _take(
        self,
        conversation_id: UUID,
        words: _Words,
        heard: Understood,
        source: str,
        client_event_id: str | None,
        seen: int | None,
        *,
        by: str,
    ) -> list[str]:
        received = self._clock.now()
        deadline = self._clock.monotonic() + self._budget
        if heard.stop:
            return await self._stop(
                conversation_id, words, heard, source, client_event_id, deadline, by
            )

        async def hear_early() -> None:
            """Perhaps a yes is being carried out right now. A no may not wait behind it."""
            await self._store.hear_early(
                conversation_id,
                source,
                client_event_id,
                hears=words.beside,
                reads=words.read,
                received=received,
                deadline=deadline,
            )

        async with self._queue.place(conversation_id, self._budget, hear_early) as ahead:
            turn = await self._store.accept(
                conversation_id,
                source,
                words.text,
                heard,
                client_event_id=client_event_id,
                ahead=ahead,
                received=received,
                deadline=deadline,
                by=by,
                hears=words.beside,
                reads=words.read,
                seen=seen,
                button=words.button,
                offer_id=words.offer_id,
            )
            if turn.silent:
                return []
            again = turn.repeats is not None
            texts = await (self._answer_again if again else self._answer)(turn, words)
            # Parts of the answer were checked when they were made, and a STOP overtakes this
            # queue. Nothing may follow its acknowledgement.
            return [] if texts and await self._store.has_stopped(turn) else texts

    async def _stop(
        self,
        conversation_id: UUID,
        words: _Words,
        heard: Understood,
        source: str,
        client_event_id: str | None,
        deadline: float,
        by: str,
    ) -> list[str]:
        """Silence is already stored when we call the TMS, so its trouble changes nothing here."""
        taken = await self._store.take_stop(
            conversation_id,
            source,
            words.text,
            heard,
            client_event_id=client_event_id,
            deadline=deadline,
            by=by,
            button=words.button,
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

    async def _answer(self, turn: Turn, words: _Words, told: list[str] | None = None) -> list[str]:
        """`told` was said before in this turn, so it stands before the answer."""
        told = told or []
        taken_back = False
        for _ in range(_MAX_LOOKS):
            view = await self._store.look(turn)
            if view is None:
                return []
            heard = words.read(view)
            if view.write is not None and view.writing is not None:
                # A write is running, or it ended while nobody was listening.
                if contradicts(view.writing, heard, turn.received) and await self._store.take_back(
                    turn, view.write
                ):
                    taken_back = True
                    continue
                news = await self._finish(turn, view.write)
                if news is None:
                    continue  # we must be silent, or the customer had refused it
                if news.open:
                    # Nobody repeats a message in our own chats, so keep what is new in it.
                    await self._store.keep_draft(
                        turn, view.chat, with_details(view.chat, heard, turn.received)
                    )
                    return told + news.texts
                told = told + news.texts
                if not says_more(view.writing, heard, turn.received):
                    return told + await self._next_question(turn, view.writing, news)
                continue
            view = replace(view, chat=replace(view.chat, taken_back=taken_back))
            replies = await self._act(turn, view, words, heard, told)
            if replies is not None:
                return replies
        raise NotSettled

    async def _act(
        self, turn: Turn, view: View, words: _Words, heard: Understood, told: list[str]
    ) -> list[str] | None:
        """All replies of this turn. None: the chat changed under us, so look again."""
        chat, now, via = view.chat, self._clock.now(), "rules"
        step = decide(chat, heard, saw=turn.saw, received=turn.received, now=now)
        if worth_asking(chat, heard, step):
            guess = await self._ask_model(turn, chat, words, heard)
            if guess is not None:
                proposed = decide(chat, guess, saw=turn.saw, received=turn.received, now=now)
                if not repeats_refusal(chat, heard, proposed, turn.received):
                    via, heard, step = "ai", guess, proposed
        if isinstance(step, CheckPincode):
            step = await self._check_pincode(turn, chat, step)
        if isinstance(step, Silence):
            return told
        if isinstance(step, ShowOutcome):
            return told or await self._repeat_outcome(turn, view)
        if isinstance(step, Book):
            booked = await self._book(turn, view, step)
            return None if booked is None else told + booked
        text = await self._store.apply(turn, chat, step, via=via, heard=heard)
        return None if text is None else [*told, text]

    async def _ask_model(
        self, turn: Turn, chat: Situation, words: _Words, heard: Understood
    ) -> Understood | None:
        """One question to a model, with the masked copy only. None: the rules' answer stands."""
        if words.asked or turn.outbound is None or self._classifier is None:
            return words.guess
        words.asked = True
        safe = SafeInput(chat.last_question or "none", chat.state.value, turn.outbound)
        answer = await self._classifier.classify(safe, turn.deadline - _KEEP_SECONDS)
        await self._store.record_calls(turn, answer.calls)
        if answer.result is not None:
            words.guess = from_model(answer.result, heard, known_day(chat))
        return words.guess

    async def _check_pincode(
        self, turn: Turn, chat: Situation, step: CheckPincode
    ) -> Reply | NewOffer:
        tenant = await self._tenants.load(turn.tenant_id)
        served: bool | None
        try:
            served = await self._pincodes.serviceable(
                tenant, step.draft.pincode or "", deadline=turn.deadline - _KEEP_SECONDS
            )
        except TmsReadFailed:
            served = None
        return after_pincode(chat, step.draft, served)

    async def _repeat_outcome(self, turn: Turn, view: View) -> list[str] | None:
        assert view.outcome is not None  # noqa: S101 - `finished` was read together with it
        text = await take_outcome(self._engine, self._keyring, self._clock, view.outcome)
        if text is None:
            text = await self._store.tell_result(turn, view.chat, view.outcome)
        return None if text is None else [text]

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
            news = await self._finish(turn, answer.outbox_id)
            if news is None:
                return []
            return news.texts + await self._next_question(turn, step.offer.payload, news)
        if answer.reason in _NOT_OURS_TO_ANSWER:
            return []
        if answer.reason in STALE or answer.reason == PAUSED_REASON:
            return None  # the next look sees what changed
        other: Reply | NewOffer = Reply("handover", State.NEEDS_HUMAN, answer.reason)
        if answer.reason in _TIME_IS_OVER and isinstance(step.offer.payload, Reattempt):
            other = reoffer(view.chat, step.offer.payload, self._clock.now())
        said = await self._store.apply(turn, view.chat, other)
        return None if said is None else [said]

    async def _next_question(self, turn: Turn, changed: Payload, news: _Told) -> list[str]:
        """After a new address or payment mode, the delivery itself still needs a yes."""
        if news.open or isinstance(changed, Reattempt):
            return []
        view = await self._store.look(turn)
        if view is None or view.write is not None or action_of(changed) not in view.chat.done:
            return []
        step = after_change(view.chat, changed, self._clock.now())
        if isinstance(step, CheckPincode):
            step = await self._check_pincode(turn, view.chat, step)
        if step is None:
            return []
        text = await self._store.apply(turn, view.chat, step)
        return [text] if text else []

    async def _finish(self, turn: Turn, write: UUID) -> _Told | None:
        """Work on the write until it is proven, then take its one message.

        None: there is nothing to tell. The time budget is the same one the message came with.
        """
        seconds = self._time_left(turn.deadline)
        if seconds >= _WORTH_TRYING_SECONDS:
            done = await self._dispatcher.run(write, lane=Lane.INTERACTIVE, seconds=seconds)
        else:
            done = await self._dispatcher.status(write)
        if turn.source is Source.EVAL and done.state == Ending.REVIEW:
            found = await self._look_again(turn, write)
            if found is not None:
                return found
        if done.resolved:
            text = await take_outcome(self._engine, self._keyring, self._clock, write)
            return _Told([text]) if text else None
        if not await self._store.may_speak(turn):
            return None
        if turn.source is Source.EVAL:
            raise NotSettled(done.tms_wait)
        text = await self._store.say_confirming(turn, write)
        return _Told([text] if text else [], open=True)

    async def _look_again(self, turn: Turn, write: UUID) -> _Told | None:
        """A judge asks for a change that may have worked, but we could not read the parcel.

        We gave up on it, yet nobody knows the truth. So this is still a 503 and no answer,
        and every new message reads once more. None: the TMS answers again and does not show it,
        so a person has to look.
        """
        if not await self._rechecks.is_unread(write, within=_JUDGE_WAITS):
            return None
        checked = await self._rechecks.look(write, lane=Lane.INTERACTIVE, deadline=turn.deadline)
        shown = checked.finding is Finding.UNCHANGED and checked.late
        if checked.finding is Finding.DIFFERENT or shown:
            return None
        if checked.finding is not Finding.PROVEN:
            raise NotSettled(checked.retry_after)
        view = await self._store.look(turn)
        text = None if view is None else await self._store.tell_result(turn, view.chat, write)
        return _Told([text] if text else [])

    async def deliver_news(self) -> int:
        """Bring results to our own chats when the worker proved them later."""
        waiting = await self._store.untold()
        for item in waiting:
            view = await self._store.look(item.turn)
            text = await take_outcome(self._engine, self._keyring, self._clock, item.write)
            if text is None:
                await drop_outcome(self._engine, item.write)
            elif view is not None and view.writing is not None:
                await self._next_question(item.turn, view.writing, _Told([text]))
        return len(waiting)

    async def _answer_again(self, turn: Turn, words: _Words) -> list[str]:
        """The same delivery twice. Never repeat an answer that a later turn made stale."""
        assert turn.repeats is not None  # noqa: S101 - checked by the caller
        if turn.repeats != turn.number:
            return []
        said, result_of, offer_id = await self._store.said_in(turn, turn.repeats)
        view = await self._store.look(turn) if result_of is not None else None
        if result_of is None or view is None:
            return said or await self._answer(turn, words)
        # Only a result was told. Something may have failed before the rest of the answer.
        heard = words.read(view)
        if words.button in BOUND:
            heard = words.beside(result_of, None, offer_id)
        if says_more(result_of, heard, turn.received):
            return await self._answer(turn, words, said)
        return said + await self._next_question(turn, result_of, _Told(said))

    def _time_left(self, deadline: float) -> float:
        return deadline - self._clock.monotonic()
