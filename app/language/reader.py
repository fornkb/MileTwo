"""Cut a message into words and look each one up. No judgement about the message as a whole."""

import re
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass

from app.core.rules import SLOT_ENDS, Slot
from app.language.lexicon import COUNTS, Entry, Kind, Meaning, entries
from app.language.normalize import normalize
from app.language.types import DayWords, Language

# Python's \w misses the vowel signs of Hindi and Tamil, so they are named here.
_SIGNS = "\u0900-\u0903\u093a-\u093c\u093e-\u094f\u0951-\u0957\u0962\u0963\u0b82\u0bbe-\u0bcd\u0bd7"
_LETTERS = rf"(?:[^\W\d_]|[{_SIGNS}])+"
_TOKEN = re.compile(
    rf"""
    (?P<link>(?<!\S)(?:\S*@\S*|\S*://\S*|www\.\S*|\S+\.(?:com|in|net|org|co)\b\S*))
    |(?P<date>(?<!\d)\d{{1,2}}(?P<sep>[/.-])\d{{1,2}}(?P=sep)(?:\d{{4}}|\d{{2}})(?!\d)
        |(?<!\d)\d{{1,2}}/\d{{1,2}}(?![\d/])
        |(?<!\d)(?:1[3-9]|2\d|3[01])-(?:0?[1-9]|1[0-2])(?![\d-]))
    |(?P<clock>(?<!\d)\d{{1,2}}[:.]\d{{2}}(?!\d))
    |(?P<number>\d+)
    |(?P<word>[ap]\.\s?m\b\.?|{_LETTERS}(?:['’]{_LETTERS})*)
    |(?P<sign>\S)
    """,
    re.VERBOSE | re.IGNORECASE,
)
_BREAKS = set(",.!?;:।…()\n")
_NOISE = set("\"'’‘“”`*_-–—/\\~^|+=<>[]{}#&•·") | {chr(c) for c in range(0x1F3FB, 0x1F400)}
_FOLD = str.maketrans({"\u093c": None, "\u0901": "\u0902", "'": None, "’": None, ".": None})
_THRICE = re.compile(r"(.)\1{2,}")
_DOUBLED_END = re.compile(r"([a-z]+([a-z]))\2[.!]*")
_LAST_DAY = 31
_MONTHS = 12
_FARTHEST = 30
_NOON = 12
_HOURS = 24
_FIRST_MORNING_HOUR = 8
_CENTURY = 2000


@dataclass(frozen=True, slots=True)
class Token:
    text: str
    word: str  # folded for lookup
    type: str
    at: int = 0  # where it starts in the normalised message


@dataclass(frozen=True, slots=True)
class Mark:
    """One recognised phrase, or one unknown word."""

    kind: Kind
    value: object = None
    start: int = 0
    end: int = 0  # both count tokens
    hours: tuple[tuple[int, ...], ...] = ()  # each hour that is named, in all its readings


@dataclass(frozen=True, slots=True)
class Reading:
    tokens: Sequence[Token]
    marks: Sequence[Mark]

    def words(self, mark: Mark) -> str:
        return " ".join(token.word for token in self.tokens[mark.start : mark.end])

    def may_be(self, mark: Mark, kind: Kind) -> bool:
        """ "de do" is a delivery verb, and after a person it also means "hand over"."""
        words = tuple(token.word for token in self.tokens[mark.start : mark.end])
        return any(meaning[0].kind is kind for meaning in _PHRASES.get(words, ()))

    def is_place_number(self, mark: Mark) -> bool:
        """The "no" in "no 19", and the "3rd" in "3rd cross"."""
        after = self.tokens[mark.end : mark.end + 1]
        if self.words(mark) == "no":
            return bool(after) and after[0].type == "number"
        return mark.kind is Kind.UNKNOWN and self.tokens[mark.start].type == "number"

    def is_verb_at(self, at: int) -> bool:
        """Whether "na" before this word means "do not"."""
        word = self.tokens[at].word if at < len(self.tokens) else ""
        return word.startswith(("kar", "kr", "bhej", "aa", "कर", "भेज", "आ"))


def fold(word: str) -> str:
    return word.casefold().translate(_FOLD).replace(" ", "")


def tokenize(text: str) -> list[Token]:
    tokens = []
    for found in _TOKEN.finditer(normalize(text)):
        kind, piece = found.lastgroup or "sign", found[0]
        if found["date"]:
            kind = "date"
        if kind == "sign" and piece in _NOISE:
            continue
        tokens.append(
            Token(
                piece,
                piece if kind in ("date", "clock", "sign") else fold(piece),
                kind,
                found.start(),
            )
        )
    return tokens


def _build() -> tuple[dict[tuple[str, ...], list[Meaning]], dict[str, set[Language | None]]]:
    phrases: dict[tuple[str, ...], list[Meaning]] = defaultdict(list)
    languages: dict[str, set[Language | None]] = defaultdict(set)
    for language, phrase, meaning in entries():
        words = tuple(token.word for token in tokenize(phrase))
        phrases[words].append(meaning)
        for word in words:
            languages[word].add(language)
    return dict(phrases), dict(languages)


