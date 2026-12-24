"""The texts are complete in every language and hold nothing that we may not promise."""

import copy
import re
from collections.abc import Callable, Iterator
from datetime import date, timedelta
from itertools import product
from pathlib import Path
from typing import Any

import pytest
import yaml

from app.core.rules import Slot
from app.language import texts
from app.language.texts import (
    KEYS,
    LANGUAGE_REVIEW,
    Wording,
    placeholders,
    say,
    say_date,
    say_languages,
    say_slot,
    variants,
)
from app.language.types import Language

# Placeholders, and the keys that have exactly these.
EXPECTED_KEYS = {
    "brand": """opener_not_reachable opener_address opener_cod opener_future opener_refused
        opener_other redirect only_delivery reminder""",
    "date slot": "propose_slot confirm_slot booked sunday too_far slot_over change_to_desk",
    "pincode": "pincode_unserved",
    "address": "confirm_address",
    "address city": "confirm_address_city",
    "ops_contact": "close_politely",
    "languages": "language_choices",
    "": """ask_when ask_change note_call note_family note_security security_unpaid choose_again
        not_booked_yet ask_address ask_house ask_landmark ask_pin ask_pincode pincode_unchecked
        ask_address_change address_saved address_refused confirm_prepaid prepaid_done tell_day
        already_prepaid confirm_rto rto_done kept not_done not_changed_yet no_promise no_discount
        offer_human offer_human_address close_politely_no_contact thanks unclear not_understood
        action_unavailable handover noted second_change already_handled needs_human confirming
        opted_out maybe_stop""",
}
OPENERS = sorted(key for key in KEYS if key.startswith("opener_"))
TONES = ["friendly", "formal"]
SIX_DIGITS = {"ask_address", "ask_pin", "ask_pincode"}
MAY_NAME_A_DISCOUNT = {"no_promise", "no_discount"}

DEVANAGARI = "[\u0900-\u097f]"
TAMIL = "[\u0b80-\u0bff]"
CLOCK = r"\b(am|pm|hours?|ghante|baje|o'clock)\b|बजे|घंटे|மணி"
UNCLEAR_DAY = r"\b(kal|parso|parson)\b|(?<!\S)(कल|परसों|परसो)(?!\S)"
PROMISE = (
    r"discount|refund|cash ?back|\bfree\b|\boffer|coupon|voucher|guarantee|promise|compensat|muft"
    r"|%|छूट|रिफ|मुफ|कैशबैक|गारंटी|वादा|तुरंत"
    r"|தள்ளுபடி|பணம் திரும்ப|பணத்தைத் திரும்ப|இலவச|கேஷ்பேக்|உத்தரவாத|உடனடி"
)


def every_text() -> Iterator[tuple[str, str, Language, str]]:
    """Tone, key, language and raw text of everything that a customer may read."""
    for tone, by_key in (("friendly", texts._WORDING.messages), *texts._WORDING.tones.items()):
        for key, by_language in by_key.items():
            for language, text in by_language.items():
                yield tone, key, language, text


ALL_TEXTS = list(every_text())
each_text = pytest.mark.parametrize(
    ("key", "language", "text"),
    [pytest.param(k, lang, text, id=f"{tone}-{k}-{lang}") for tone, k, lang, text in ALL_TEXTS],
)


def test_every_key_exists_with_its_placeholders() -> None:
    expected = {
        key: set(names.split()) for names, keys in EXPECTED_KEYS.items() for key in keys.split()
    }
    assert {key: set(placeholders(key)) for key in KEYS} == expected


@pytest.mark.parametrize(("key", "language", "tone"), list(product(sorted(KEYS), Language, TONES)))
def test_nothing_is_left_unfilled(key: str, language: Language, tone: str) -> None:
    said = say(key, language, tone=tone, **dict.fromkeys(placeholders(key), "X"))
    assert not re.search(r"[{}]", said)
    assert "  " not in said
    assert "\n" not in said
    assert said == said.strip()


@each_text
def test_each_language_uses_its_own_script(key: str, language: Language, text: str) -> None:
    assert bool(re.search(DEVANAGARI, text)) == (language is Language.HINDI)
    assert bool(re.search(TAMIL, text)) == (language is Language.TAMIL)
    if language in (Language.HINDI, Language.TAMIL):
        assert not re.search("[A-Za-z]", re.sub(r"\{[a-z_]+\}|\bSTOP\b", "", text))
    else:
        assert text.isascii()


