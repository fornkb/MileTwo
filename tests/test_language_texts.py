"""The texts are complete in every language and hold nothing that we may not promise."""

import re
from datetime import date, timedelta
from itertools import product

import pytest

from app.core.rules import Slot
from app.language.texts import _TEXTS, KEYS, say, say_date, say_slot
from app.language.types import Language

ENGLISH_ONLY = {"english_line", "hinglish_line"}
SCRIPTS = {Language.HINDI: "[\u0900-\u097f]", Language.TAMIL: "[\u0b80-\u0bff]"}


def placeholders(text: str) -> set[str]:
    return set(re.findall(r"\{(.*?)\}", text))


@pytest.mark.parametrize("key", sorted(KEYS))
def test_every_language_has_the_same_placeholders(key: str) -> None:
    texts = _TEXTS[key]
    assert set(texts) == set(Language)
    assert len({frozenset(placeholders(text)) for text in texts.values()}) == 1
    for language, text in texts.items():
        said = say(key, language, **dict.fromkeys(placeholders(text), "X"))
        assert "{" not in said
        assert "}" not in said


@pytest.mark.parametrize(("key", "language"), sorted(product(KEYS, Language)))
def test_script_and_content(key: str, language: Language) -> None:
    text = _TEXTS[key][language]
    assert not re.search(r"\d|\b(am|pm|hours?|baje|o'clock)\b|बजे|மணி", text, re.IGNORECASE)
    if not key.startswith("opener"):
        assert not re.search(r"\b(kal|parso)\b|(?<!\S)(कल|परसों)(?!\S)", text, re.IGNORECASE)
    for script_language, script in SCRIPTS.items():
        expected = language is script_language and key not in ENGLISH_ONLY
        assert bool(re.search(script, text)) == expected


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


def test_dates_and_slots() -> None:
    day = date(2026, 12, 23)
    assert say_date(day, Language.ENGLISH) == "Wed 23 Dec"
    assert say_date(day, Language.HINGLISH) == "Wed 23 Dec"
    assert say_date(day, Language.HINDI) == "बुध 23 दिसंबर"
    assert say_date(day, Language.TAMIL) == "புதன் 23 டிசம்பர்"
    assert [say_slot(slot, Language.HINGLISH) for slot in Slot] == ["subah", "dopahar", "shaam"]
    assert [say_slot(slot, Language.TAMIL) for slot in Slot] == ["காலை", "மதியம்", "மாலை"]


@pytest.mark.parametrize("language", list(Language))
def test_a_year_of_dates_names_each_day_and_month(language: Language) -> None:
    said = [say_date(date(2026, 1, 1) + timedelta(days=n), language).split() for n in range(365)]
    assert len({parts[0] for parts in said}) == 7
    assert len({parts[2] for parts in said}) == 12
