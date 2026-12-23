"""Rules that turn one message into facts. Anything we cannot place is reported, not guessed."""

import re
from collections.abc import Sequence
from dataclasses import dataclass, field

from app.core.rules import Slot
from app.language.lexicon import Kind
from app.language.normalize import normalize
from app.language.reader import LANGUAGES_OF_WORD, Mark, Reading, read
from app.language.stop import TAMIL_DO_NOT, asks_to_stop
from app.language.types import DayWords, Language, Note, Understood, Want

_ENDS_CLAUSE = {Kind.BREAK, Kind.AND, Kind.BUT}
_SMALL_TALK = {Kind.FILLER, Kind.VOCATIVE, Kind.TO, Kind.EMOJI, Kind.THANKS, Kind.BREAK}
_PASSED_OVER = {  # may stand between a negation and the day that it negates
    *(Kind.FILLER, Kind.TO, Kind.VOCATIVE, Kind.MOVE, Kind.VAGUE, Kind.KIN, Kind.OCLOCK),
    *(Kind.BEFORE, Kind.ADDRESS, Kind.UNKNOWN),
}
_NEGATIONS = {Kind.NOT, Kind.NAHI}
_PLAIN_NO = {Kind.NO, Kind.NAHI}
_CORRECTIONS = {Kind.FIX, Kind.NO, Kind.NOT, Kind.NAHI, Kind.SWAP_BEFORE, Kind.SWAP_AFTER}
_ALWAYS_UNKNOWN = {
    *(Kind.UNKNOWN, Kind.QUESTION, Kind.IF, Kind.MONTH, Kind.PLACE_PART),
    *(Kind.WEEKS, Kind.ORDINAL, Kind.DATE_WORD),
}
_UNKNOWN_ALONE = {  # clear beside a day or a request, but "yes, but later" is not a yes
    *(Kind.VAGUE, Kind.CALL, Kind.BEFORE, Kind.KIN, Kind.KIN_TO, Kind.TAKE, Kind.GIVE),
    *(
        Kind.LATER,
        Kind.WITHIN,
        Kind.BUT,
        Kind.CHANGE,
        Kind.ADDRESS,
        Kind.PAY,
        Kind.ONLINE,
        Kind.AGENT,
        Kind.PM,
    ),
}
# "Friday ke baad", "after Friday": some later day, so the customer has to name it.
_AFTER = {"baad", "bad", "ke baad", "k baad", "बाद", "के बाद", "பிறகு", "அப்புறம்", "apram"}
_CASE_WORDS = {"ko", "ke", "ki", "ka", "se", "को", "के", "की", "का", "से", "kitta"}
_OTHER_NUMBER = re.compile(
    r"\b(?:otp|id|awb|order)\W*(?:(?:no|number|id|is|hai)\W*)*$", re.IGNORECASE
)  # what stands before a code that is no pincode
_WANTS_BY_WEIGHT = (Want.HUMAN, Want.RETURN, Want.ADDRESS, Want.PAY_ONLINE, Want.DISCOUNT)
_EXACTNESS = ("beyond", "day", "offset", "weekday")
_PHONE_DIGITS = 9
_CLOCK_HOURS = 12
_DIGITS = re.compile(r"\d+(?:[ -]\d+)*")
_PINCODE = {5, 6}  # five digits: one was forgotten, and the wish is still clear


def understand(text: str) -> Understood:
    reading = read(text)
    if all(token.type == "sign" and token.word in ",.!?;:।…()" for token in reading.tokens):
        return Understood(empty=True)
    return _Message(normalize(text), reading).facts()


@dataclass(slots=True)
class _Clause:
    marks: list[Mark]
    past: bool = False
    negated: set[int] = field(default_factory=set)  # positions of days, slots and yes words
    used: set[int] = field(default_factory=set)  # negations that belong to a day or slot

    def has(self, *kinds: Kind) -> bool:
        return any(mark.kind in kinds for mark in self.marks)

    def kind_at(self, position: int) -> Kind | None:
        return self.marks[position].kind if 0 <= position < len(self.marks) else None


