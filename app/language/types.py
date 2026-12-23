"""What one customer message can mean. Facts only: nothing here decides or books anything."""

from dataclasses import dataclass
from enum import StrEnum
from typing import Literal

from app.core.rules import Slot

Note = Literal["CALL BEFORE ARRIVAL", "HAND TO FAMILY AT HOME"]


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
    RETURN = "return"  # does not want the parcel, or never ordered it
    DISCOUNT = "discount"  # also refund, cashback, free delivery


@dataclass(frozen=True, slots=True)
class DayWords:
    """The day as the customer named it, before any arithmetic. Exactly one form is set."""

    offset: int | None = None  # today 0, tomorrow 1, "in three days" 3
    weekday: int | None = None  # Monday 0
    day: int | None = None  # "24 Dec" or "24 tarikh"
    month: int | None = None  # only together with `day`
    beyond: bool = False  # "next week": later than we can book, without a date


@dataclass(frozen=True, slots=True)
class Understood:
    """What the rules recognised. The fields are independent, so a mixed message sets several."""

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

    @property
    def names_time(self) -> bool:
        return self.day is not None or self.slot is not None

    @property
    def plain_yes(self) -> bool:
        """Agreement and nothing else. One word that we cannot place is enough to say no here."""
        return self.yes and not (
            self.stop
            or self.no
            or self.names_time
            or self.note
            or self.want
            or self.abuse
            or self.unknown
        )
