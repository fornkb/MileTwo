"""Choose the next step of a chat. Plain rules on plain data: no database, no network, no clock.

The order of the checks is the policy. STOP and human ownership are handled before this.
Only `Book` can lead to a write, and only for the offer that is on the customer's screen.
"""

from dataclasses import dataclass, replace
from datetime import date, datetime
from uuid import UUID

from app.agent.states import State
from app.core.rules import Reattempt, Slot
from app.language.dates import Fit, make_offer, resolve_day
from app.language.types import Language, Note, Understood, Want

# The desk was asked only because the chat got stuck. A clear request may still continue it.
_AI_MAY_RESUME = frozenset({"unclear", "no_reply", "too_far"})
_FIT_TEMPLATE = {Fit.SUNDAY: "sunday", Fit.TOO_FAR: "too_far", Fit.SLOT_OVER: "slot_over"}
# These need flows that arrive in phase 4. Until then the desk takes them.
_FOR_THE_DESK = frozenset({Want.HUMAN, Want.ADDRESS, Want.PAY_ONLINE, Want.RETURN})


@dataclass(frozen=True, slots=True)
class Draft:
    """What we know so far. A withdrawn offer becomes the draft, so "morning" still works."""

    day: date | None = None
    slot: Slot | None = None
    note: Note | None = None


@dataclass(frozen=True, slots=True)
class PendingOffer:
    id: UUID
    digest: str
    shown_turn: int
    payload: Reattempt


@dataclass(frozen=True, slots=True)
class Situation:
    """The chat as it was read under its lock. `version` proves later that nothing changed."""

    version: int
    state: State
    language: Language
    offer: PendingOffer | None = None
    draft: Draft = Draft()
    finished: bool = False  # a verified booking or return exists for this failed delivery
    booked: Reattempt | None = None
    case_open: bool = True
    superseded: bool = False  # a newer failed delivery of this parcel has its own chat
    unclear_turns: int = 0
    last_question: str | None = None
    reason: str | None = None  # why the desk was asked
    taken_back: bool = False  # this very message took back a booking that was not sent yet


@dataclass(frozen=True, slots=True)
class Reply:
    """Say something that books nothing.

    An offer can only be confirmed while the chat awaits confirmation. So a reply that moves
    the chat to any other state withdraws the offer and keeps its details as the draft.
    """

    template: str
    state: State
    reason: str | None = None
    draft: Draft | None = None
    unclear: bool = False
    about: Reattempt | None = None  # the date and slot that the text names


@dataclass(frozen=True, slots=True)
class NewOffer:
    """Show an exact date and slot. It replaces any earlier offer."""

    template: str
    payload: Reattempt


@dataclass(frozen=True, slots=True)
class Book:
    offer: PendingOffer


@dataclass(frozen=True, slots=True)
class ShowOutcome:
    """Repeat the verified result of the finished write."""


@dataclass(frozen=True, slots=True)
class Silence:
    pass


Step = Reply | NewOffer | Book | ShowOutcome | Silence


def decide(
    chat: Situation, heard: Understood, *, saw: int, received: datetime, now: datetime
) -> Step:
    """The first match wins.

    `saw` is the last turn whose answer the customer can have read before writing this.
    `received` fixes what "tomorrow" meant, and `now` what is still valid.
    """
    if chat.superseded:
        return Reply("already_handled", chat.state, chat.reason)
    if chat.finished:
        return _after_outcome(chat, heard, received)
    resumes = chat.reason in _AI_MAY_RESUME and heard.names_time
    if chat.state is State.NEEDS_HUMAN and not resumes:
        return Reply("handover", State.NEEDS_HUMAN, chat.reason)
    if not chat.case_open:
        ended = chat.state is State.CLOSED
        return Reply(
            "already_handled", State.CLOSED if ended else State.NEEDS_HUMAN, "case_not_open"
        )
    if heard.empty:
        return _ask_again(chat)
    if heard.want in _FOR_THE_DESK and not (heard.want is Want.RETURN and heard.names_time):
        return Reply("handover", State.NEEDS_HUMAN, f"wants_{heard.want}")
    if chat.offer is not None and _agrees(chat.offer, heard, received):
        if chat.offer.shown_turn <= saw:
            return Book(chat.offer)
        return _ask_again(chat)  # two quick messages: this yes was sent before the offer
    doubtful_no = chat.taken_back and heard.no and heard.unknown  # "don't cancel", "no reply?"
    if heard.names_time or heard.note or doubtful_no:
        return _offer(chat, heard, received, now)
    if heard.no and (chat.offer is not None or not heard.abuse):
        known = chat.offer is not None or chat.draft != Draft()
        return Reply("ask_change" if known else "ask_when", State.COLLECTING)
    if heard.want is Want.DISCOUNT:
        if chat.offer is None:
            return Reply("no_promise", State.COLLECTING)
        return Reply("no_promise_offer", State.AWAITING_CONFIRMATION, about=chat.offer.payload)
    if heard.yes and chat.offer is None and not heard.unknown:
        return Reply("ask_when", State.COLLECTING)  # a yes to nothing in particular
    if heard.abuse and not heard.yes:
        if chat.state is State.CLOSED:
            return Silence()  # we already said goodbye
        return Reply("close_politely", State.CLOSED)
    if heard.thanks and not heard.unknown:
        if chat.state is State.CLOSED:
            return Reply("thanks", State.CLOSED)
        return _ask_again(chat)
    return _unclear(chat)