class _Message:
    def __init__(self, text: str, reading: Reading) -> None:
        self._text = text
        self._reading = reading
        self._marks = _settle(reading)
        self._clauses = [_Clause(marks) for marks in _cut(reading, self._marks)]
        for clause in self._clauses:
            clause.past = clause.has(Kind.PAST)
            _negate(clause)
        self._has_if = any(mark.kind is Kind.IF for mark in self._marks)

    def facts(self) -> Understood:
        day, slot, unclear = self._time()
        note = self._note()
        want = self._want(timed=day is not None or slot is not None)
        yes = self._yes()
        named = day is not None or slot is not None
        stop = asks_to_stop(self._reading.tokens)
        no, thanks = self._no(), self._has(Kind.THANKS)
        nothing_else = all(mark.kind in _SMALL_TALK | _PLAIN_NO for mark in self._marks)
        return Understood(
            stop=stop,
            yes=yes,
            no=no,
            day=day,
            slot=slot,
            note=note,
            want=want,
            thanks=thanks,
            no_thanks=no and thanks and nothing_else,
            abuse=self._has(Kind.ABUSE),
            unknown=not stop  # nothing else matters then
            and (
                unclear
                or self._unplaced(settled=named or note is not None or want is not None)
                or (yes and not named and "?" in self._text)
            ),
            language=_language(self._reading),
        )

    def _has(self, kind: Kind) -> bool:
        return any(mark.kind is kind for mark in self._marks)

    # Day and slot

    def _time(self) -> tuple[DayWords | None, Slot | None, bool]:
        """The wish that is left after past days, negations and corrections."""
        days = _Choice()
        slots = _Choice()
        some_later_day = False
        for clause in self._clauses:
            counts = _speaks_of_delivery(clause)
            for position, mark in enumerate(clause.marks):
                if mark.kind in _CORRECTIONS:
                    days.correct()
                    slots.correct()
                elif mark.kind is Kind.OR:
                    days.alternative()
                elif mark.kind is Kind.MOVE:
                    days.interrupt()
                elif not counts:
                    continue
                elif mark.kind is Kind.DAY and self._means_later(clause, position):
                    some_later_day = True
                elif mark.kind is Kind.DAY:
                    days.add(mark.value, negated=position in clause.negated)
                elif mark.kind is Kind.SLOT:
                    slots.add(mark.value, negated=position in clause.negated)
            days.interrupt()
        # "Kal shaam nahi, subah": only the slot was refused, so the day still stands.
        if slots.kept and slots.refused and not days.kept and days.refused:
            days.kept = days.refused[-1:]
        day = _merge_days(days.kept) if days.mergeable else _only(days.kept)
        slot = _only(slots.kept)
        unclear = (
            some_later_day
            or (day is None and bool(days.kept))
            or (slot is None and bool(slots.kept))
        )
        return (
            day if isinstance(day, DayWords) else None,
            slot if isinstance(slot, Slot) else None,
            unclear,
        )

    def _means_later(self, clause: _Clause, position: int) -> bool:
        before = clause.marks[position - 1 : position]
        after = clause.marks[position + 1 : position + 2]
        return any(self._reading.words(mark) == "after" for mark in before) or any(
            self._reading.words(mark) in _AFTER for mark in after
        )

    # Answers

    def _yes(self) -> bool:
        for clause in self._clauses:
            for position, mark in enumerate(clause.marks):
                if mark.kind is Kind.YES and position not in clause.negated:
                    return True
        return self._has(Kind.AGREE) and all(
            mark.kind in _SMALL_TALK | {Kind.AGREE} for mark in self._marks
        )

    def _no(self) -> bool:
        for clause in self._clauses:
            if clause.past:
                continue
            for position, mark in enumerate(clause.marks):
                if mark.kind is Kind.NO or (
                    mark.kind is Kind.WRONG and not clause.has(Kind.ADDRESS)
                ):
                    return True
                about_other = clause.kind_at(position - 1) in (Kind.CALL, Kind.WANT)
                if mark.kind in _NEGATIONS and not about_other:
                    return True
        return False

    def _note(self) -> Note | None:
        usable = [
            clause
            for clause in self._clauses
            if not (clause.past or clause.has(Kind.QUESTION) or clause.has(Kind.NOT, Kind.NAHI))
        ]
        if self._has_if:
            return None
        if any(c.has(Kind.CALL) for c in usable) and any(c.has(Kind.BEFORE) for c in usable):
            return "CALL BEFORE ARRIVAL"
        if any(self._hands_to_family(clause) for clause in usable):
            return "HAND TO FAMILY AT HOME"
        return None

    def _hands_to_family(self, clause: _Clause) -> bool:
        takes = [mark for mark in clause.marks if mark.kind is Kind.TAKE]
        gives = clause.has(Kind.GIVE) or any(self._reading.gives(mark) for mark in clause.marks)
        if clause.has(Kind.KIN) and takes:
            return True
        if clause.has(Kind.VOCATIVE) and any(mark.value is not None for mark in takes):
            return True
        if clause.has(Kind.KIN_TO) and (gives or takes):
            return True
        if not gives:
            return False
        if clause.has(Kind.GIVE) and clause.has(Kind.KIN):
            return True
        return any(
            mark.kind in (Kind.KIN, Kind.VOCATIVE) and clause.kind_at(position + 1) is Kind.TO
            for position, mark in enumerate(clause.marks)
        )

    # Requests

    def _want(self, *, timed: bool) -> Want | None:
        wants = {want for clause in self._clauses for want in _wants(clause)}
        if self._names_pincode():
            wants.add(Want.ADDRESS)
        if timed and self._has_if:
            wants.discard(Want.RETURN)  # "come tomorrow, otherwise cancel" is about tomorrow
        return next((want for want in _WANTS_BY_WEIGHT if want in wants), None)

    def _names_pincode(self) -> bool:
        for found in _DIGITS.finditer(self._text):
            if _OTHER_NUMBER.search(self._text[max(found.start() - 30, 0) : found.start()]):
                continue
            groups = re.split(r"[ -]", found[0])
            total = sum(map(len, groups))
            if total in _PINCODE:
                return True
            if total < _PHONE_DIGITS and any(len(group) in _PINCODE for group in groups):
                return True
        return False

    # Doubt

    def _unplaced(self, *, settled: bool) -> bool:
        """True when a word is left that could change the meaning."""
        has_slot = self._has(Kind.SLOT)
        for clause in self._clauses:
            if clause.past and not settled:
                return True
            for position, mark in enumerate(clause.marks):
                if mark.kind in _ALWAYS_UNKNOWN or (mark.kind in _UNKNOWN_ALONE and not settled):
                    return True
                if not settled and self._is_a_person(clause, position):
                    return True  # "bhai ko" is a person and no longer a greeting
                if mark.kind is Kind.NUMBER and not (has_slot and self._is_hour(mark)):
                    return True
                if mark.kind is Kind.WANT and _is_refused(clause, position):
                    return True
        return self._has(Kind.BUT) and not settled

    def _is_a_person(self, clause: _Clause, position: int) -> bool:
        following = clause.marks[position + 1 : position + 2]
        return clause.kind_at(position) is Kind.VOCATIVE and any(
            self._reading.words(mark) in _CASE_WORDS for mark in following
        )

    def _is_hour(self, mark: Mark) -> bool:
        digits = self._reading.words(mark)
        return len(digits) <= 2 and 1 <= int(digits) <= _CLOCK_HOURS


