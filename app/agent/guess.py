"""When to ask a model, and what its answer may mean.

The rules read every message first. A model is asked only when they met words they do not
know and had no better answer than a question. Its answer becomes the same facts that the
rules produce, marked as guessed. So it can lead to an offer, but never to a yes or a STOP.
"""

from datetime import date, datetime, timedelta

from app.agent.policy import asked_for
from app.agent.states import State
from app.agent.steps import NewOffer, Reply, Situation, Step
from app.ai.types import Classified, Intent
from app.core.rules import AddressChange, Reattempt, Slot
from app.language.dates import resolve_day
from app.language.types import DayWords, Language, Note, Understood, Want

_OFFSETS = {"today": 0, "tomorrow": 1, "day_after_tomorrow": 2, "in_3_days": 3}
_WEEKDAYS = {name: n for n, name in enumerate(("mon", "tue", "wed", "thu", "fri", "sat", "sun"))}
_NOTES: dict[str, Note] = {
    "call_before": "CALL BEFORE ARRIVAL",
    "hand_to_family": "HAND TO FAMILY AT HOME",
    "leave_with_security": "LEAVE WITH SECURITY",
}
_WANTS = {
    Intent.FIX_ADDRESS: Want.ADDRESS,
    Intent.PAY_ONLINE: Want.PAY_ONLINE,
    Intent.RETURN_ORDER: Want.RETURN,
    Intent.NOT_ORDERED: Want.NOT_ORDERED,
    Intent.ASK_DISCOUNT_OR_REFUND: Want.DISCOUNT,
    Intent.WANT_HUMAN: Want.HUMAN,
}
_LANGUAGES = {
    "en": Language.ENGLISH,
    "hinglish": Language.HINGLISH,
    "hi": Language.HINDI,
    "ta": Language.TAMIL,
}


def is_address_talk(chat: Situation) -> bool:
    """Address collection and confirmation never leave this app."""
    confirming = chat.offer is not None and isinstance(chat.offer.payload, AddressChange)
    return confirming or asked_for(chat) is not None


def worth_asking(chat: Situation, heard: Understood, step: Step) -> bool:
    """True when the rules are stuck, not when they are merely polite."""
    if not heard.unknown or heard.address is not None or is_address_talk(chat):
        return False
    if chat.finished or chat.state is State.NEEDS_HUMAN or isinstance(step, NewOffer):
        return False
    return isinstance(step, Reply) and step.reason in (None, "unclear")


def repeats_refusal(chat: Situation, heard: Understood, proposed: Step, received: datetime) -> bool:
    """Compare the resolved offer, including any day or slot carried over from the draft."""
    if not isinstance(proposed, NewOffer) or not isinstance(proposed.payload, Reattempt):
        return False
    new = proposed.payload
    if any(resolve_day(day, received) == new.date for day in heard.refused_days):
        return True
    old = chat.offer.payload if chat.offer else None
    return heard.no and isinstance(old, Reattempt) and old.date == new.date and old.slot == new.slot


def from_model(said: Classified, heard: Understood, shown_day: date | None) -> Understood:
    """`heard` is what the rules read. A fixed instruction that they found stays."""
    intent = said.intent
    day = None if said.talks_about_past else _day(said, shown_day)
    slot = None if said.slot == "none" else Slot(said.slot)
    # The rules read a refusal. A model that sees a wish for a delivery in it needs a day for that.
    refused = intent is Intent.RESCHEDULE and heard.no and day is None and slot is None
    # They named a day that the rules could not settle. The model has to name it, or we ask.
    left = (heard.day_unclear or heard.time_left_out) and day is None
    return Understood(
        guessed=True,
        yes=intent is Intent.YES,
        no=intent is Intent.NO,
        day=day,
        slot=slot,
        note=_NOTES.get(said.courier_note) or heard.note,
        want=_WANTS.get(intent),
        abuse=intent is Intent.ABUSE,
        off_topic=intent is Intent.OFF_TOPIC,
        maybe_stop=intent is Intent.OPT_OUT,
        unknown=(refused or left or intent is Intent.UNCLEAR) and day is None and slot is None,
        deliver=intent is Intent.RESCHEDULE and not (refused or left),
        never_came=said.says_courier_never_came or heard.never_came,
        only_past=(heard.only_past or said.talks_about_past) and day is None and slot is None,
        day_unclear=left,  # so the day from before does not come back
        refused_days=heard.refused_days,
        odd_note=heard.odd_note,
        condition=heard.condition,
        language=heard.language or _LANGUAGES[said.language],
    )


def _day(said: Classified, shown_day: date | None) -> DayWords | None:
    if said.day == "relative_to_proposal":
        if shown_day is None:
            return None
        after = shown_day + timedelta(days=1)  # "the day after that"
        return DayWords(day=after.day, month=after.month)
    if said.day == "later":
        return DayWords(beyond=True)
    if said.day in _OFFSETS:
        return DayWords(offset=_OFFSETS[said.day])
    if said.day in _WEEKDAYS:
        return DayWords(weekday=_WEEKDAYS[said.day])
    return None
