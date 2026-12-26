"""Rules that turn one message into facts. Anything we cannot place is reported, not guessed."""

import re
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass, field

from app.core.rules import SLOT_ENDS, Slot
from app.language.lexicon import Hint, Kind
from app.language.normalize import normalize
from app.language.reader import LANGUAGES_OF_WORD, Mark, Reading, fold, read, readings_of
from app.language.stop import TAMIL_DO_NOT, asks_to_stop, may_ask_to_stop
from app.language.types import DayWords, Language, Note, Understood, Want
from app.tms.types import Action


def _word_set(text: str) -> frozenset[str]:
    return frozenset(fold(word) for word in text.split())


_ENDS_CLAUSE = {Kind.BREAK, Kind.AND, Kind.BUT}
_SMALL_TALK = {Kind.FILLER, Kind.VOCATIVE, Kind.TO, Kind.EMOJI, Kind.THANKS, Kind.BREAK}


_COURIER = {Kind.GUARD, Kind.OTHER_PERSON, Kind.SPOT, Kind.LEAVE, Kind.NEAR}
_STRANGE = {*_COURIER, Kind.UNKNOWN, Kind.TOPIC}  # known, but not what our question was about
_PASSED_OVER = {  # may stand between a negation and the day that it negates
    *(Kind.FILLER, Kind.TO, Kind.VOCATIVE, Kind.MOVE, Kind.VAGUE, Kind.KIN, Kind.OCLOCK),
    *(Kind.BEFORE, Kind.ADDRESS),
    *_STRANGE,
}
_NEGATIONS = {Kind.NOT, Kind.NAHI}
_PLAIN_NO = {Kind.NO, Kind.NAHI}
_CORRECTIONS = {Kind.FIX, Kind.NO, Kind.NOT, Kind.NAHI, Kind.SWAP_BEFORE, Kind.SWAP_AFTER}
_ALWAYS_UNKNOWN = {
    *(Kind.QUESTION, Kind.IF, Kind.MONTH, Kind.PLACE_PART),
    *(Kind.WEEKS, Kind.ORDINAL, Kind.DATE_WORD),
    *_STRANGE,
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
# Beside a time these cut the slot down. "Kal shaam tak" only means "tomorrow evening".
_LIMITS_BEFORE = {"after", "before"}
_LIMITS_AFTER = _AFTER | {"pehle", "pahle", "phle", "पहले", "முன்", "முன்னாடி", "munnadi"}
_HOUR_LIMITS_BEFORE = _LIMITS_BEFORE | {"by", "till", "until", "past", "since", "from"}
_HOUR_LIMITS_AFTER = _LIMITS_AFTER | {"tak", "तक", "வரை", "varai", "onwards", "sharp"}
# ASSUMPTION, like SLOT_ENDS: nobody brings a parcel before 8 or after 20 o'clock.
_SLOT_STARTS = {Slot.MORNING: 8, Slot.AFTERNOON: 12, Slot.EVENING: 16}
_CASE_WORDS = {"ko", "ke", "ki", "ka", "se", "को", "के", "की", "का", "से", "kitta"}
_OTHER_NUMBER = re.compile(
    r"\b(?:otp|id|awb|order)\W*(?:(?:no|number|id|is|hai)\W*)*$", re.IGNORECASE
)  # what stands before a code that is no pincode
_WANTS_BY_WEIGHT = (
    *(Want.HUMAN, Want.NOT_ORDERED, Want.RETURN),  # the first two of these say why
    *(Want.ADDRESS, Want.PAY_ONLINE, Want.DISCOUNT),
)
_REFUSALS = {Want.RETURN, Want.NOT_ORDERED}
# Words that only name what an offer is about, so they add nothing to a yes.
_SUBJECT = {
    Action.ADDRESS: {Kind.ADDRESS},
    Action.PAYMENT_MODE: {Kind.PAY, Kind.ONLINE},
}
# "Can you send it?" and "bhej sakte ho kya?" are polite requests, other questions are not.
_POLITE = _word_set(
    "can could would please pls plz sakte sakta sakti skte skta payenge sakoge सकते सकता सकती "
    "कृपया प्लीज mudiyuma முடியுமா"
)
_IS = _word_set("hai h hain hoon hun hu ho है हैं हूं हो")  # ends "ghar pe nahi hoon"
_ME = _word_set("i we maine main mai hum humne मैं मैंने हम हमने naan nan நான்")
_DID = _word_set("kiya kia kiye mila mili hua hui किया मिला मिली हुआ हुई")
_WHY = _word_set("why kyun kyu kyon kiyu kyo क्यों क्यूं ஏன் yen en")
_BARE_GIVE = _word_set("dena dijiye dijiyega dein de do देना दीजिए दीजिएगा दें दो")
_WITH_HAVE = {  # "mujhe chahiye" is about the parcel, "mujhe pizza chahiye" is not
    *(Kind.FILLER, Kind.MOVE, Kind.VOCATIVE, Kind.TO, Kind.YES, Kind.AGREE, Kind.DAY),
    *(Kind.SLOT, Kind.THANKS, Kind.EMOJI, Kind.VAGUE, Kind.THE, Kind.PAR, Kind.OCLOCK),
}
_NOT_A_TOPIC = {  # one of these, and the message may still be about the delivery
    *(Kind.ADDRESS, Kind.PLACE_PART, Kind.NEAR, Kind.CALL, Kind.BEFORE, Kind.AGENT),
    *(Kind.GUARD, Kind.LEAVE, Kind.GIVE, Kind.TAKE),
}
# "Which phone should I buy?" The phone is goods there, and no wish for a call.
_GOODS = _word_set(
    "phone phones mobile mobiles smartphone laptop laptops tablet tablets tv television fridge "
    "cooler ac camera headphone headphones earphones earbuds charger powerbank printer computer "
    "watch smartwatch bike scooter car shoes फोन मोबाइल स्मार्टफोन लैपटॉप टैबलेट टीवी फ्रिज कैमरा घड़ी "
    "बाइक कार जूते போன் ஃபோன் மொபைல் ஸ்மார்ட்போன் லேப்டாப் மடிக்கணினி டிவி கேமரா வாட்ச் பைக் கார் கணினி"
)
_ADVISE = _word_set("suggest suggestion suggestions recommend recommendation सुझाव பரிந்துரை")
_GOOD = _word_set(
    "good best better nice cheap accha acha achha accha achcha acchi achi badhiya badiya sasta "
    "अच्छा अच्छी बढ़िया सस्ता बेस्ट நல்ல சிறந்த பெஸ்ட் nalla sirandha"
)
_WHICH = _word_set(
    "which what kaunsa kaunsi konsa konsi kaun kon कौनसा कौनसी कौन எந்த எது entha endha edhu"
)
_TELL = _word_set(
    "batao bata batado bataiye bataye btao बताओ बता बताइए बताएं சொல்லுங்கள் சொல்லுங்க சொல்லு "
    "sollunga sollungal sollu under below"
)
_BUY = _word_set(
    "buy purchase kharidu kharidun khareedu khareedun kharidna lu lun loon lena खरीदूं खरीदूँ खरीदना "
    "लूं लूँ लेना வாங்கலாம் வாங்கணும் வாங்குவது vaangalam vangalam vaanganum vanganum"
)
_NOT_SHOPPING = _word_set(  # "phone karke batao", "accha phone number batao"
    "number no kar karo karna karke karein kijiye krke kro pe par time call नंबर कर करो करना करके पर "
    "पे நம்பர் எண் பண்ணுங்க பண்ணு செய்யுங்கள் pannunga pannu panni"
)
_EXACTNESS = ("beyond", "month_end", "day", "offset", "weekday")
_PHONE_DIGITS = 9
_CLOCK_HOURS = 12
_DIGITS = re.compile(r"\d+(?:[ -]\d+)*")
_PINCODE = {5, 6}  # five digits: one was forgotten, and the wish is still clear


def understand(text: str, *, offered: Action | None = None) -> Understood:
    """`offered` is the offer that the customer is looking at, which a short answer refers to."""
    reading = read(text)
    if all(token.type == "sign" and token.word in ",.!?;:।…()" for token in reading.tokens):
        return Understood(empty=True)
    return _Message(normalize(text), reading, offered).facts()


@dataclass(slots=True)
class _Clause:
    marks: list[Mark]
    past: bool = False
    negated: set[int] = field(default_factory=set)  # positions of days, slots and yes words
    used: set[int] = field(default_factory=set)  # negations that belong to a day or slot
    asked: bool = False  # a question mark follows

    def has(self, *kinds: Kind) -> bool:
        return any(mark.kind in kinds for mark in self.marks)

    def kind_at(self, position: int) -> Kind | None:
        return self.marks[position].kind if 0 <= position < len(self.marks) else None

    def hints(self, *hints: Hint) -> bool:
        return any(mark.value in hints for mark in self.marks if isinstance(mark.value, Hint))

    @property
    def only_asks(self) -> bool:
        """ "Aaj aayega kya?" asks about the parcel and names no wish for today."""
        asks = self.asked or self.has(Kind.QUESTION)
        return asks and self.hints(Hint.ARRIVES) and not self.hints(Hint.SEND)


class _Message:
    def __init__(self, text: str, reading: Reading, offered: Action | None) -> None:
        self._text = text
        self._reading = reading
        self._offered = offered
        self._marks = _settle(reading)
        self._clauses = [_Clause(marks) for marks in _cut(reading, self._marks)]
        for clause in self._clauses:
            clause.past = (
                clause.has(Kind.PAST)
                and not _missed_a_day(clause)
                and not self._approves_a_time(clause)
            )
            clause.asked = self._word_at(clause.marks[-1].end) == "?"
            _negate(clause)
        self._has_if = any(mark.kind is Kind.IF for mark in self._marks)

    def facts(self) -> Understood:
        day, other_days, slot, unclear, day_unclear = self._time()
        note = self._note()
        odd_note = note is None and self._odd_note()
        want = self._want(timed=day is not None or slot is not None)
        yes = self._yes()
        named = day is not None or slot is not None
        stop, abuse = asks_to_stop(self._reading.tokens), self._has(Kind.ABUSE)
        maybe_stop = not (stop or abuse) and may_ask_to_stop(  # abuse: "stop calling me"
            self._reading.tokens, returns=want is Want.RETURN
        )
        no, thanks = self._no(named=named), self._has(Kind.THANKS)
        nothing_else = all(mark.kind in _SMALL_TALK | _PLAIN_NO for mark in self._marks)
        deliver = any(self._asks_for_parcel(clause) for clause in self._clauses)
        never_came = any(self._says_nobody_came(clause) for clause in self._clauses)
        settled = named or note is not None or odd_note or want is not None
        placed = _COURIER if odd_note or note == "LEAVE WITH SECURITY" else set()
        # "Yes, send it" while we offer to take it back: nobody can tell which one was meant.
        contradicts = self._offered is Action.RTO and yes and deliver
        return Understood(
            stop=stop,
            maybe_stop=maybe_stop,
            yes=yes,
            no=no,
            day=day,
            slot=slot,
            note=note,
            want=want,
            thanks=thanks,
            no_thanks=no and thanks and nothing_else,
            abuse=abuse,
            unknown=not (stop or maybe_stop)  # nothing else matters then
            and (
                unclear
                or contradicts
                or self._unplaced(settled=settled, placed=placed)
                or self._only_shops()
                or (yes and not named and "?" in self._text)
            ),
            language=_language(self._reading),
            deliver=deliver,
            off_topic=not (stop or settled or deliver or never_came)
            and (self._only_shops() or (self._has(Kind.TOPIC) and self._is_only_a_topic())),
            never_came=never_came,
            only_past=not settled
            and not deliver
            and all(clause.past or self._is_small_talk(clause) for clause in self._clauses)
            and any(clause.past for clause in self._clauses)
            and not (self._has(Kind.QUESTION) or "?" in self._text),
            day_unclear=day_unclear,
            time_left_out=any(
                clause.has(Kind.DAY, Kind.SLOT)
                and not (clause.past or clause.asked or _speaks_of_delivery(clause))
                and not clause.has(Kind.TOPIC, Kind.QUESTION, Kind.CALL, Kind.ABUSE)
                for clause in self._clauses
            ),
            odd_note=odd_note,
            other_days=other_days,
            condition=self._limits_time(slot) or (settled and note is None and self._calls()),
            reserved=yes and self._has(Kind.BUT),
            foreign=_is_foreign(self._text),
        )

    def _has(self, kind: Kind) -> bool:
        return any(mark.kind is kind for mark in self._marks)

    def _is_small_talk(self, clause: _Clause) -> bool:
        return all(mark.kind in _SMALL_TALK for mark in clause.marks)

    def _approves_a_time(self, clause: _Clause) -> bool:
        """ "Thursday was right" takes up an earlier wish again. It tells nothing about the past."""
        past = [i for i, mark in enumerate(clause.marks) if mark.kind is Kind.PAST]
        return not clause.has(*_NEGATIONS, Kind.QUESTION) and all(
            clause.kind_at(at - 1) in (Kind.DAY, Kind.SLOT)
            and at + 1 < len(clause.marks)
            and (
                clause.marks[at + 1].kind is Kind.YES
                or self._reading.words(clause.marks[at + 1]) in _GOOD
            )
            for at in past
        )

    def _word_at(self, token: int) -> str:
        tokens = self._reading.tokens
        return tokens[token].word if token < len(tokens) else ""

    def _words(self, clause: _Clause) -> set[str]:
        return {token for mark in clause.marks for token in self._reading.words(mark).split()}

    # Day and slot

    def _time(self) -> tuple[DayWords | None, tuple[DayWords, ...], Slot | None, bool, bool]:
        """The wish that is left after past days, negations and corrections.

        The second value holds the other names of that day, as in "Friday 22 Dec". The last two
        say that something about the time is not clear, and that it is the day.
        """
        days = _Choice()
        slots = _Choice()
        some_later_day = False
        for clause in self._clauses:
            counts, away = _speaks_of_delivery(clause), _is_away(clause)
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
                    days.add(mark.value, negated=away or position in clause.negated)
                elif mark.kind is Kind.SLOT:
                    slots.add(mark.value, negated=away or position in clause.negated)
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
            or any(clause.only_asks for clause in self._clauses)
        )
        return (
            day if isinstance(day, DayWords) else None,
            tuple(d for d in days.kept if isinstance(d, DayWords) and d != day) if day else (),
            slot if isinstance(slot, Slot) else None,
            unclear,
            some_later_day or (day is None and bool(days.kept)),
        )

    def _limits_time(self, slot: Slot | None) -> bool:
        """ "After 11 pm", "raat 10 baje ke baad": an evening delivery does not promise that."""
        if slot is None:
            return False
        for clause in self._clauses:
            for mark in () if clause.past else clause.marks:
                hours = mark.hours
                if mark.kind is Kind.NUMBER and self._is_hour(mark):
                    hours = (readings_of(int(self._reading.words(mark))),)
                elif mark.kind not in (Kind.SLOT, Kind.OCLOCK):
                    continue
                if not all(_is_within(slot, hour) for hour in hours):
                    return True
                if self._has_limit(mark, exact=len(hours) == 1):
                    return True
        return False

    def _has_limit(self, mark: Mark, *, exact: bool) -> bool:
        ahead = _HOUR_LIMITS_BEFORE if exact else _LIMITS_BEFORE
        behind = _HOUR_LIMITS_AFTER if exact else _LIMITS_AFTER
        after = mark.end
        while self._word_at(after) in _CASE_WORDS:
            after += 1
        inside = set(self._reading.words(mark).split())  # "7 baje ke baad" is one mark
        return (
            (mark.start > 0 and self._word_at(mark.start - 1) in ahead)
            or self._word_at(after) in behind
            or not inside.isdisjoint(behind)
        )

    def _calls(self) -> bool:
        """ "But call me": a wish that no offer shows, so a yes must not hide it."""
        return any(clause.has(Kind.CALL) and not clause.past for clause in self._clauses)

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

    def _no(self, *, named: bool) -> bool:
        if (
            not named
            and self._offered in (None, Action.REATTEMPT)
            and any(
                _is_away(clause) and clause.has(Kind.DAY, Kind.SLOT) for clause in self._clauses
            )
        ):
            return True  # "I am at the office on Monday", and no other day
        for clause in self._clauses:
            if clause.past:
                continue
            for position, mark in enumerate(clause.marks):
                if mark.kind is Kind.NO or (
                    mark.kind is Kind.WRONG and not clause.has(Kind.ADDRESS)
                ):
                    return True
                about_other = clause.kind_at(position - 1) in (Kind.CALL, Kind.WANT)
                if mark.kind in _NEGATIONS and not (
                    about_other and not self._refuses_return(clause)
                ):
                    return True
        return False

    def _refuses_return(self, clause: _Clause) -> bool:
        """ "Cancel mat karo" is a plain no when the return is what we offered."""
        return self._offered is Action.RTO and any(
            mark.value is Want.RETURN and _is_refused(clause, position)
            for position, mark in enumerate(clause.marks)
        )

    # Notes for the courier

    def _note(self) -> Note | None:
        usable = [
            clause
            for clause in self._clauses
            if self._instructs(clause) and not clause.has(Kind.NOT, Kind.NAHI)
        ]
        if self._has_if:
            return None
        if any(c.has(Kind.CALL) for c in usable) and any(c.has(Kind.BEFORE) for c in usable):
            return "CALL BEFORE ARRIVAL"
        if any(self._hands_to_family(clause) for clause in usable):
            return "HAND TO FAMILY AT HOME"
        if any(c.has(Kind.GUARD) and self._hands_over(c) for c in usable):
            return "LEAVE WITH SECURITY"
        return None

    def _odd_note(self) -> bool:
        """An instruction that no fixed note covers. "Not to the neighbour" is one as well."""
        return any(
            self._instructs(clause)
            and (
                clause.has(Kind.ODD)
                or (clause.has(Kind.GUARD, Kind.OTHER_PERSON) and self._hands_over(clause))
                or self._forbids_person(clause)
                or (self._names_spot(clause) and self._may_be(clause, Kind.LEAVE, Kind.GIVE))
            )
            for clause in self._clauses
        )

    def _forbids_person(self, clause: _Clause) -> bool:
        """ "Padosi ko mat dena". Only here is a bare "dena" clearly about the parcel."""
        return (
            clause.has(Kind.GUARD, Kind.OTHER_PERSON)
            and clause.has(Kind.TO)
            and clause.has(Kind.NAHI)
            and bool(self._words(clause) & _BARE_GIVE)
        )

    def _instructs(self, clause: _Clause) -> bool:
        polite = bool(self._words(clause) & _POLITE)
        return not clause.past and (polite or not clause.has(Kind.QUESTION))

    def _hands_over(self, clause: _Clause) -> bool:
        return self._may_be(clause, Kind.GIVE, Kind.LEAVE, Kind.TAKE)

    def _names_spot(self, clause: _Clause) -> bool:
        return self._may_be(clause, Kind.SPOT)

    def _may_be(self, clause: _Clause, *kinds: Kind) -> bool:
        return any(
            mark.kind is kind or self._reading.may_be(mark, kind)
            for mark in clause.marks
            for kind in kinds
        )

    def _hands_to_family(self, clause: _Clause) -> bool:
        takes = [mark for mark in clause.marks if mark.kind is Kind.TAKE]
        gives = clause.has(Kind.GIVE) or any(
            self._reading.may_be(mark, Kind.GIVE) for mark in clause.marks
        )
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

    def _asks_for_parcel(self, clause: _Clause) -> bool:
        """ "Bhej do" and "I still want it", but no question, refusal or story about the past."""
        polite = bool(self._words(clause) & _POLITE)
        if clause.has(Kind.IF, Kind.TOPIC) or (
            not polite and (clause.asked or clause.has(Kind.QUESTION))
        ):
            return False
        if clause.hints(Hint.THING) or _wants(clause) & {
            *_REFUSALS,
            Want.DISCOUNT,
            Want.HUMAN,
        }:
            return False  # "refund bhejo", "OTP bhejo"
        past = [i for i, mark in enumerate(clause.marks) if mark.kind is Kind.PAST]
        told = {clause.marks[i].value for i in past} <= {Hint.CAME, Hint.NOT_CAME}
        for position, mark in enumerate(clause.marks):
            if past and (not told or position < past[-1]):
                continue  # "nobody came, send it again" is a wish, "did you send it" is not
            if mark.value is Hint.SEND and not self._is_negated(clause, position):
                return True
            if mark.value is Hint.HAVE and not self._is_negated(clause, position):
                return all(other.kind in _WITH_HAVE for other in clause.marks)
        return False

    def _is_negated(self, clause: _Clause, position: int) -> bool:
        """Whether a "not" belongs to this verb, and not to a day or to "I am not at home"."""
        beside = {Kind.FILLER, Kind.TO, Kind.VOCATIVE, Kind.KIN, Kind.VAGUE, Kind.CALL, *_STRANGE}
        at = position - 1
        while clause.kind_at(at) in beside and self._reading.words(clause.marks[at]) not in _IS:
            at -= 1
        if clause.kind_at(at) in _NEGATIONS:
            return True
        at = position + 1
        while clause.kind_at(at) is Kind.FILLER:
            at += 1
        return clause.kind_at(at) is Kind.NAHI

    def _says_nobody_came(self, clause: _Clause) -> bool:
        """A claim about an attempt. "The message did not come" is none."""
        if clause.has(Kind.IF, Kind.WANT, Kind.PAY) or clause.hints(Hint.THING):
            return False
        words, about_call = self._words(clause), clause.has(Kind.CALL)
        asks = clause.asked or self._reading.words(clause.marks[-1]) in ("kya", "क्या")
        if asks and not words & _WHY:  # "nobody came?" asks us. "Why nobody came?" claims it
            return False
        for position, mark in enumerate(clause.marks):
            called = about_call and self._reading.words(mark) in _DID
            if mark.value is Hint.NOT_CAME:
                before = clause.marks[max(position - 1, 0) : position]
                if not any(self._reading.words(other) in _ME for other in before):
                    return True
            elif mark.value is Hint.CAME or called:
                denied = self._denial_beside(clause, position)
                if denied is None or (called and words & _ME):
                    continue
                before = clause.marks[max(denied - 1, 0) : denied]
                if not any(self._reading.words(other) in _ME for other in before):
                    return True
        return False

    def _denial_beside(self, clause: _Clause, position: int) -> int | None:
        """Where the "not" of "nobody came" or "aaya hi nahi" stands."""
        passed = {Kind.FILLER, Kind.TO, Kind.VOCATIVE, Kind.UNKNOWN, Kind.DAY, Kind.SLOT, Kind.CALL}
        at = position - 1
        while clause.kind_at(at) in passed and self._reading.words(clause.marks[at]) not in _IS:
            at -= 1
        if clause.kind_at(at) in _NEGATIONS:
            return at
        if clause.kind_at(at) is Kind.MOVE and clause.kind_at(at - 1) is Kind.NO:
            return at - 1  # "no courier came"
        at = position + 1
        while clause.kind_at(at) in (Kind.FILLER, Kind.PAST):
            at += 1
        return at if clause.kind_at(at) is Kind.NAHI else None

    def _is_only_a_topic(self) -> bool:
        """Clearly about something else. When in doubt this is False, and we ask again."""
        if self._marks[0].kind in (Kind.YES, Kind.AGREE) or any(
            mark.kind in _NOT_A_TOPIC for mark in self._marks
        ):
            return False
        for clause in self._clauses:
            if clause.hints(Hint.PARCEL, Hint.SEND):
                return False
            if not clause.has(Kind.TOPIC):
                if clause.has(Kind.YES, Kind.NO, Kind.NOT, Kind.NAHI, Kind.LATER, Kind.VAGUE):
                    return False  # "no, it is raining" answers our question
                continue
            days = [mark for mark in clause.marks if mark.kind is Kind.DAY]
            asks = clause.asked or clause.past or clause.has(Kind.QUESTION)
            # "Kal baarish hai to parso": the weather is only the reason for another day.
            if not asks and (len(days) > 1 or clause.has(Kind.SLOT, Kind.OCLOCK)):
                return False
        return True

    def _shops(self, clause: _Clause) -> bool:
        words = self._words(clause)
        if not words & _GOODS or words & _NOT_SHOPPING:
            return False
        if clause.hints(Hint.PARCEL, Hint.SEND, Hint.ARRIVES, Hint.CAME):
            return False  # "mera phone kab aayega" may be what we deliver
        good, which = words & _GOOD, words & _WHICH
        return bool(
            words & _ADVISE or (good and (which or words & _TELL)) or (which and words & _BUY)
        )

    def _only_shops(self) -> bool:
        """ "Best mobile batao". Any word about the delivery beside it wins."""
        others = [clause for clause in self._clauses if not self._shops(clause)]
        return len(others) < len(self._clauses) and not any(
            clause.has(*_NOT_A_TOPIC, *_NEGATIONS, Kind.YES, Kind.NO, Kind.AGREE, Kind.LATER)
            or clause.hints(Hint.PARCEL, Hint.SEND)
            for clause in others
        )

    def _want(self, *, timed: bool) -> Want | None:
        wants = {want for clause in self._clauses for want in _wants(clause, self._offered)}
        if self._names_pincode():
            wants.add(Want.ADDRESS)
        if timed and self._has_if:
            wants -= _REFUSALS  # "come tomorrow, otherwise cancel" is about tomorrow
        if not wants and self._only_wants_a_call():
            wants.add(Want.HUMAN)
        return next((want for want in _WANTS_BY_WEIGHT if want in wants), None)

    def _only_wants_a_call(self) -> bool:
        """ "Call me please", and nothing else. We cannot call, but a person can see it."""
        return self._has(Kind.CALL) and all(
            mark.kind in _SMALL_TALK or mark.kind is Kind.CALL for mark in self._marks
        )

    def _names_pincode(self) -> bool:
        if any(self._shops(clause) for clause in self._clauses):
            return False  # "best phone under 20000"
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

    def _unplaced(self, *, settled: bool, placed: set[Kind]) -> bool:
        """True when a word is left that could change the meaning."""
        has_slot = self._has(Kind.SLOT)
        subject = _SUBJECT.get(self._offered, set()) if self._offered else set()
        for clause in self._clauses:
            if clause.past and not settled:
                return True
            for position, mark in enumerate(clause.marks):
                if mark.kind in placed | subject or (
                    placed and self._reading.may_be(mark, Kind.SPOT)
                ):
                    continue
                if mark.value is Hint.WAITS and self._only_waits(clause):
                    continue
                if mark.kind in _ALWAYS_UNKNOWN or (mark.kind in _UNKNOWN_ALONE and not settled):
                    return True
                if not settled and self._is_a_person(clause, position):
                    return True  # "bhai ko" is a person and no longer a greeting
                if mark.kind is Kind.NUMBER and not (has_slot and self._is_hour(mark)):
                    after = clause.marks[position + 1 : position + 2]
                    if after and after[0].value is Want.DISCOUNT:
                        continue  # "10% off"
                    return True
                if mark.kind is Kind.WANT and _is_refused(clause, position):
                    if self._offered is Action.RTO and mark.value is Want.RETURN:
                        continue
                    return True
        return self._has(Kind.BUT) and not settled

    def _only_waits(self, clause: _Clause) -> bool:
        """ "Yes, waiting" is a yes. "Waiting since the morning" is a story of its own."""
        return self._has(Kind.YES) and all(
            mark.value is Hint.WAITS or mark.kind in _SMALL_TALK | {Kind.YES, Kind.AGREE}
            for mark in clause.marks
        )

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