@dataclass(slots=True)
class _Choice:
    """The days, or the slots, that a message names one after the other."""

    kept: list[object] = field(default_factory=list)
    refused: list[object] = field(default_factory=list)
    mergeable: bool = True  # "Friday 25 Dec" is one day, "today or Friday" is two
    _corrected: bool = False
    _interrupted: bool = False

    def add(self, value: object, *, negated: bool) -> None:
        if negated:
            self.refused.append(value)
            return
        if self._corrected:
            self.kept.clear()
            self.mergeable = True
        elif self.kept and self._interrupted:
            self.mergeable = False
        self._corrected = self._interrupted = False
        if value not in self.kept:
            self.kept.append(value)

    def correct(self) -> None:
        self._corrected = True

    def alternative(self) -> None:
        self._interrupted = True

    def interrupt(self) -> None:
        if self.kept:
            self._interrupted = True


def _only(values: Sequence[object]) -> object | None:
    return values[0] if len(values) == 1 else None


def _has_form(day: object, form: str) -> bool:
    value = getattr(day, form)
    return value is not None and value is not False  # today is offset 0, so no truth test


def _merge_days(days: Sequence[object]) -> object | None:
    """ "Friday 25 Dec" and "tomorrow, Friday": keep the more exact of the two forms."""
    for form in _EXACTNESS:
        named = [day for day in days if _has_form(day, form)]
        if named:
            return _only(named)
    return None


