"""What one customer message can mean. Facts only: nothing here decides or books anything."""

from dataclasses import dataclass, field
from enum import StrEnum
from typing import Literal

from app.core.rules import Slot

Note = Literal["CALL BEFORE ARRIVAL", "HAND TO FAMILY AT HOME", "LEAVE WITH SECURITY"]


class Language(StrEnum):
    """The values stored in conversations.language and allowed per brand."""

    ENGLISH = "en"
    HINDI = "hi"
    HINGLISH = "hi-Latn"
    TAMIL = "ta"


class Want(StrEnum):
    """A request that is not about the time of a delivery."""

    HUMAN = "human"
    ADDRESS = "address"
    PAY_ONLINE = "pay_online"
    RETURN = "return"  # does not want the parcel
    NOT_ORDERED = "not_ordered"  # says they never ordered it. We offer the same return
    DISCOUNT = "discount"  # also refund, cashback, free delivery


@dataclass(frozen=True, slots=True)
class DayWords:
    """The day as the customer named it, before any arithmetic. Exactly one form is set."""

    offset: int | None = None  # today 0, tomorrow 1, "in three days" 3
    weekday: int | None = None  # Monday 0
    day: int | None = None  # "24 Dec" or "24 tarikh"
    month: int | None = None  # only together with `day`
    year: int | None = None  # only together with `month`
    beyond: bool = False  # "next week": later than we can book, without a date
    month_end: bool = False  # the last day of this month


@dataclass(frozen=True, slots=True)
class AddressParts:
    """What a customer told us about an address, already cleaned. Never print or log it.

    These strings are shown for confirmation and sent to the TMS exactly as they are here.
    """

    house: str | None = field(default=None, repr=False)  # becomes line1
    landmark: str | None = field(default=None, repr=False)
    city: str | None = field(default=None, repr=False)  # only if the customer names one
    pincode: str | None = field(default=None, repr=False)  # six ASCII digits, the first not 0
    bad_pincode: bool = False  # meant as a pincode, but with the wrong number of digits
    pin_digits: int | None = field(default=None, compare=False)  # how many it had then


@dataclass(frozen=True, slots=True)
class Understood:
    """What was recognised. The fields are independent, so a mixed message sets several."""

    stop: bool = False  # a clear wish for no more messages. Beats everything else
    empty: bool = False  # nothing left after normalising, or only punctuation
    yes: bool = False  # holds a word or sign of agreement
    no: bool = False
    day: DayWords | None = None  # only a wish for the future, never a past day
    slot: Slot | None = None
    note: Note | None = None
    want: Want | None = None
    thanks: bool = False
    no_thanks: bool = False  # only "no" and "thank you", without a day, a wish or a verb
    abuse: bool = False
    unknown: bool = False  # holds words that the rules cannot place
    language: Language | None = None  # None: too short to tell, so keep the current one
    deliver: bool = False  # "deliver it again": wants the parcel, whether or not a time is named
    off_topic: bool = False  # clearly about something else, and nothing about the delivery
    never_came: bool = False  # says that no courier came. Noted for the client
    only_past: bool = False  # a story about what happened, without a wish or a question
    day_unclear: bool = False  # names a day, but we cannot tell which one is wanted
    refused_days: tuple[DayWords, ...] = ()  # "not tomorrow"
    time_left_out: bool = False  # a day or slot that we cannot place, or two slots
    odd_note: bool = False  # an instruction for the courier that no fixed note covers
    foreign: bool = False  # written in a script that we cannot read
    # "Friday" in "Friday 22 Dec". Whether both can be true depends on the date.
    other_days: tuple[DayWords, ...] = ()
    # Beside a time or a wish: "after 11 pm", "but call me". No offer of ours can hold this.
    condition: bool = False
    # "Yes, but ...". Only tells a reservation from words that we merely do not know.
    reserved: bool = False
    address: AddressParts | None = field(default=None, repr=False)  # see address.py
    # Set only from a model's answer. A model can never agree to an offer or record a STOP.
    guessed: bool = False
    maybe_stop: bool = False

    @property
    def names_time(self) -> bool:
        return self.day is not None or self.slot is not None

    @property
    def plain_yes(self) -> bool:
        """Agreement and nothing else. One word that we cannot place is enough to say no here."""
        return self.yes and not (
            self.stop
            or self.guessed
            or self.no
            or self.names_time
            or self.note
            or self.want
            or self.abuse
            or self.unknown
            or self.reserved
            or self.off_topic
            or self.odd_note
            or self.condition
            or self.foreign
            or self.address
        )
