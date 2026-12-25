"""A button and its typed label mean the same, in every language, with the local rules alone."""

from dataclasses import replace
from datetime import date, timedelta
from itertools import product
from uuid import uuid4

import pytest

from app.agent.buttons import BUTTONS
from app.agent.states import State
from app.agent.steps import Draft, PendingOffer, Situation
from app.clock import ist_date
from app.console.quick_replies import (
    PRESSABLE,
    QuickReply,
    day_button,
    open_days,
    open_slots,
    pressed_day,
    quick_replies,
)
from app.core.rules import AddressChange, Payload, PaymentChange, Reattempt, Return, Slot
from app.language import texts
from app.language.address import find_address
from app.language.dates import names_day, resolve_day
from app.language.texts import say_button
from app.language.types import Language, Understood
from app.language.understand import understand
from app.tms.types import Action
from tests.eval_world import december

NOW = december(22)  # Tuesday, 10:00
EVERY_LABEL = list(product(sorted(PRESSABLE), Language))


def test_every_button_has_a_label_and_a_meaning() -> None:
    assert set(texts._BUTTONS.labels) == PRESSABLE
    assert set(BUTTONS) >= PRESSABLE


@pytest.mark.parametrize(("name", "language"), EVERY_LABEL)
@pytest.mark.parametrize("offered", [None, *Action])
def test_a_typed_label_means_its_button(
    name: str, language: Language, offered: Action | None
) -> None:
    for text in (label := say_button(name, language), label.lower(), f" {label}. "):
        heard = understand(text, offered=offered)
        assert replace(heard, language=None) == BUTTONS[name].means, text
        assert heard.language in (None, language), "the chat would change its language"


@pytest.mark.parametrize(("name", "language"), EVERY_LABEL)
def test_a_label_is_never_read_as_an_address(name: str, language: Language) -> None:
    label = say_button(name, language)
    assert find_address(label, asked=None).parts is None
    if name in ("human", "stop"):  # the only ones beside a question about an address
        for asked in ("all", "house", "landmark", "pincode"):
            assert find_address(label, asked=asked).parts is None, asked


@pytest.mark.parametrize("language", Language)
def test_a_typed_day_label_means_its_date_all_year(language: Language) -> None:
    for number in range(366):
        now = NOW + timedelta(days=number)
        for day in open_days(now):
            label = day_button(day, language).label
            heard = understand(label)
            assert heard.day is not None, label
            assert resolve_day(heard.day, now) == day, label
            assert all(names_day(other, day, now) for other in heard.other_days), label
            rest = replace(heard, day=None, other_days=(), language=None)
            assert rest == Understood(), label
            assert heard.language in (None, language), label
            assert find_address(label, asked=None).parts is None, label


@pytest.mark.parametrize("language", Language)
def test_labels_are_short_and_different(language: Language) -> None:
    labels = [say_button(name, language) for name in PRESSABLE]
    assert len(set(labels)) == len(labels)
    assert all(len(label) <= 32 for label in labels)


# --- Which days and slots


def test_days_leave_out_sunday_and_a_finished_today() -> None:
    assert [day.day for day in open_days(december(22))] == [22, 23, 24, 25]
    assert [day.day for day in open_days(december(22, 19, 59))] == [22, 23, 24, 25]
    assert [day.day for day in open_days(december(22, 20))] == [23, 24, 25]
    assert [day.day for day in open_days(december(25))] == [25, 26, 28]  # the 27th is a Sunday
    assert [day.day for day in open_days(december(27))] == [28, 29, 30]


def test_todays_slots_end_one_after_the_other() -> None:
    today = ist_date(NOW)
    assert open_slots(today, december(22, 11)) == list(Slot)
    assert open_slots(today, december(22, 12)) == [Slot.AFTERNOON, Slot.EVENING]
    assert open_slots(today, december(22, 16)) == [Slot.EVENING]
    assert open_slots(today, december(22, 20)) == []


@pytest.mark.parametrize("text", ["day-2026-02-30", "day-", "day-2026-1-1", "2026-12-24", "x"])
def test_only_a_real_date_is_a_day_button(text: str) -> None:
    assert pressed_day(text) is None