def _settle(reading: Reading) -> list[Mark]:
    """Decide the few words whose meaning depends on their neighbours."""
    marks = list(reading.marks)
    names_slot = any(mark.kind is Kind.SLOT for mark in marks)
    for position, mark in enumerate(marks):
        before = marks[position - 1].kind if position else Kind.BREAK
        after = marks[position + 1].kind if position + 1 < len(marks) else Kind.BREAK
        kind, value = mark.kind, mark.value
        if kind is Kind.TOM:
            beside_slot = Kind.SLOT in (before, after)
            kind, value = (Kind.DAY, DayWords(offset=1)) if beside_slot else (Kind.UNKNOWN, None)
        elif kind is Kind.THE:  # English never ends a clause with "the", Hindi "aaye the" does
            kind = Kind.PAST if after in _ENDS_CLAUSE and before is not Kind.BREAK else Kind.FILLER
        elif kind is Kind.PAR:
            joins = {*_ENDS_CLAUSE, Kind.YES, Kind.AGREE, Kind.PAST, Kind.NO, Kind.NAHI}
            kind = Kind.BUT if before in joins else Kind.FILLER
        elif kind is Kind.NA:
            alone = before in _ENDS_CLAUSE and after is not Kind.DAY
            kind = Kind.NAHI if alone or reading.is_verb_at(mark.end) else Kind.FILLER
        elif kind is Kind.OCLOCK and not names_slot:  # "kal 5 baje", but not "raat 9 baje"
            kind = Kind.SLOT
        elif kind is Kind.AM:
            kind = Kind.FILLER
        marks[position] = Mark(kind, value, mark.start, mark.end)
    return marks


def _cut(reading: Reading, marks: Sequence[Mark]) -> list[list[Mark]]:
    """Clauses, because "kal koi nahi aaya, aaj bhej do" holds a complaint and a wish."""
    pieces: list[tuple[list[Mark], str]] = []
    current: list[Mark] = []
    for mark in marks:
        if mark.kind in _ENDS_CLAUSE:
            pieces.append((current, reading.words(mark)))
            current = []
        else:
            current.append(mark)
    pieces.append((current, ""))
    clauses: list[list[Mark]] = []
    carried: list[Mark] = []
    for index, (piece, separator) in enumerate(pieces):
        following = pieces[index + 1][0] if index + 1 < len(pieces) else []
        if separator == "," and piece and _is_only_time(piece) and _is_past_without_day(following):
            carried = [*carried, *piece]  # "kal, koi nahi aaya"
            continue
        clauses.extend(_cut_after_past([*carried, *piece]))
        carried = []
    return [clause for clause in clauses if clause]


