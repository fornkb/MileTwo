"""The words that the decision rules use: what they look at, and what they can answer.

Plain data. Address parts never appear in a repr, because a repr can end up in a log.
"""

from dataclasses import dataclass, field, replace
from datetime import date
from uuid import UUID

from app.agent.states import State
from app.core.rules import AddressChange, Payload, Reattempt, Slot
from app.language.types import Language, Note
from app.tms.types import Action

ALL_ACTIONS = frozenset(Action) - {Action.OPT_OUT}


@dataclass(frozen=True, slots=True)
class Draft:
    """What we know so far. It survives an offer, a refused offer and a restart.

    So "morning" still works after a no, and a day that came with an address is not lost.
    """

    day: date | None = None
    slot: Slot | None = None
    note: Note | None = None
    house: str | None = field(default=None, repr=False)
    landmark: str | None = field(default=None, repr=False)
    city: str | None = field(default=None, repr=False)  # only if the customer named one
    pincode: str | None = field(default=None, repr=False)
    refused_pins: int = 0

    @property
    def names_time(self) -> bool:
        return self.day is not None or self.slot is not None

    @property
    def names_place(self) -> bool:
        return bool(self.house or self.landmark or self.pincode)

    def without_place(self) -> "Draft":
        """The customer gave the new address up."""
        return replace(self, house=None, landmark=None, city=None, pincode=None)

    @property
    def place_complete(self) -> bool:
        return bool(self.house and self.landmark and self.pincode)


@dataclass(frozen=True, slots=True)
class PendingOffer:
    id: UUID
    digest: str
    shown_turn: int
    payload: Payload
    agreed_turn: int | None = None  # the customer's yes to an offer that a person made


@dataclass(frozen=True, slots=True)
class Situation:
    """The chat as it was read under its lock. `version` proves later that nothing changed."""

    version: int
    state: State
    language: Language
    brand: str = ""
    city: str | None = None  # of the order
    payment_mode: str = "COD"
    actions: frozenset[Action] = ALL_ACTIONS  # what this brand allows
    languages: frozenset[Language] = frozenset(Language)
    tone: str = "friendly"
    offer: PendingOffer | None = None
    draft: Draft = Draft()
    done: frozenset[Action] = frozenset()  # changes that the TMS already proved for this case
    finished: bool = False  # a verified booking or return exists for this failed delivery
    booked: Payload | None = None
    case_open: bool = True
    superseded: bool = False  # a newer failed delivery of this parcel has its own chat
    unclear_turns: int = 0
    redirects: int = 0
    last_question: str | None = None
    reason: str | None = None  # why the desk was asked
    taken_back: bool = False  # this very message took back a booking that was not sent yet

    @property
    def paid(self) -> bool:
        """Only a finished payment counts. A payment link is no proof (E7)."""
        return self.payment_mode == "PREPAID"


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
    redirect: bool = False
    about: Payload | None = None  # what the text names, for example the offer shown again
    lead: str | None = None  # a sentence that stands before the question
    pincode: str | None = field(default=None, repr=False)
    wish: Draft | None = None  # the time that they want now, although the result is fixed


@dataclass(frozen=True, slots=True)
class NewOffer:
    """Show the exact payload that a later yes would send. It replaces any earlier offer."""

    template: str
    payload: Payload
    draft: Draft | None = None
    lead: str | None = None


@dataclass(frozen=True, slots=True)
class CheckPincode:
    """The address is complete. Ask the TMS about the pincode, then call `after_pincode`."""

    draft: Draft


@dataclass(frozen=True, slots=True)
class Book:
    offer: PendingOffer


@dataclass(frozen=True, slots=True)
class ShowOutcome:
    """Repeat the verified result of the finished write."""


@dataclass(frozen=True, slots=True)
class Silence:
    pass


Step = Reply | NewOffer | CheckPincode | Book | ShowOutcome | Silence


def known_details(chat: Situation) -> Draft:
    if chat.offer is None:
        return chat.draft
    return with_payload(chat.draft, chat.offer.payload)


def with_payload(draft: Draft, payload: Payload) -> Draft:
    """An offer that was refused or replaced leaves its details behind."""
    if isinstance(payload, Reattempt):
        return replace(draft, day=payload.date, slot=payload.slot, note=payload.note or None)
    if isinstance(payload, AddressChange):
        return replace(
            draft,
            house=payload.line1,
            landmark=payload.landmark,
            city=payload.city,
            pincode=payload.pincode,
        )
    return draft