_PHRASES, LANGUAGES_OF_WORD = _build()
_LONGEST = max(len(words) for words in _PHRASES)


def _known_spelling(word: str) -> str:
    """ "haaaan" and "pleasee" style stretching: fold only where a letter comes three times."""
    if word in LANGUAGES_OF_WORD or not _THRICE.search(word):
        return word
    for keep in (r"\1\1", r"\1"):
        shorter = _THRICE.sub(keep, word)
        if shorter in LANGUAGES_OF_WORD:
            return shorter
    return word


def reply_spelling(text: str) -> str:
    """Only a standalone yes or no can lose a doubled final letter. Keep questions intact."""
    match = _DOUBLED_END.fullmatch(text.strip().lower())
    if not match:
        return text
    shorter = match[1]
    if shorter + match[2] in LANGUAGES_OF_WORD:
        return text
    word = _known_spelling(shorter)
    meanings = _PHRASES.get((word,), ())
    if len(meanings) != 1 or len(meanings[0]) != 1:
        return text
    if meanings[0][0].kind in (Kind.YES, Kind.AGREE, Kind.NO, Kind.NAHI):
        return word
    return text


_TAMIL_TIMES = {
    words[0]
    for language, phrase, meaning in entries()
    if language is Language.TAMIL
    and meaning[0].kind in (Kind.DAY, Kind.SLOT)
    and len(words := tuple(token.word for token in tokenize(phrase))) == 1
}
# "Today itself", "in the evening": Tamil adds that to the end of the word, so the day or slot
# stands before it. Each pair is (what is added, what the plain word has there).
_TAMIL_ENDINGS = (
    *(("யே", ""), ("ே", "்"), ("ே", "ு"), ("மா", "ம்"), ("மாக", "ம்")),
    *(("ae", ""), ("ey", ""), ("aa", ""), ("e", "u"), ("ke", "ku"), ("e", ""), ("a", "")),
    ("", "்"),
)


_LONG_ENOUGH = 6


def _without_ending(word: str) -> str:
    """Only for words that are in no list, and only when a Tamil day or slot is left.

    Short ones in Latin letters are left alone. "Sania" is a name and not a Saturday.
    """
    if word in LANGUAGES_OF_WORD:
        return word
    for added, plain in _TAMIL_ENDINGS:
        shorter = word.removesuffix(added) + plain
        safe = len(shorter) >= _LONG_ENOUGH or not shorter.isascii()
        if word.endswith(added) and shorter in _TAMIL_TIMES and safe:
            return shorter
    return word


def read(text: str) -> Reading:
    tokens = [
        Token(t.text, _without_ending(_known_spelling(t.word)), t.type, t.at)
        for t in tokenize(text)
    ]
    return Reading(tokens, _Reader(tokens).marks())


