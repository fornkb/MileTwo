"""Which answers a customer can tap right now. Suggestions only: typing always works too.

A tap has no power of its own. It goes through the same rules as a typed message, so a button
that is out of date can at worst lead to a new question.
"""

import re
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Literal

from app.agent.policy import ADDRESS_QUESTIONS
from app.agent.states import State
from app.agent.steps import Situation, known_details
from app.clock import ist_date
from app.core.rules import MAX_DAYS_AHEAD, Reattempt, Slot, why_not_now
from app.language.texts import say_button, say_button_day
from app.language.types import Language
from app.tms.types import Action

Kind = Literal["answer", "day", "slot", "action"]

PRESSABLE = frozenset(
    {
        *("yes", "no", "morning", "afternoon", "evening"),
        *("pay_online", "fix_address", "return_order", "human", "stop"),
    }
)
"""Names from app/agent/buttons.py that the chat page may send. Days have their own form."""

_DAY = re.compile(r"day-([0-9]{4}-[0-9]{2}-[0-9]{2})")
_WAITS_FOR_ADDRESS = ADDRESS_QUESTIONS - {"opener_address"}
"""Our first message may also be answered with a day: "the address is right, come tomorrow"."""
_ASKS_ABOUT_RETURN = frozenset({"opener_refused", "no_promise"})


@dataclass(frozen=True, slots=True)
class QuickReply:
    button: str  # send this back
    label: str
    kind: Kind
    value: str | None = None  # the date or the slot


def quick_replies(chat: Situation, *, automatic: bool, now: datetime) -> list[QuickReply]:
    """`automatic` is false while a person answers or the automation is paused.

    Then only a yes or no to an open offer has a fixed meaning. STOP is never suggested here,
    because one wrong tap would be final. The page shows it apart from these.
    """
    return list(_choose(chat, automatic, now))


def _choose(chat: Situation, automatic: bool, now: datetime) -> Iterator[QuickReply]:
    if chat.superseded or chat.state in (State.WRITING, State.CLOSED, State.OPTED_OUT):
        return
    offer = chat.offer if chat.offer is not None and chat.offer.agreed_turn is None else None
    if offer is not None:
        yield _button("yes", chat.language, "answer")
        yield _button("no", chat.language, "answer")
    if not automatic or (chat.state is State.NEEDS_HUMAN and chat.reason != "no_reply"):
        return
    if chat.finished:
        yield _button("human", chat.language)
        return
    if not chat.case_open:
        return
    if offer is not None:
        if isinstance(offer.payload, Reattempt):
            yield from _slots(chat, offer.payload.date, now, without=offer.payload.slot)
    elif chat.last_question not in _WAITS_FOR_ADDRESS or Action.ADDRESS in chat.done:
        yield from _open_question(chat, now)
    yield _button("human", chat.language)


def _open_question(chat: Situation, now: datetime) -> Iterator[QuickReply]:
    possible = chat.actions - chat.done
    if chat.payment_mode == "COD" and Action.PAYMENT_MODE in possible:
        yield _button("pay_online", chat.language)
    if Action.REATTEMPT in possible:
        for day in open_days(now):
            yield day_button(day, chat.language)
        known = known_details(chat).day
        if known is not None:
            yield from _slots(chat, known, now)
    if Action.ADDRESS in possible:
        yield _button("fix_address", chat.language)
    if Action.RTO in possible and chat.last_question in _ASKS_ABOUT_RETURN:
        yield _button("return_order", chat.language)


def open_days(now: datetime) -> list[date]:
    """The days with at least one slot that can still be booked."""
    today = ist_date(now)
    days = [today + timedelta(days=ahead) for ahead in range(MAX_DAYS_AHEAD + 1)]
    return [day for day in days if open_slots(day, now)]


def open_slots(day: date, now: datetime) -> list[Slot]:
    return [slot for slot in Slot if why_not_now(Reattempt(date=day, slot=slot), now) is None]


def day_button(day: date, language: Language) -> QuickReply:
    """The date itself, because "tomorrow" means another day after midnight."""
    value = day.isoformat()
    return QuickReply(f"day-{value}", say_button_day(day, language), "day", value)


def pressed_day(button: str) -> date | None:
    """The date of a day button, or None when it is something else."""
    found = _DAY.fullmatch(button)
    if found is None:
        return None
    try:
        return date.fromisoformat(found[1])
    except ValueError:
        return None


def _slots(
    chat: Situation, day: date, now: datetime, *, without: Slot | None = None
) -> Iterator[QuickReply]:
    for slot in open_slots(day, now):
        if slot is not without:
            yield _button(slot.value, chat.language, "slot", slot.value)


def _button(
    name: str, language: Language, kind: Kind = "action", value: str | None = None
) -> QuickReply:
    return QuickReply(name, say_button(name, language), kind, value)