def _is_only_time(marks: Sequence[Mark]) -> bool:
    return all(mark.kind in (Kind.DAY, Kind.SLOT, Kind.FILLER, Kind.TO) for mark in marks)


def _is_past_without_day(marks: Sequence[Mark]) -> bool:
    kinds = {mark.kind for mark in marks}
    return Kind.PAST in kinds and Kind.DAY not in kinds


def _cut_after_past(marks: list[Mark]) -> list[list[Mark]]:
    """People leave out commas: "kal koi nahi aaya | aaj shaam bhej do"."""
    past = [i for i, mark in enumerate(marks) if mark.kind is Kind.PAST]
    days = [i for i, mark in enumerate(marks) if mark.kind is Kind.DAY]
    if not past or len(days) < 2:
        return [marks]
    start = days[-1]
    while start and marks[start - 1].kind is Kind.MOVE:
        start -= 1
    wish = {mark.kind for mark in marks[start:]}
    if past[0] < start and past[-1] < start and days[0] < start and Kind.MOVE in wish:
        return [marks[:start], marks[start:]]
    return [marks]


def _speaks_of_delivery(clause: _Clause) -> bool:
    """Whether a day in this clause is a wish: not the past, and not today's cricket score."""
    if clause.past:
        return False
    if clause.has(Kind.MOVE):
        return True
    if clause.has(Kind.CALL) and not clause.has(Kind.BEFORE):
        return False  # "call me tomorrow" is not a delivery day
    if clause.has(Kind.QUESTION):
        return False
    return not clause.has(Kind.UNKNOWN) or (clause.has(Kind.DAY) and clause.has(Kind.SLOT))


def _negate(clause: _Clause) -> None:
    for position, mark in enumerate(clause.marks):
        if mark.kind in (Kind.NOT, Kind.SWAP_AFTER):
            ahead, passed_verb = _reach(clause, position, 1)
            behind, _ = _reach(clause, position, -1)
            times_behind = [i for i in behind if clause.marks[i].kind is not Kind.YES]
            # "tomorrow I am not at home, Friday": the day before it is the refused one.
            hit = behind if times_behind and (passed_verb or not ahead) else ahead
        elif mark.kind in (Kind.NAHI, Kind.SWAP_BEFORE) or (
            mark.kind is Kind.NO and position == len(clause.marks) - 1
        ):
            hit, _ = _reach(clause, position, -1)
        else:
            continue
        clause.negated.update(hit)
        if any(clause.marks[i].kind is not Kind.YES for i in hit):
            clause.used.add(position)


def _reach(clause: _Clause, position: int, step: int) -> tuple[list[int], bool]:
    """The nearest day and slot in one direction, or the yes word right beside the negation."""
    hit: list[int] = []
    seen: set[Kind] = set()
    passed_verb = passed_any = False
    at = position + step
    while (kind := clause.kind_at(at)) is not None:
        mark = clause.marks[at]
        if kind in (Kind.DAY, Kind.SLOT):
            if kind in seen:
                break
            seen.add(kind)
            hit.append(at)
        elif kind in (Kind.YES, Kind.AGREE):
            if not hit and not passed_any:
                hit.append(at)
            break
        elif kind is Kind.WANT and mark.start == clause.marks[position].start:
            pass  # "nahi chahiye" is one phrase with two meanings
        elif kind not in _PASSED_OVER:
            break
        elif kind not in (Kind.FILLER, Kind.TO):
            passed_any = True
            passed_verb = passed_verb or (kind is Kind.MOVE and not hit)
        at += step
    return hit, passed_verb


def _is_refused(clause: _Clause, position: int) -> bool:
    """ "cancel mat karo", "don't cancel": the opposite of the request."""
    mark = clause.marks[position]
    pairs = [clause.marks[i] for i in (position - 2, position - 1) if clause.kind_at(i) is Kind.NOT]
    pairs += [
        clause.marks[i]
        for i in (position + 1, position + 2)
        if clause.kind_at(i) is Kind.NAHI and clause.kind_at(i + 1) is not Kind.WANT
    ]
    return any(negation.start != mark.start for negation in pairs)