def reoffer(chat: Situation, expired: Reattempt, now: datetime) -> NewOffer:
    """The confirmed time passed while we were talking. Offer the next one, never book it."""
    offer = make_offer(expired.date, expired.slot, now)
    payload = expired.model_copy(update={"date": offer.date, "slot": offer.slot})
    return NewOffer("slot_over", payload)


def known_details(chat: Situation) -> Draft:
    if chat.offer is None:
        return chat.draft
    payload = chat.offer.payload
    return Draft(payload.date, payload.slot, payload.note or None)


def _agrees(offer: PendingOffer, heard: Understood, received: datetime) -> bool:
    """A yes that changes nothing.

    "Yes, tomorrow evening" is still a yes when that is exactly what we offered.
    """
    only_repeats = replace(heard, day=None, slot=None).plain_yes
    return only_repeats and _same_time(offer.payload, heard, received)


def _same_time(payload: Reattempt, heard: Understood, received: datetime) -> bool:
    """True also when no time is named at all."""
    same_day = heard.day is None or resolve_day(heard.day, received) == payload.date
    return same_day and heard.slot in (None, payload.slot)


def _offer(chat: Situation, heard: Understood, received: datetime, now: datetime) -> Step:
    """Every new detail makes a new offer from what we already know."""
    known = known_details(chat)
    day = known.day if heard.day is None else resolve_day(heard.day, received)
    beyond = heard.day is not None and heard.day.beyond
    slot, note = heard.slot or known.slot, heard.note or known.note
    if day is None and slot is None and not beyond:
        return Reply("ask_when", State.COLLECTING, draft=Draft(note=note))
    offer = make_offer(day, slot, now, beyond=beyond)
    if offer.fit is Fit.TOO_FAR and heard.day is not None and chat.last_question == "too_far":
        return Reply("handover", State.NEEDS_HUMAN, "too_far")  # the customer insists
    complete = day is not None and slot is not None and offer.fit is Fit.AS_ASKED
    template = _FIT_TEMPLATE.get(offer.fit, "confirm_slot" if complete else "propose_slot")
    return NewOffer(template, Reattempt(date=offer.date, slot=offer.slot, note=note or ""))


def _ask_again(chat: Situation) -> Reply:
    if chat.offer is not None:
        return Reply("confirm_slot", State.AWAITING_CONFIRMATION, about=chat.offer.payload)
    return Reply("ask_when", State.COLLECTING)


def _unclear(chat: Situation) -> Reply:
    """Ask once. The second time in a row a person takes it."""
    if chat.unclear_turns >= 1:
        return Reply("handover", State.NEEDS_HUMAN, "unclear")
    if chat.offer is not None:
        return Reply(
            "unclear_offer",
            State.AWAITING_CONFIRMATION,
            unclear=True,
            about=chat.offer.payload,
        )
    return Reply("unclear", State.COLLECTING, unclear=True)


def _after_outcome(chat: Situation, heard: Understood, received: datetime) -> Step:
    """Nothing here may start a second booking. The TMS would accept one (E4)."""
    if _asks_for_change(chat, heard, received):
        if chat.booked is None:
            return Reply("already_handled", State.NEEDS_HUMAN, "change_after_outcome")
        return Reply("change_to_desk", State.NEEDS_HUMAN, "change_after_outcome", about=chat.booked)
    if heard.abuse:
        return Reply("close_politely", chat.state, chat.reason)
    if heard.thanks and not (heard.yes or heard.unknown):
        return Reply("thanks", chat.state, chat.reason)
    return ShowOutcome()


def _asks_for_change(chat: Situation, heard: Understood, received: datetime) -> bool:
    if heard.no_thanks:
        return False  # the booking stands, and nothing else is needed
    if chat.booked is not None:
        return contradicts(chat.booked, heard, received)
    return heard.names_time or heard.note is not None or heard.no or _has_a_wish(heard)


def contradicts(payload: Reattempt, heard: Understood, received: datetime) -> bool:
    """The message may want something else than this booking.

    In doubt the answer is yes. Then we ask again, which is better than a booking that was
    refused. "Tomorrow evening, not morning" repeats a booking for tomorrow evening.
    """
    same_time = _same_time(payload, heard, received)
    repeated = same_time and heard.day is not None and heard.slot is not None
    other_note = heard.note is not None and heard.note != payload.note
    return not same_time or other_note or _has_a_wish(heard) or (heard.no and not repeated)


def _has_a_wish(heard: Understood) -> bool:
    return heard.want not in (None, Want.DISCOUNT)
