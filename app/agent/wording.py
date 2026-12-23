"""Turn a decision into the exact words for the customer. Fixed templates, never free text."""

from app.agent.policy import Reply
from app.core.rules import Payload, Reattempt
from app.language.opening import opening_language
from app.language.texts import say, say_date, say_slot
from app.language.types import Language
from app.outbox.settle import Ending
from app.tms.types import Action

_NOTES = {"CALL BEFORE ARRIVAL": "note_call", "HAND TO FAMILY AT HOME": "note_family"}
_EXTRA_LINES = {Language.ENGLISH: "english_line", Language.HINGLISH: "hinglish_line"}
_DONE = {
    Action.RTO: "return_confirmed",
    Action.ADDRESS: "address_updated",
    Action.PAYMENT_MODE: "prepaid_requested",
}

_NOT_DONE = {
    Ending.FAILED: "choose_again",
    Ending.CANCELLED: "not_booked_yet",
    Ending.REVIEW: "needs_human",
}


def opener(
    brand: str, reason_code: str, preferred: str | None, city: str | None
) -> tuple[Language, str, str]:
    """Language, template name and text of the first message."""
    language, extra = opening_language(preferred, city)
    key = "opener_not_reachable" if reason_code == "CUSTOMER_NOT_REACHABLE" else "opener_other"
    text = say(key, language, brand=brand)
    if extra is not None:
        text += "\n" + say(_EXTRA_LINES[extra], extra)
    return language, key, text


def offer_text(template: str, payload: Reattempt, language: Language) -> str:
    """Date, slot and any instruction for the courier, exactly as they would be booked."""
    text = _with_time(template, payload, language)
    return f"{text} {say(_NOTES[payload.note], language)}" if payload.note else text


def reply_text(step: Reply, language: Language, ops_contact: str | None) -> str:
    if step.template == "close_politely":
        if ops_contact is None:
            return say("close_politely_no_contact", language)
        return say("close_politely", language, ops_contact=ops_contact)
    if step.about is None:
        return say(step.template, language)
    if step.state == "AWAITING_CONFIRMATION":
        return offer_text(step.template, step.about, language)
    return _with_time(step.template, step.about, language)


def reminder_text(language: str | None) -> str:
    return say("reminder", Language(language) if language else Language.ENGLISH)


def outcome_text(
    action: Action, payload: Payload, ending: Ending, language: str | None
) -> tuple[str, str]:
    """The one message about a finished write. Success words only for a verified success."""
    spoken = Language(language) if language else Language.ENGLISH
    if ending is Ending.SUCCEEDED and isinstance(payload, Reattempt):
        return "booked", _with_time("booked", payload, spoken)
    key = _DONE[action] if ending is Ending.SUCCEEDED else _NOT_DONE[ending]
    return key, say(key, spoken)


def _with_time(template: str, payload: Reattempt, language: Language) -> str:
    return say(
        template,
        language,
        date=say_date(payload.date, language),
        slot=say_slot(payload.slot, language),
    )