@each_text
def test_no_hours_and_no_unclear_days(key: str, language: Language, text: str) -> None:
    assert re.findall(r"\d", text) == (["6"] if key in SIX_DIGITS else [])
    assert not re.search(CLOCK, text, re.IGNORECASE)
    if key not in OPENERS:
        assert not re.search(UNCLEAR_DAY, text, re.IGNORECASE)


@each_text
def test_only_the_fixed_refusals_name_a_discount(key: str, language: Language, text: str) -> None:
    assert bool(re.search(PROMISE, text, re.IGNORECASE)) == (key in MAY_NAME_A_DISCOUNT)


@each_text
def test_stop_is_named_where_it_can_be_used(key: str, language: Language, text: str) -> None:
    assert ("STOP" in text) == (key in OPENERS or key == "maybe_stop")
    if key in OPENERS:
        assert "{brand}" in text


@pytest.mark.parametrize(("language", "tone"), list(product(Language, TONES)))
def test_each_reason_has_its_own_opener(language: Language, tone: str) -> None:
    assert len({say(key, language, tone=tone, brand="X") for key in OPENERS}) == len(OPENERS)


def test_the_formal_tone_greets_formally_and_changes_nothing_else() -> None:
    for key, language in product(OPENERS, Language):
        friendly = say(key, language, brand="X")
        formal = say(key, language, tone="formal", brand="X")
        greeting, rest = re.split(r"(?<=[.।])\s", formal, maxsplit=1)
        assert greeting in {"Hello.", "Namaskar.", "नमस्कार।", "வணக்கம்."}
        assert friendly.endswith(rest)
        assert friendly != formal
    assert say("thanks", Language.ENGLISH, tone="formal") == say("thanks", Language.ENGLISH)


def test_an_unknown_tone_is_the_friendly_one() -> None:
    said = say("opener_cod", Language.TAMIL, tone="funny", brand="X")
    assert said == say("opener_cod", Language.TAMIL, brand="X")


def test_the_extra_lines_are_the_same_in_every_language() -> None:
    assert {"english_line", "hinglish_line"}.isdisjoint(KEYS)
    for language in Language:
        assert say("english_line", language) == "You can also reply in English."
        assert say("hinglish_line", language) == "Hindi mein bhi reply kar sakte hain."


def test_values_are_inserted_literally() -> None:
    brand = "{slot} %s {0} \\1 A&B"
    assert f"your {brand} order" in say("opener_other", Language.ENGLISH, brand=brand)


@pytest.mark.parametrize(
    "values",
    [{}, {"date": "Wed 23 Dec"}, {"date": "Wed 23 Dec", "slot": "evening", "brand": "X"}],
)
def test_wrong_placeholders_raise(values: dict[str, str]) -> None:
    with pytest.raises(ValueError, match="booked"):
        say("booked", Language.ENGLISH, **values)


def test_an_unknown_key_raises() -> None:
    with pytest.raises(KeyError):
        say("nope", Language.ENGLISH)


def test_variants_are_the_raw_texts_of_a_fixed_key() -> None:
    assert variants("no_discount") == {say("no_discount", language) for language in Language}
    with pytest.raises(ValueError, match="booked"):
        variants("booked")


def test_every_language_has_a_review_state() -> None:
    assert set(LANGUAGE_REVIEW) == set(Language)


def test_dates_and_slots() -> None:
    day = date(2026, 12, 23)
    assert say_date(day, Language.ENGLISH) == "Wed 23 Dec"
    assert say_date(day, Language.HINGLISH) == "Wed 23 Dec"
    assert say_date(day, Language.HINDI) == "बुध 23 दिसंबर"
    assert say_date(day, Language.TAMIL) == "புதன் 23 டிசம்பர்"
    assert [say_slot(slot, Language.ENGLISH) for slot in Slot] == [slot.value for slot in Slot]
    assert [say_slot(slot, Language.HINGLISH) for slot in Slot] == ["subah", "dopahar", "shaam"]
    assert [say_slot(slot, Language.HINDI) for slot in Slot] == ["सुबह", "दोपहर", "शाम"]
    assert [say_slot(slot, Language.TAMIL) for slot in Slot] == ["காலை", "மதியம்", "மாலை"]


@pytest.mark.parametrize("language", list(Language))
def test_a_year_of_dates_names_each_day_and_month(language: Language) -> None:
    said = [say_date(date(2026, 1, 1) + timedelta(days=n), language).split() for n in range(365)]
    assert len({parts[0] for parts in said}) == 7
    assert len({parts[2] for parts in said}) == 12