def _is_within(slot: Slot, hour: Sequence[int]) -> bool:
    return any(_SLOT_STARTS[slot] <= reading <= SLOT_ENDS[slot].hour for reading in hour)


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
        elif reading.words(mark) == "since" and after in (Kind.DAY, Kind.SLOT):
            kind = Kind.PAST  # "waiting since morning", and not "since I am out"
        marks[position] = Mark(kind, value, mark.start, mark.end, mark.hours)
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


def _missed_a_day(clause: _Clause) -> bool:
    """ "Saturday chahiye tha" still wants Saturday. "Kal chahiye tha" means yesterday."""
    names_day = any(
        isinstance(mark.value, DayWords) and mark.value.offset is None for mark in clause.marks
    )
    return names_day and all(
        position > 0 and clause.marks[position - 1].value is Hint.HAVE
        for position, mark in enumerate(clause.marks)
        if mark.kind is Kind.PAST
    )


def _is_away(clause: _Clause) -> bool:
    """ "Kal bahar jana hai", "Monday ko office hai": a reason why that day does not suit."""
    return (
        clause.hints(Hint.AWAY)
        and not clause.past
        and not clause.hints(Hint.SEND, Hint.HAVE)
        and not clause.has(Kind.GIVE, Kind.LEAVE, Kind.TAKE, Kind.GUARD, Kind.ADDRESS)
        and not clause.has(Kind.QUESTION, *_NEGATIONS)
    )


