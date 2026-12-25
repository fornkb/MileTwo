"""Turn a decision into the exact words for the customer. Fixed templates, never free text.

`Said.shown` is the same text for staff lists, without the address and the pincode.
`Said.english` is what `shown` says in English, for a person who does not read the language.
"""

import re
from dataclasses import dataclass, field, replace

from app.agent.steps import NewOffer, Reply, Situation
from app.core.rules import AddressChange, Payload, Reattempt
from app.language.opening import opening_language
from app.language.texts import placeholders, say, say_date, say_languages, say_slot
from app.language.types import Language
from app.outbox.settle import Ending
from app.safety.promises import find_promise, guard
from app.tms.types import Action

_OPENERS = {
    "CUSTOMER_NOT_REACHABLE": "opener_not_reachable",
    "ADDRESS_ISSUE": "opener_address",
    "COD_NOT_READY": "opener_cod",
    "FUTURE_DELIVERY_REQUESTED": "opener_future",
    "CUSTOMER_REFUSED": "opener_refused",
}
_NOTES = {
    "CALL BEFORE ARRIVAL": "note_call",
    "HAND TO FAMILY AT HOME": "note_family",
    "LEAVE WITH SECURITY": "note_security",
}
_EXTRA_LINES = {Language.ENGLISH: "english_line", Language.HINGLISH: "hinglish_line"}
DONE = {
    Action.REATTEMPT: "booked",
    Action.RTO: "rto_done",
    Action.ADDRESS: "address_saved",
    Action.PAYMENT_MODE: "prepaid_done",
}
_FAILED = {Action.REATTEMPT: "choose_again", Action.ADDRESS: "address_refused"}
_PLAIN_BRAND = "online"
_BRAND_LENGTH = 60


@dataclass(frozen=True, slots=True)
class Said:
    text: str = field(repr=False)
    shown: str
    english: str | None = None


def opener(
    brand: str,
    reason_code: str,
    preferred: str | None,
    city: str | None,
    *,
    languages: frozenset[Language] = frozenset(Language),
    tone: str = "friendly",
) -> tuple[Language, str, str]:
    """Language, template name and text of the first message."""
    language, extra = opening_language(preferred, city)
    if language not in languages:
        language, extra = next(each for each in Language if each in languages), None
    key = _OPENERS.get(reason_code, "opener_other")
    text = say(key, language, tone=tone, brand=safe_brand(brand))
    if extra in languages and extra is not None:
        text += "\n" + say(_EXTRA_LINES[extra], extra)
    return language, key, text


def words_for(step: Reply | NewOffer, chat: Situation, ops_contact: str | None) -> Said:
    """The whole message. Raises PromiseBlocked when it would offer money after all."""
    template = step.template
    payload: Payload | None
    if isinstance(step, NewOffer):
        payload, pincode, asks = step.payload, None, True
    else:
        payload, pincode = step.about, step.pincode
        asks = step.state == "AWAITING_CONFIRMATION"
        if template == "close_politely" and ops_contact is None:
            template = "close_politely_no_contact"
    parts = [] if step.lead is None else [step.lead]
    parts.append(template)
    if asks and isinstance(payload, Reattempt) and payload.note:
        parts.append(_NOTES[payload.note])  # the offer names everything that would be booked
    values = _values(chat, payload, pincode, ops_contact)
    text = " ".join(_say(part, chat, values) for part in parts)
    guard(text)
    hidden = {name: f"[{name}]" for name in ("address", "pincode")}
    english = replace(chat, language=Language.ENGLISH)
    return Said(
        text,
        " ".join(_say(part, chat, {**values, **hidden}) for part in parts),
        " ".join(
            _say(part, english, {**_values(english, payload, pincode, ops_contact), **hidden})
            for part in parts
        ),
    )


def _say(template: str, chat: Situation, values: dict[str, str]) -> str:
    needed = placeholders(template)
    return say(
        template,
        chat.language,
        tone=chat.tone,
        **{name: value for name, value in values.items() if name in needed},
    )


def _values(
    chat: Situation, payload: Payload | None, pincode: str | None, ops_contact: str | None
) -> dict[str, str]:
    """Everything a template may name. `say` refuses a template that needs more."""
    allowed = [each for each in Language if each in chat.languages]
    values = {
        "brand": safe_brand(chat.brand),
        "languages": say_languages(allowed, chat.language),
    }
    if ops_contact is not None:
        values["ops_contact"] = ops_contact
    if chat.city:
        values["city"] = chat.city.strip()
    if pincode is not None:
        values["pincode"] = pincode
    if isinstance(payload, Reattempt):
        values |= _time(payload, chat.language)
    if isinstance(payload, AddressChange):
        values["address"] = one_line(payload)
    return values


def one_line(address: AddressChange) -> str:
    """Exactly the four fields that a yes sends."""
    return f"{address.line1}, {address.landmark}, {address.city} {address.pincode}."


def safe_brand(brand: str) -> str:
    """A brand name comes from outside. It may not break a line or carry an offer."""
    name = " ".join(re.sub(r"[\x00-\x1f<>{}]", " ", brand).split())[:_BRAND_LENGTH]
    return _PLAIN_BRAND if not name or find_promise(name) else name


def reminder_text(brand: str, language: Language, tone: str) -> str:
    return say("reminder", language, tone=tone, brand=safe_brand(brand))


def outcome_text(
    action: Action, payload: Payload, ending: Ending, language: str | None
) -> tuple[str, str]:
    """The one message about a finished write. Success words only for a verified success."""
    spoken = Language(language) if language else Language.ENGLISH
    if ending is Ending.SUCCEEDED:
        key = DONE[action]
    elif ending is Ending.FAILED:
        key = _FAILED.get(action, "not_done")
    elif ending is Ending.CANCELLED:
        key = "not_booked_yet" if action is Action.REATTEMPT else "not_changed_yet"
    else:
        key = "needs_human"
    named = placeholders(key)
    values = _time(payload, spoken) if isinstance(payload, Reattempt) and named else {}
    return key, say(key, spoken, **values)


def _time(payload: Reattempt, language: Language) -> dict[str, str]:
    return {"date": say_date(payload.date, language), "slot": say_slot(payload.slot, language)}
