"""What a staff list may show of a message. Only words that we know, so no name can slip out."""

import re

from app.language.lexicon import Kind
from app.language.ordinary import ORDINARY
from app.language.reader import Reading, read

_HIDDEN = "[hidden]"
_MAX_LENGTH = 300
_NEVER_SHOWN = {Kind.UNKNOWN, Kind.ABUSE}  # except for the ordinary words
_TIME_KINDS = {Kind.DAY, Kind.SLOT, Kind.OCLOCK}
# Our own marks in the masked copy for a model, such as "[PHONE]".
_MARK_FOR_AI = re.compile(r"(\[[A-Z]+\])")
# Words that are also given names, for example Mangal, Kalai and Diya.
_TIMES = (
    "mangal, budh, shukra, sham, shyam ko, som, mani, juma, jumma, velli, sani, kalai, malai, "
    "मंगल, बुध, शनि, सोम, शुक्र, வெள்ளி, சனி, மணி"
)
_TIME_OR_NAME = frozenset(_TIMES.split(", "))
_GAVE_OR_NAME = frozenset({"diya", "दिया"})
_NAME_FOLLOWS = frozenset({"name", "naam", "peyar", "नाम", "பெயர்"})
# Right before a name, and never right before a day or a time.
_PERSON_FOLLOWS = frozenset({"is", "am", "to", "with", "from", "ask", "main", "mera", "मैं"})
# What may stand before a number that belongs to a time: "come 5 shaam", but not "flat 14 kal".
_BEFORE_A_TIME = {Kind.FILLER, Kind.BREAK, Kind.YES, Kind.OR, Kind.AND, Kind.TO} | _TIME_KINDS
_CLOSING = set(",.!?;:।…)")


def safe_display(text: str) -> str:
    """Known words stay. Each run of anything else becomes one "[hidden]"."""
    reading = read(text)
    shown = [_may_show(reading, position) for position in range(len(reading.marks))]
    pieces: list[str] = []
    done = 0
    for mark, show in zip(reading.marks, shown, strict=True):
        if mark.start < done:
            continue  # a phrase with two meanings has two marks
        done = mark.end
        if show:
            pieces.extend(token.text for token in reading.tokens[mark.start : mark.end])
        elif not pieces or pieces[-1] != _HIDDEN:
            pieces.append(_HIDDEN)
    line = ""
    for piece in pieces:
        line += piece if piece in _CLOSING or not line else f" {piece}"
    return line if len(line) <= _MAX_LENGTH else line[: _MAX_LENGTH - 1].rsplit(" ", 1)[0] + "…"


def safe_ai_text(masked: str) -> str:
    """What a model got, for the desk. A model may see an unknown word, and the desk may not."""
    parts = _MARK_FOR_AI.split(masked)
    shown = (part if at % 2 else safe_display(part) for at, part in enumerate(parts))
    return " ".join(part for part in shown if part)


def _may_show(reading: Reading, position: int) -> bool:
    mark = reading.marks[position]
    tokens = reading.tokens[mark.start : mark.end]
    if any(sum(map(str.isdigit, token.text)) > 2 for token in tokens) or _is_name(
        reading, position
    ):
        return False
    if mark.kind is Kind.NUMBER:
        return _belongs_to_a_time(reading, position)
    if mark.kind is Kind.UNKNOWN:
        return all(token.word in ORDINARY for token in tokens)
    return mark.kind not in _NEVER_SHOWN


def _is_name(reading: Reading, position: int) -> bool:
    """In doubt it is one. A covered "Tuesday" costs less than a name on the screen."""
    marks, words = reading.marks, reading.words(reading.marks[position])
    if words not in _TIME_OR_NAME | _GAVE_OR_NAME:
        return False
    before = marks[position - 1] if position else None
    after = marks[position + 1] if position + 1 < len(marks) else None
    if any(reading.words(each) in _NAME_FOLLOWS for each in marks[max(position - 3, 0) : position]):
        return True
    if before is not None and reading.words(before) in _PERSON_FOLLOWS:
        return True
    if words in _GAVE_OR_NAME:
        return (
            before is None
            or before.kind in (Kind.CALL, Kind.BREAK)
            or (after is not None and after.kind in (Kind.TO, Kind.TAKE))
        )
    timed = {Kind.TO} | _TIME_KINDS  # "mangal ko shaam"
    near = [each.kind for each in (before, after) if each is not None]
    return bool(near) and not timed.intersection(near)


def _belongs_to_a_time(reading: Reading, position: int) -> bool:
    """Any other number may be the one of a house."""
    marks = reading.marks
    before = marks[position - 1].kind if position else None
    after = marks[position + 1].kind if position + 1 < len(marks) else None
    return before in _TIME_KINDS or (
        after in _TIME_KINDS and (before is None or before in _BEFORE_A_TIME)
    )
