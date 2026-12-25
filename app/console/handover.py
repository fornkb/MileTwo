"""The handover card: what a person needs to know before they answer. No model is involved.

Everything follows from stored state. Address parts are only named, never shown. The
suggested reply is one of our own templates in the language of the chat, and it passes the
same promise check as every text that we send.
"""

from dataclasses import dataclass, replace
from datetime import date as Day
from datetime import datetime
from typing import Any

from pydantic import BaseModel
from sqlalchemy import Row

from app.agent.steps import Draft
from app.agent.wording import outcome_text, safe_brand
from app.console.queue import why_a_person
from app.console.timeline import (
    NOT_VERIFIED,
    SAYS_NOBODY_CAME,
    Offer,
    Write,
    uncertain,
    why,
)
from app.core.proposals import Ended
from app.core.rules import Reattempt, Slot, why_not_now
from app.language.texts import placeholders, say, say_date, say_slot
from app.language.types import Language
from app.outbox.settle import PROVEN_LATE, Ending
from app.safety.promises import find_promise
from app.tms.types import Action

# What to say next for each reason. The rest follows from what is still missing.
_REPLIES = {
    "no_reply": "reminder",
    "maybe_opt_out": "maybe_stop",
    "off_topic": "redirect",
    "action_not_allowed": "action_unavailable",
    "asks_refund": "no_discount",
    "case_not_open": "already_handled",
    "not_done": "not_changed_yet",
}
_WISHES = {
    "recipient_changed": "Not known. Another person gets this parcel now.",
    "asks_refund": "Money back after a return. We never promise that here.",
    "maybe_opt_out": "Perhaps no more messages.",
    "wants_human": "A person.",
    "courier_instruction": "A special instruction for the courier.",
    "action_not_allowed": "Something that this brand does not allow here.",
    "second_change": "Another change of something that was already changed once.",
}
_CHECK_FIRST = "Proof from the courier’s record"
_YES = "The customer’s yes"


class SuggestedReply(BaseModel):
    template: str
    language: str
    text: str
    english: str
    as_offer: bool  # it asks for a yes, so make it as an offer. A plain message books nothing


class HandoverCard(BaseModel):
    needs_person: bool
    why: str | None
    wants: str
    have: list[str]
    missing: list[str]
    tried: list[str]
    suggested_reply: SuggestedReply | None
    day: Day | None  # what the customer named, to fill in a form
    slot: str | None


_UNTOLD = ("done_after_takeover", PROVEN_LATE)  # it is done, and the customer has not heard it


@dataclass(frozen=True, slots=True)
class Known:
    """What the card is made from. `chat` is None while nobody has written yet."""

    case: Row[Any]
    chat: Row[Any] | None
    needs_person: bool
    newer_failure: bool
    opted_out: bool
    draft: Draft
    offer: Offer | None  # still open
    last_offer: Offer | None  # the newest one, open or not
    writes: list[Write]  # oldest first
    late_wish: tuple[Day | None, str | None]  # the time that they named after the result
    tone: str
    now: datetime

    @property
    def reason(self) -> str | None:
        return None if self.chat is None else self.chat.unresolved_reason

    @property
    def last_write(self) -> Write | None:
        return next((w for w in reversed(self.writes) if w.action is not Action.OPT_OUT), None)

    @property
    def unclear_write(self) -> Write | None:
        """The TMS has to be read before anything else is promised."""
        open_ones = (w for w in self.writes if w.action is not Action.OPT_OUT)
        return next((w for w in open_ones if not w.settled or uncertain(w)), None)


def handover_card(known: Known) -> HandoverCard:
    known = _without_refused_time(known)
    return HandoverCard(
        needs_person=known.needs_person,
        why=_why(known) if known.needs_person else None,
        wants=" ".join(filter(None, [_wants(known), _did_not_want(known)])),
        have=_have(known),
        missing=_missing(known),
        tried=[why(write) for write in known.writes],
        suggested_reply=_suggestion(known),
        day=known.draft.day,
        slot=known.draft.slot,
    )


def _why(known: Known) -> str:
    review = next((w for w in reversed(known.writes) if w.state == "REVIEW"), None)
    chat = known.chat
    return why_a_person(
        known.reason,
        in_review=None if review is None else review.failure or "unresolved",
        newer_failure=known.newer_failure,
        operator=chat.operator_id if chat is not None and chat.owner == "HUMAN" else None,
    )


def _wants(known: Known) -> str:
    draft, write = known.draft, known.last_write
    if known.opted_out:
        return "No more messages."
    if known.reason == "recipient_changed":
        return _WISHES[known.reason]
    if known.unclear_write is not None:
        return _wish(known.unclear_write)
    if known.offer is not None and known.offer.agreed_turn is None:
        return f"Probably: {known.offer.what}."
    if known.reason == "change_after_outcome":
        time = _time(*known.late_wish)
        return f"A different time: {time}." if time else "Another change after the result."
    if known.reason in _WISHES:
        return _WISHES[known.reason]
    if draft.names_place:
        return "Delivery to a new address."
    if draft.names_time:
        return "A new delivery."
    if write is not None:
        return _wish(write)
    if known.chat is None or known.chat.last_inbound_at is None:
        return "Not known. They have not written yet."
    return "Not clear. Read the last messages."


def _wish(write: Write) -> str:
    if write.action is Action.REATTEMPT:
        return f"A {write.what}."
    if write.action is Action.ADDRESS:
        return "Delivery to a new address."
    return f"{write.what[0].upper()}{write.what[1:]}."