def _speaks_of_delivery(clause: _Clause) -> bool:
    """Whether a day in this clause is a wish: not the past, and not today's cricket score."""
    if clause.past or clause.only_asks:
        return False
    if any(isinstance(mark.value, DayWords) and mark.value.month_end for mark in clause.marks):
        return True  # "salary comes at the month end, then bring it"
    if clause.has(Kind.TOPIC) and not clause.hints(Hint.PARCEL, Hint.SEND):
        return False  # "kal mausam kaisa rahega"
    if clause.hints(Hint.LET_BE) and not clause.has(Kind.MOVE):
        return False  # "don't disturb me in the afternoon"
    if clause.has(Kind.MOVE):
        return True
    if clause.has(Kind.CALL) and not clause.has(Kind.BEFORE):
        return False  # "call me tomorrow" is not a delivery day
    if clause.has(Kind.QUESTION):
        return False
    return not clause.has(*_STRANGE) or (clause.has(Kind.DAY) and clause.has(Kind.SLOT))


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


def _wants(clause: _Clause, offered: Action | None = None) -> set[Want]:
    wants: set[Want] = set()
    negated = clause.has(Kind.NOT, Kind.NAHI)
    for position, mark in enumerate(clause.marks):
        if mark.kind is not Kind.WANT or not isinstance(mark.value, Want):
            continue
        if _is_refused(clause, position):
            continue
        if mark.value is Want.NOT_ORDERED and clause.has(Kind.ADDRESS):
            wants.add(Want.ADDRESS)  # "this address is not mine"
            continue
        if mark.value in _REFUSALS:
            pair = clause.kind_at(position - 1) in _NEGATIONS and (
                clause.marks[position - 1].start == mark.start
            )
            if pair and (position - 1 in clause.used or _is_about_something_else(clause, position)):
                continue  # "kal nahi chahiye" refuses the day, not the parcel
            if clause.past and clause.has(Kind.QUESTION):
                continue  # "why was it cancelled" is a complaint
        wants.add(mark.value)
    pays = clause.has(Kind.PAY) or offered is Action.PAYMENT_MODE  # then "online" says it all
    if pays and clause.has(Kind.ONLINE) and not (negated or clause.past):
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
    "call panni book collect receive accept fellow night run pass"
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
    in_address = {
        at
        for mark in reading.marks
        if mark.kind is Kind.PLACE_PART or reading.is_place_number(mark)
        for at in range(mark.start, mark.end)
    }
    for at, token in enumerate(reading.tokens):
        if at in in_address:
            continue  # "3rd cross street, no 19" is written like that in every language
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


_READABLE = ("LATIN", "DEVANAGARI", "TAMIL")


def _is_foreign(text: str) -> bool:
    letters = [char for char in text if unicodedata.category(char)[0] in "LM"]
    strange = [c for c in letters if not unicodedata.name(c, "").startswith(_READABLE)]
    return len(strange) * 2 > len(letters)