def _wants(clause: _Clause) -> set[Want]:
    wants: set[Want] = set()
    negated = clause.has(Kind.NOT, Kind.NAHI)
    for position, mark in enumerate(clause.marks):
        if mark.kind is not Kind.WANT or not isinstance(mark.value, Want):
            continue
        if _is_refused(clause, position):
            continue
        if mark.value is Want.RETURN:
            pair = clause.kind_at(position - 1) in _NEGATIONS and (
                clause.marks[position - 1].start == mark.start
            )
            if pair and (position - 1 in clause.used or _is_about_something_else(clause, position)):
                continue  # "kal nahi chahiye" refuses the day, not the parcel
            if clause.past and clause.has(Kind.QUESTION):
                continue  # "why was it cancelled" is a complaint
        wants.add(mark.value)
    if clause.has(Kind.PAY) and clause.has(Kind.ONLINE) and not (negated or clause.past):
        wants.add(Want.PAY_ONLINE)
    if clause.has(Kind.AGENT) and not (negated or clause.past or clause.has(Kind.MOVE)):
        wants.add(Want.HUMAN)
    # "address galat hai" and "ye mera address nahi hai", but not "address change mat karo".
    moved = clause.has(Kind.CHANGE, Kind.WRONG) != negated
    if clause.has(Kind.ADDRESS) and moved and not clause.used:
        wants.add(Want.ADDRESS)
    return wants


def _is_about_something_else(clause: _Clause, position: int) -> bool:
    others = (Kind.PAY, Kind.ONLINE, Kind.CALL, Kind.ADDRESS, Kind.AGENT)
    return clause.has(*others) or any(
        mark.kind is Kind.WANT and index != position for index, mark in enumerate(clause.marks)
    )


# Hindi word lists hold these too, but they say nothing about the language.
_ENGLISH_TOO = (
    "use bus bar log shift den price rate problem time pin week waste band extra kind man "
    "call panni book collect receive accept fellow night"
)


def _is_calendar(reading: Reading, mark: Mark) -> bool:
    """An English date or weekday, or a word that belongs to no language."""
    if mark.kind in (Kind.YES, Kind.BREAK, Kind.NUMBER) or (
        isinstance(mark.value, DayWords) and (mark.value.weekday, mark.value.day) != (None, None)
    ):
        words = [token.word for token in reading.tokens[mark.start : mark.end]]
        return all(LANGUAGES_OF_WORD.get(w, {None}) & {None, Language.ENGLISH} for w in words)
    return False


def _language(reading: Reading) -> Language | None:
    """The language to answer in. None when the words are the same in every language."""
    letters = "".join(token.text for token in reading.tokens)
    if all(_is_calendar(reading, mark) for mark in reading.marks):
        return None  # everybody writes "Friday", "25 Dec" and "ok"
    hindi = len(re.findall("[\u0900-\u097f]", letters))
    tamil = len(re.findall("[\u0b80-\u0bff]", letters))
    if hindi or tamil:
        return Language.HINDI if hindi > tamil else Language.TAMIL
    counts = dict.fromkeys((Language.ENGLISH, Language.HINGLISH, Language.TAMIL), 0)
    for token in reading.tokens:
        languages = LANGUAGES_OF_WORD.get(token.word, set())
        if TAMIL_DO_NOT.fullmatch(token.word):
            languages = {Language.TAMIL}
        if token.word not in _ENGLISH_TOO.split() and len(languages) == 1:
            (language,) = languages
            if language in counts:
                counts[language] += 1
    if counts[Language.TAMIL] and counts[Language.TAMIL] >= counts[Language.HINGLISH]:
        return Language.TAMIL
    if counts[Language.HINGLISH]:
        return Language.HINGLISH
    return Language.ENGLISH if counts[Language.ENGLISH] else None