def _time(day: Day | None, slot: str | None) -> str:
    named = None if day is None else say_date(day, Language.ENGLISH)
    return ", ".join(filter(None, [named, slot]))


def _did_not_want(known: Known) -> str | None:
    """The person should not offer the same thing again."""
    last = known.last_offer
    if known.opted_out or last is None or not last.ended:
        return None
    if last.ended_by == Ended.DECLINED:
        return f"They said no to the last offer: {last.what}."
    if last.ended_by == Ended.CHANGED:
        return f"They asked for something else than the last offer: {last.what}."
    return None


def _without_refused_time(known: Known) -> Known:
    """After a no to a day and slot, that time is no wish any more, so nobody suggests it."""
    last, draft = known.last_offer, known.draft
    if last is None or last.ended_by not in (Ended.DECLINED, Ended.CHANGED):
        return known
    payload = last.payload
    if not isinstance(payload, Reattempt) or (payload.date, payload.slot) != (
        draft.day,
        draft.slot,
    ):
        return known
    return replace(known, draft=replace(draft, day=None, slot=None))


def _have(known: Known) -> list[str]:
    draft = known.draft
    facts = []
    if known.offer is not None and known.offer.agreed_turn is not None:
        facts.append(_YES)
    if known.reason == "change_after_outcome":  # the old time is no wish any more
        draft = replace(draft, day=None, slot=None)
    if draft.day is not None:
        facts.append(f"Day: {say_date(draft.day, Language.ENGLISH)}")
    if draft.slot is not None:
        facts.append(f"Time of day: {say_slot(draft.slot, Language.ENGLISH)}")
    if draft.note:
        facts.append(f"Note for the courier: {draft.note.lower()}")
    given = {"house number": draft.house, "landmark": draft.landmark, "pincode": draft.pincode}
    facts += [f"New {part}" for part, value in given.items() if value]
    facts.append(f"Payment: {known.case.payment_mode}")
    if known.chat is not None and known.chat.attempt_disputed_at is not None:
        facts.append(f"{SAYS_NOBODY_CAME}. {NOT_VERIFIED}")
    return facts


def _missing(known: Known) -> list[str]:
    draft = known.draft
    if known.opted_out:
        return []
    if known.reason == "recipient_changed":
        return ["Your check of the recipient"]
    if known.unclear_write is not None:
        return [_CHECK_FIRST]
    if known.offer is not None:
        return [_YES] if known.offer.agreed_turn is None else []
    if known.chat is None or known.chat.last_inbound_at is None:
        return ["Any reply"]
    if known.chat.state in ("RESOLVED", "CLOSED") and not known.needs_person:
        return []
    if draft.names_place:
        parts = {"House number": draft.house, "Landmark": draft.landmark, "Pincode": draft.pincode}
        return [part for part, value in parts.items() if not value] or [_YES]
    if _done(known) is not None:
        return []
    times = {"Day": draft.day, "Time of day": draft.slot}
    return [part for part, value in times.items() if value is None] or [_YES]


def _done(known: Known) -> Write | None:
    """The verified change after which the customer still has to hear something."""
    write = known.last_write
    return write if write is not None and write.state == "SUCCEEDED" else None


def _suggestion(known: Known) -> SuggestedReply | None:
    chat = known.chat
    if chat is None or known.opted_out or chat.state == "OPTED_OUT":
        return None
    language = Language(chat.language or Language.ENGLISH)
    done = _done(known)
    if known.unclear_write is None and known.reason in _UNTOLD and done is not None:
        about = (done.action, done.payload, Ending.SUCCEEDED)
        told, text = outcome_text(*about, language)
        return _checked(told, language, text, outcome_text(*about, Language.ENGLISH)[1])
    template = _template(known)
    if template is None:
        return None
    english = _words(known, template, Language.ENGLISH)
    return _checked(template, language, _words(known, template, language), english)


def _words(known: Known, template: str, language: Language) -> str:
    values = {}
    if "brand" in placeholders(template):
        values["brand"] = safe_brand(known.case.brand)
    if template == "confirm_slot":
        day, slot = known.draft.day, known.draft.slot
        assert day is not None  # noqa: S101 - checked by _template
        assert slot is not None  # noqa: S101
        values |= {"date": say_date(day, language), "slot": say_slot(slot, language)}
    return say(template, language, tone=known.tone, **values)


def _template(known: Known) -> str | None:
    draft = known.draft
    if known.unclear_write is not None:
        return "needs_human"
    if known.reason in _REPLIES:
        return _REPLIES[known.reason]
    if not known.needs_person or known.offer is not None:
        return None  # the automation answers, or the customer has to
    if _done(known) is not None and not draft.names_place:
        return "already_handled" if known.reason == "change_after_outcome" else None
    if draft.names_place:
        asks = (("ask_house", draft.house), ("ask_landmark", draft.landmark))
        return next((ask for ask, value in (*asks, ("ask_pin", draft.pincode)) if not value), None)
    if known.reason == "city_unknown":
        return "ask_address"
    return "confirm_slot" if _bookable(draft.day, draft.slot, known.now) else "ask_when"


def _bookable(day: Any, slot: Slot | None, now: datetime) -> bool:
    if day is None or slot is None:
        return False
    return why_not_now(Reattempt(date=day, slot=slot), now) is None


def _checked(template: str, language: Language, text: str, english: str) -> SuggestedReply | None:
    if find_promise(text) is not None:
        return None
    return SuggestedReply(
        template=template,
        language=language,
        text=text,
        english=english,
        as_offer=template == "confirm_slot",
    )
