"""What a staff list may show of a message. Only words that we know, so no name can slip out."""

from app.language.lexicon import Kind
from app.language.reader import Mark, Reading, read

_HIDDEN = "[hidden]"
_MAX_LENGTH = 300
_NEVER_SHOWN = {Kind.UNKNOWN, Kind.ABUSE}
_TIME_KINDS = {Kind.DAY, Kind.SLOT, Kind.OCLOCK}
# Time words that are also given names, for example Mangal and Sham.
_ALSO_NAMES = (
    "mangal, budh, shukra, sham, shyam ko, sat, sun, april, june, may, som, "
    "juma, jumma, velli, sani, मंगल, बुध, शनि, सोम, शुक्र, வெள்ளி, சனி"
)
_CLOSING = set(",.!?;:।…)")


def safe_display(text: str) -> str:
    """Known words stay. Each run of anything else becomes one "[hidden]"."""
    reading = read(text)
    shown = [_may_show(reading, mark) for mark in reading.marks]
    for position, mark in enumerate(reading.marks):
        if reading.words(mark) in _ALSO_NAMES.split(", ") or _is_short_number(reading, mark):
            around = shown[max(position - 1, 0) : position + 2]
            shown[position] = all(around)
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


def _may_show(reading: Reading, mark: Mark) -> bool:
    tokens = reading.tokens[mark.start : mark.end]
    if mark.kind in _NEVER_SHOWN or any(sum(map(str.isdigit, t.text)) > 2 for t in tokens):
        return False
    if mark.kind is Kind.NUMBER:  # a house number, unless it stands beside a time
        position = reading.marks.index(mark)
        around = reading.marks[max(position - 1, 0) : position + 2]
        return any(other.kind in _TIME_KINDS for other in around)
    return True


def _is_short_number(reading: Reading, mark: Mark) -> bool:
    return any(token.type in ("number", "date") for token in reading.tokens[mark.start : mark.end])