def test_languages_are_listed_in_the_language_of_the_reply() -> None:
    three = [Language.ENGLISH, Language.HINDI, Language.TAMIL]
    assert say_languages(three, Language.ENGLISH) == "English, Hindi and Tamil"
    assert say_languages(three, Language.HINGLISH) == "English, Hindi aur Tamil"
    assert say_languages(three, Language.HINDI) == "अंग्रेज़ी, हिंदी और तमिल"
    assert say_languages(three, Language.TAMIL) == "ஆங்கிலம், ஹிந்தி மற்றும் தமிழ்"
    assert say_languages(three[1:], Language.ENGLISH) == "Hindi and Tamil"
    assert say_languages([Language.HINGLISH], Language.ENGLISH) == "Hinglish"
    with pytest.raises(ValueError, match="no language"):
        say_languages([], Language.ENGLISH)


# --- The check of the file at start ---------------------------------------------------------


def in_all(text: object) -> dict[str, object]:
    return {language.value: text for language in Language}


GOOD: dict[str, Any] = {
    "review": in_all("pending"),
    "messages": {"hello": in_all("Hi {brand}"), "bye": in_all("Bye")},
    "extra_lines": {"line": "One line"},
    "tones": {"formal": {"hello": in_all("Hello {brand}")}},
    "days": in_all(["day"] * 7),
    "months": in_all(["month"] * 12),
    "slots": {slot.value: in_all("slot") for slot in Slot},
    "language_names": {language.value: in_all("name") for language in Language},
    "list_and": in_all("and"),
}


def test_a_complete_small_file_is_accepted() -> None:
    assert Wording.model_validate(GOOD).messages["bye"][Language.TAMIL] == "Bye"


@pytest.mark.parametrize(
    ("break_it", "complaint"),
    [
        (lambda d: d.pop("messages"), "messages"),
        (lambda d: d.update(more={}), "more"),
        (lambda d: d["messages"]["bye"].pop("ta"), "missing languages"),
        (lambda d: d["messages"]["bye"].update(fr="Salut"), "fr"),
        (lambda d: d["messages"]["bye"].update(hi=" "), "empty"),
        (lambda d: d["messages"]["bye"].update(hi=None), "valid string"),
        (lambda d: d["messages"]["bye"].update(hi=6), "valid string"),
        (lambda d: d["messages"]["hello"].update(hi="Hi"), "different placeholders"),
        (lambda d: d["messages"]["hello"].update(hi="Hi {brand"), "a brace"),
        (lambda d: d["messages"]["hello"].update(hi="Hi {Brand} {brand}"), "a brace"),
        (lambda d: d["messages"].update(line=in_all("One line")), "extra line"),
        (lambda d: d["extra_lines"].update(line="One {brand}"), "no placeholder"),
        (lambda d: d["tones"].update(funny={}), "funny"),
        (lambda d: d["tones"]["formal"].update(helo=in_all("Hello")), "unknown key 'helo'"),
        (lambda d: d["tones"]["formal"].update(hello=in_all("Hello")), "different placeholders"),
        (lambda d: d["tones"]["formal"]["hello"].pop("en"), "missing languages"),
        (lambda d: d["days"]["hi"].pop(), "at least 7"),
        (lambda d: d["days"].pop("hi"), "missing languages"),
        (lambda d: d["months"]["hi"].append("month"), "at most 12"),
        (lambda d: d["slots"].pop("evening"), "missing slots"),
        (lambda d: d["slots"]["evening"].pop("ta"), "missing languages"),
        (lambda d: d["language_names"].pop("ta"), "missing languages"),
        (lambda d: d["review"].pop("ta"), "missing languages"),
    ],
)
def test_a_broken_file_is_refused(
    break_it: Callable[[dict[str, Any]], object], complaint: str
) -> None:
    data = copy.deepcopy(GOOD)
    break_it(data)
    with pytest.raises(ValueError, match=re.escape(complaint)):
        Wording.model_validate(data)


def test_a_broken_file_stops_the_app(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    broken = tmp_path / "templates.yaml"
    broken.write_text(yaml.safe_dump({**GOOD, "slots": {}}), encoding="utf-8")
    monkeypatch.setattr(texts, "_FILE", broken)
    with pytest.raises(ValueError, match="missing slots"):
        texts._load()


def test_no_key_is_written_twice_in_the_file() -> None:
    # YAML would silently keep only the last one.
    open_nodes = [yaml.compose(texts._FILE.read_text(encoding="utf-8"), yaml.SafeLoader)]
    while open_nodes:
        node = open_nodes.pop()
        if isinstance(node, yaml.MappingNode):
            names = [name.value for name, _ in node.value]
            assert len(names) == len(set(names)), names
            open_nodes.extend(value for _, value in node.value)