class _Reader:
    def __init__(self, tokens: Sequence[Token]) -> None:
        self._tokens = tokens
        self._words = tuple(token.word for token in tokens)

    def marks(self) -> list[Mark]:
        marks: list[Mark] = []
        at = 0
        while at < len(self._tokens):
            found = self._days_later(at) or self._date(at) or self._time(at) or self._phrase(at)
            marks.extend(found)
            at = found[-1].end
        return marks

    # Each reader returns the marks that start at a token, or nothing.

    def _phrase(self, at: int) -> list[Mark]:
        for size in range(min(_LONGEST, len(self._words) - at), 0, -1):
            meanings = _PHRASES.get(self._words[at : at + size])
            if meanings:
                return [self._mark(entry, at, at + size) for entry in meanings[0]]
        token = self._tokens[at]
        if token.type == "sign":
            kind = Kind.BREAK if token.word in _BREAKS else Kind.UNKNOWN
        else:
            kind = Kind.NUMBER if token.type == "number" else Kind.UNKNOWN
        return [Mark(kind, None, at, at + 1)]

    def _mark(self, entry: Entry, start: int, end: int) -> Mark:
        return Mark(entry.kind, entry.value, start, end)

    def _role(self, at: int, *kinds: Kind) -> tuple[int, Entry | None]:
        """The end of the longest phrase at a token that can play one of these roles."""
        for size in range(min(_LONGEST, len(self._words) - at), 0, -1):
            for meaning in _PHRASES.get(self._words[at : at + size], ()):
                if meaning[0].kind in kinds:
                    return at + size, meaning[0]
        return at, None

    def _number(self, at: int, highest: int) -> int | None:
        if at < len(self._tokens) and self._tokens[at].type == "number":
            digits = self._tokens[at].word
            if len(digits) <= 2 and 1 <= int(digits) <= highest:
                return int(digits)
        return None

    def _days_later(self, at: int) -> list[Mark]:
        first, within = self._role(at, Kind.WITHIN)
        if first >= len(self._words):
            return []
        count = self._number(first, 99) or COUNTS.get(self._words[first])
        unit_end, unit = self._role(first + 1, Kind.DAYS, Kind.WEEKS)
        if count is None or unit is None:
            return []
        end, later = self._role(unit_end, Kind.LATER)
        if within is None and later is None:
            return []
        days = count * 7 if unit.kind is Kind.WEEKS else count
        day = DayWords(beyond=True) if days > _FARTHEST else DayWords(offset=days)
        return [Mark(Kind.DAY, day, at, end)]

    def _date(self, at: int) -> list[Mark]:
        if self._tokens[at].type == "date":
            day, month, *rest = (int(part) for part in re.split(r"[/.-]", self._words[at]))
            if not (1 <= day <= _LAST_DAY and 1 <= month <= _MONTHS):
                return []
            year = rest[0] + (_CENTURY if rest[0] < _CENTURY else 0) if rest else None
            return [Mark(Kind.DAY, DayWords(day=day, month=month, year=year), at, at + 1)]
        after_month, month_name = self._role(at, Kind.MONTH)
        if month_name and (number := self._number(after_month, _LAST_DAY)):
            end, _ = self._role(after_month + 1, Kind.ORDINAL)
            return [self._month_day(number, month_name, at, end)]
        after_label, label = self._role(at, Kind.DATE_WORD)
        if label and (number := self._number(after_label, _LAST_DAY)):
            return [Mark(Kind.DAY, DayWords(day=number), at, after_label + 1)]
        number = self._number(at, _LAST_DAY)
        if number is None:
            return []
        end, ordinal = self._role(at + 1, Kind.ORDINAL)
        after_of = end + 1 if self._words[end : end + 1] == ("of",) else end
        after_month, month_name = self._role(after_of, Kind.MONTH)
        if month_name:
            return [self._month_day(number, month_name, at, after_month)]
        if ordinal:
            return [self._ordinal(number, at, end)]
        end, label = self._role(at + 1, Kind.DATE_WORD, Kind.TO)
        return [Mark(Kind.DAY, DayWords(day=number), at, end)] if label else []

    def _month_day(self, number: int, month: Entry, start: int, end: int) -> Mark:
        year = None
        if re.fullmatch(r"20\d\d", "".join(self._words[end : end + 1])):
            year = int(self._words[end])
            end += 1
        assert isinstance(month.value, int)  # noqa: S101
        return Mark(Kind.DAY, DayWords(day=number, month=month.value, year=year), start, end)

    def _ordinal(self, number: int, start: int, end: int) -> Mark:
        """ "24th" is a date, "2nd floor" and "4th Sharma street" are not."""
        if end < len(self._words):
            _, place = self._role(end, Kind.PLACE_PART)
            if place or self._phrase(end)[0].kind in (Kind.UNKNOWN, Kind.NUMBER):
                return Mark(Kind.UNKNOWN, None, start, end)
        return Mark(Kind.DAY, DayWords(day=number), start, end)

    def _time(self, at: int) -> list[Mark]:
        """ "5 pm" and "5 to 7 pm" name a slot. "5 baje" only suggests one."""
        first = self._hour(at)
        if first is None:
            return []
        after = at + 1
        if self._words[after : after + 1] in (("to",), ("se",), ("and",), ("से",)):
            after += 1
        last = self._hour(after)
        end, half = self._role(at + 1 if last is None else after + 1, Kind.AM, Kind.PM, Kind.OCLOCK)
        if half is None:
            end = at + 1
            if self._tokens[at].type != "clock":
                return []
        if half is None or half.kind is Kind.OCLOCK:
            hours = tuple(readings_of(hour) for hour in (first, last) if hour is not None)
            if first > _NOON:
                return [Mark(Kind.SLOT, _slot_at(first), at, end, hours)]
            return [Mark(Kind.OCLOCK, _likely_slot(first), at, end, hours)]
        pm = half.kind is Kind.PM
        until = () if last is None else ((_full_hour(last, pm=pm),),)
        if last is not None and pm and first % _NOON > last % _NOON:
            pm = False  # "11 to 1 pm" starts before noon
        hour = _full_hour(first, pm=pm)
        return [Mark(Kind.SLOT, _slot_at(hour), at, end, ((hour,), *until))]

    def _hour(self, at: int) -> int | None:
        if at < len(self._tokens) and self._tokens[at].type == "clock":
            hour = int(re.split(r"[:.]", self._words[at])[0])
            return hour if hour < _HOURS else None
        return self._number(at, _HOURS - 1)


def _full_hour(hour: int, *, pm: bool) -> int:
    return hour if hour > _NOON else hour % _NOON + (_NOON if pm else 0)


def readings_of(hour: int) -> tuple[int, ...]:
    """ "7" can be in the morning or in the evening."""
    return (hour,) if hour > _NOON else (hour, hour % _NOON + _NOON)


def _likely_slot(hour: int) -> Slot:
    """Nobody asks for a parcel at 5 in the morning, so 1 to 7 without am or pm is after noon."""
    return _slot_at(hour + _NOON if hour < _FIRST_MORNING_HOUR else hour)


def _slot_at(hour: int) -> Slot:
    for slot, ends in SLOT_ENDS.items():
        if hour < ends.hour:
            return slot
    return Slot.EVENING
