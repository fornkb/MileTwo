"""Every sentence we send comes from app/templates.yaml. It is read and checked once, at start."""

import re
from collections.abc import Mapping, Sequence
from datetime import date
from pathlib import Path
from typing import Annotated, Literal, Self

import yaml
from pydantic import AfterValidator, BaseModel, ConfigDict, Field, model_validator

from app.core.rules import Slot
from app.language.types import Language

_FILE = Path(__file__).parents[1] / "templates.yaml"
_PLACEHOLDER = re.compile(r"\{([a-z_]+)\}")


def _placeholders(text: str) -> frozenset[str]:
    return frozenset(_PLACEHOLDER.findall(text))


def _checked_text(text: str) -> str:
    if not text.strip():
        raise ValueError("the text is empty")
    if re.search(r"[{}]", _PLACEHOLDER.sub("", text)):
        raise ValueError(f"a brace that belongs to no placeholder: {text!r}")
    return text


def _checked_word(text: str) -> str:
    if _placeholders(_checked_text(text)):
        raise ValueError(f"no placeholder is allowed here: {text!r}")
    return text


def _every_language[T](values: dict[Language, T]) -> dict[Language, T]:
    if missing := set(Language) - set(values):
        raise ValueError(f"missing languages: {sorted(missing)}")
    return values


def _same_placeholders(texts: dict[Language, str]) -> dict[Language, str]:
    if len({_placeholders(text) for text in texts.values()}) > 1:
        raise ValueError("the languages have different placeholders")
    return texts


type _Text = Annotated[str, AfterValidator(_checked_text)]
type _Word = Annotated[str, AfterValidator(_checked_word)]
type _Texts = Annotated[
    dict[Language, _Text], AfterValidator(_every_language), AfterValidator(_same_placeholders)
]
type _Words = Annotated[dict[Language, _Word], AfterValidator(_every_language)]
type _Days = Annotated[tuple[_Word, ...], Field(min_length=7, max_length=7)]
type _Months = Annotated[tuple[_Word, ...], Field(min_length=12, max_length=12)]


class Buttons(BaseModel):
    """Answers to tap. Each label must also work when typed: tests/test_quick_replies.py."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    more: _Words
    labels: dict[str, _Words]
    weekdays: Annotated[dict[Language, _Days], AfterValidator(_every_language)]


class Wording(BaseModel):
    """The whole file. A missing, unknown or unequal part is refused, so the app does not start."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    review: _Words
    messages: dict[str, _Texts]
    extra_lines: dict[str, _Word]
    tones: dict[Literal["formal"], dict[str, _Texts]]  # "friendly" is `messages` itself
    days: Annotated[dict[Language, _Days], AfterValidator(_every_language)]
    months: Annotated[dict[Language, _Months], AfterValidator(_every_language)]
    slots: dict[Slot, _Words]
    buttons: Buttons | None = None  # checked by _buttons, because our own file must have them
    language_names: Annotated[dict[Language, _Words], AfterValidator(_every_language)]
    list_and: _Words

    @model_validator(mode="after")
    def _parts_fit_together(self) -> Self:
        if missing := set(Slot) - set(self.slots):
            raise ValueError(f"missing slots: {sorted(missing)}")
        if double := self.messages.keys() & self.extra_lines.keys():
            raise ValueError(f"both a message and an extra line: {sorted(double)}")
        for tone, texts in self.tones.items():
            for key, by_language in texts.items():
                if key not in self.messages:
                    raise ValueError(f"tone {tone!r} has an unknown key {key!r}")
                friendly = self.messages[key][Language.ENGLISH]
                if _placeholders(by_language[Language.ENGLISH]) != _placeholders(friendly):
                    raise ValueError(f"tone {tone!r} has different placeholders for {key!r}")
        return self


def _load() -> Wording:
    return Wording.model_validate(yaml.safe_load(_FILE.read_text(encoding="utf-8")))


def _buttons(wording: Wording) -> Buttons:
    if wording.buttons is None:
        raise ValueError("missing buttons")
    return wording.buttons


_WORDING = _load()
_BUTTONS = _buttons(_WORDING)
_TEXTS: Mapping[str, Mapping[Language, str]] = {
    **_WORDING.messages,
    **{key: dict.fromkeys(Language, line) for key, line in _WORDING.extra_lines.items()},
}
_TONES: Mapping[str, Mapping[str, Mapping[Language, str]]] = {
    tone: texts for tone, texts in _WORDING.tones.items()
}

KEYS: frozenset[str] = frozenset(_WORDING.messages)
LANGUAGE_REVIEW: Mapping[Language, str] = _WORDING.review


def say(key: str, language: Language, /, *, tone: str = "friendly", **values: str) -> str:
    """One text with its values. A wrong key or value is a bug, so it raises at once.

    A tone that we do not have, or that has no text of its own for this key, is the friendly one.
    """
    template = _TONES.get(tone, {}).get(key, _TEXTS[key])[language]
    if _placeholders(template) != set(values):
        raise ValueError(f"wrong placeholders for text {key!r}")
    # One pass that never looks at the inserted values, so a brand may contain braces.
    return _PLACEHOLDER.sub(lambda found: values[found[1]], template)


def placeholders(key: str) -> frozenset[str]:
    return _placeholders(_TEXTS[key][Language.ENGLISH])


def variants(key: str) -> frozenset[str]:
    """The text of a key in every language and tone, exactly as a customer may get it."""
    if placeholders(key):
        raise ValueError(f"text {key!r} has placeholders, so it has no fixed wording")
    by_tone = [_TEXTS[key], *(texts[key] for texts in _TONES.values() if key in texts)]
    return frozenset(text for texts in by_tone for text in texts.values())


def say_date(day: date, language: Language) -> str:
    names, months = _WORDING.days[language], _WORDING.months[language]
    return f"{names[day.weekday()]} {day.day} {months[day.month - 1]}"


def say_slot(slot: Slot, language: Language) -> str:
    return _WORDING.slots[slot][language]


def say_button(name: str, language: Language) -> str:
    return _BUTTONS.labels[name][language]


def say_more(language: Language) -> str:
    return _BUTTONS.more[language]


def say_button_day(day: date, language: Language) -> str:
    """Like `say_date`, but with names of the week that we also understand when typed."""
    names, months = _BUTTONS.weekdays[language], _WORDING.months[language]
    return f"{names[day.weekday()]} {day.day} {months[day.month - 1]}"


def say_languages(allowed: Sequence[Language], language: Language) -> str:
    """The names as one list in the language of the reply, like "English, Hindi and Tamil"."""
    names = [_WORDING.language_names[each][language] for each in allowed]
    if not names:
        raise ValueError("no language to name")
    *first, last = names
    return f"{', '.join(first)} {_WORDING.list_and[language]} {last}" if first else last