def test_a_day_button_brings_its_date_back() -> None:
    assert pressed_day(day_button(date(2026, 12, 24), Language.TAMIL).button) == date(2026, 12, 24)


# --- Which buttons in which situation


def names(chat: Situation, *, automatic: bool = True) -> list[str]:
    shown = quick_replies(chat, automatic=automatic, now=NOW)
    assert "stop" not in {reply.button for reply in shown}
    return ["day" if reply.kind == "day" else reply.button for reply in shown]


def chat(question: str = "opener_not_reachable", **more: object) -> Situation:
    values = {"version": 1, "state": State.OPENED, "language": Language.ENGLISH}
    return replace(Situation(**values, last_question=question), **more)  # type: ignore[arg-type]


def offering(payload: Payload, **more: object) -> Situation:
    offer = PendingOffer(NOW_ID, "digest", 1, payload)
    return chat("confirm_slot", state=State.AWAITING_CONFIRMATION, offer=offer, **more)


NOW_ID = uuid4()
TOMORROW = Reattempt(date=date(2026, 12, 23), slot=Slot.EVENING)
ADDRESS = AddressChange(line1="1 Example Road", landmark="Gate", city="Testville", pincode="999002")


def test_an_open_question_offers_days_payment_and_help() -> None:
    days = ["day"] * 4
    assert names(chat()) == ["pay_online", *days, "fix_address", "human"]
    assert names(chat("opener_refused")) == [
        *("pay_online", *days, "fix_address", "return_order", "human"),
    ]
    assert names(chat(payment_mode="PREPAID")) == [*days, "fix_address", "human"]
    assert "pay_online" not in names(chat(done=frozenset({Action.PAYMENT_MODE})))


def test_a_known_day_adds_its_slots() -> None:
    known = chat("ask_change", draft=Draft(day=ist_date(NOW)))
    assert [name for name in names(known) if name in list(Slot)] == list(Slot)


def test_a_question_about_the_address_waits_for_typing() -> None:
    assert names(chat("ask_address")) == ["human"]
    saved = chat("confirm_address", done=frozenset({Action.ADDRESS}))
    assert "day" in names(saved)
    assert "fix_address" not in names(saved)


def test_the_first_message_about_an_address_may_get_a_day() -> None:
    """ "The address is right, come tomorrow" is an answer too."""
    assert names(chat("opener_address")).count("day") == 4


def test_an_offer_asks_for_yes_or_no() -> None:
    assert names(offering(TOMORROW)) == ["yes", "no", "morning", "afternoon", "human"]
    for payload in (ADDRESS, PaymentChange(), Return(reason="CUSTOMER REQUESTED RETURN")):
        assert names(offering(payload)) == ["yes", "no", "human"]


def test_a_person_only_needs_the_answer_to_their_offer() -> None:
    offer = offering(TOMORROW)
    assert names(offer, automatic=False) == ["yes", "no"]
    assert offer.offer is not None
    agreed = replace(offer, offer=replace(offer.offer, agreed_turn=2))
    assert names(agreed, automatic=False) == []
    assert names(chat(), automatic=False) == []


def test_no_buttons_where_they_could_do_nothing() -> None:
    for state in (State.WRITING, State.CLOSED, State.OPTED_OUT):
        assert names(chat(state=state)) == []
    assert names(chat(superseded=True)) == []
    assert names(chat(case_open=False)) == []
    assert names(chat("handover", state=State.NEEDS_HUMAN, reason="wants_human")) == []
    assert names(chat(state=State.RESOLVED, finished=True, case_open=False)) == ["human"]
    assert "day" in names(chat(state=State.NEEDS_HUMAN, reason="no_reply"))


def test_a_brand_may_forbid_actions() -> None:
    assert names(chat("opener_refused", actions=frozenset({Action.REATTEMPT}))) == [
        *(["day"] * 4),
        "human",
    ]


def test_labels_follow_the_language() -> None:
    first = quick_replies(replace(chat(), language=Language.HINDI), automatic=True, now=NOW)
    assert first[1] == QuickReply("day-2026-12-22", "मंगलवार 22 दिसंबर", "day", "2026-12-22")
