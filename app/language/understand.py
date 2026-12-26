"""Rules that turn one message into facts. Anything we cannot place is reported, not guessed."""

import re
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass, field
from itertools import pairwise

from app.core.rules import SLOT_ENDS, Slot
from app.language.lexicon import Hint, Kind
from app.language.normalize import normalize
from app.language.reader import (
    LANGUAGES_OF_WORD,
    Mark,
    Reading,
    fold,
    read,
    readings_of,
    reply_spelling,
)
from app.language.stop import TAMIL_DO_NOT, asks_to_stop, may_ask_to_stop
from app.language.types import DayWords, Language, Note, Understood, Want
from app.tms.types import Action


def _word_set(text: str) -> frozenset[str]:
    return frozenset(fold(word) for word in text.split())


_ENDS_CLAUSE = {Kind.BREAK, Kind.AND, Kind.BUT}
_SMALL_TALK = {Kind.FILLER, Kind.VOCATIVE, Kind.TO, Kind.EMOJI, Kind.THANKS, Kind.BREAK}


_BESIDE_MAIN = {Kind.NUMBER, Kind.ORDINAL, Kind.PLACE_PART, Kind.SPOT, Kind.NEAR, Kind.UNKNOWN}
_COURIER = {Kind.GUARD, Kind.OTHER_PERSON, Kind.SPOT, Kind.LEAVE, Kind.NEAR}
_STRANGE = {*_COURIER, Kind.UNKNOWN, Kind.TOPIC}  # known, but not what our question was about
_PASSED_OVER = {  # may stand between a negation and the day that it negates
    *(Kind.FILLER, Kind.TO, Kind.VOCATIVE, Kind.MOVE, Kind.VAGUE, Kind.KIN, Kind.OCLOCK),
    *(Kind.BEFORE, Kind.ADDRESS),
    *_STRANGE,
}
_NEGATIONS = {Kind.NOT, Kind.NAHI}
_PLAIN_NO = {Kind.NO, Kind.NAHI}
_TIMES = {Kind.DAY, Kind.SLOT}
_CLOSES = {Kind.FILLER, Kind.PAST, Kind.THE, Kind.VOCATIVE, Kind.TO}  # "busy hoon", "office tha"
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
# "Kal shaam ghar pe hoon", "I am free then": whoever says so is not away.
_HOME = _word_set(
    "home house ghar gharpe free available milunga milungi milenge घर फ्री मिलूंगा मिलूंगी मिलेंगे "
    "veetla veettula veetula veetuku வீட்டில் வீட்ல வீட்டுல ஃப்ரீ"
)
# "Office ke baad", "back from office by 6": the time after that is meant.
_AFTERWARDS = _word_set(
    "after back baad bad mudinju mudinja mudinjadhum mudinjathum mudichitu mudichittu mudichutu "
    "piragu apram aprom बाद लौटकर முடிஞ்சு முடிஞ்ச முடிஞ்சதும் முடிச்சிட்டு முடித்து பிறகு அப்புறம்"
)
_OUT_OF = _word_set("from of se से")  # "ghar se bahar", "away from home"
# "Today not possible tomorrow evening": the day before the "not" is the refused one.
_SUITS = _word_set("possible available free good ok okay fine convenient suitable working")
_IS = _word_set("hai h hain hoon hun hu ho है हैं हूं हो")  # ends "ghar pe nahi hoon"
# "Busy hoon", "I am at the office", "velila iruken": somebody is somewhere, or has to go there.
_BEING = _IS | _word_set(
    "am im have got must jana jaana jaa ja raha rahi rahe जाना जा रहा रही रहे iruku irukku iruken "
    "irukken irukom irukkom irupen iruppen irupom poren porom இருக்கு இருக்கேன் இருக்கிறேன் இருக்கோம் "
    "இருப்பேன் இருப்போம் போறேன் போகணும் போகிறேன்"
)
_PLACES = _word_set("office daftar gaon ऑफिस आफिस दफ्तर गांव ஆபீஸ் ஆஃபீஸ்")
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
# A return, a payment and an address need a bare yes, or one that names exactly this offer. "Ok, I
# am at home" is none, because it speaks of a delivery. Only these small words may stand beside the
# yes. With any other word we ask again.
_NEEDS_A_BARE_YES = {Action.RTO, Action.PAYMENT_MODE, Action.ADDRESS}
_ADDS_NOTHING = _word_set(
    "करके செய்து பண்ணி please pls plz plss sir madam maam hi hello hey dear kindly you your "
    "it its is are be will would can could shall should the a an to this that thats do does "
    "just also so well team hai h hain he ho ka ki ke ko mein aap ap aapka ye yeh yah wo woh "
    "toh bhi kar karo karna kr kro krna karein kare karen kariye kijiye kijiyega hoga hogi "
    "yaar yar saab sahab sahib namaste namaskar pranam accha acha achha achcha kripya krupya "
    "yahi wahi bas है हैं हो का की के को में आप आपका यह ये वह वो तो ही भी कर करो करना करें "
    "कीजिए होगा होगी यार साहब नमस्ते नमस्कार अच्छा कृपया प्लीज सर मैडम यही वही बस indha intha "
    "idhu ithu adhu athu dhan than thaan daan um nga da pa ya mattum vanakkam vanakam dhayavu "
    "thayavu seidhu seithu anna akka இந்த இது அது தான் மட்டும் வணக்கம் தயவு ப்ளீஸ் பிளீஸ் "
    "சார் மேடம் sure then mam by with se से karke chalo चलो thambi அண்ணா அக்கா 😊 🙂 yehi"
)
# "Haan, mera hai" and "yes, I am" say too little. "Yes, I will return my order" is clear.
_WHEN_NAMED = _word_set(
    "le lo lijiye jao jaiye ले लो लीजिए जाओ जाइए my mine our mera meri mere hum hamara hamari "
    "मेरा मेरी मेरे हम हमारा हमारी en ennoda என் என்னோட என்னுடைய i im ill am we main mai मैं "
    "naan nan நான் hoon hun hu हूं dein दें dijiye dijiyega दीजिए want need to karunga "
    "karungi karenge dunga dungi denge करूंगा करूंगी करेंगे ku கு"
)
# "Haan, mujhe wapas bhej do" can mean "send it to me again". "Mujhe return karna hai" cannot.
_TO_ME = _word_set("me mujhe hame enakku enaku मुझे हमें எனக்கு mujhko मुझको")
_TO_DO = _word_set("karna करना krna want")
_ASKS_FIRST = _word_set("can could would will shall should")  # "yes, can I return it"
_ASKS_ABOUT = _word_set("i we you it that this the")
_CANCELS = _word_set("cancel cancelled canceled cancellation रद्द कैंसिल कैंसल ரத்து கேன்சல்")
_JOINS = _word_set("karke kar ke krke करके செய்து பண்ணி pannitu pannittu")
_CHANGES = _word_set(  # "yes, change it" to online payment
    "change it update switch badal badlo do kar dein बदल बदलो दो दें maathunga mathunga maathalam "
    "மாத்துங்க மாற்றுங்கள் மாத்தலாம் மாற்றலாம்"
)
_KEEPS = _word_set("rakh रख")  # "haan rakh lo" may mean that they keep it
_AT_THE_DOOR = _word_set("delivery deliver courier boy डिलीवरी डिलिवरी कूरियर டெலிவரி கூரியர்")
_EXACTNESS = ("beyond", "month_end", "day", "offset", "weekday")
_PHONE_DIGITS = 9
_CLOCK_HOURS = 12
_DIGITS = re.compile(r"\d+(?:[ -]\d+)*")
_PINCODE = {5, 6}  # five digits: one was forgotten, and the wish is still clear


def understand(text: str, *, offered: Action | None = None) -> Understood:
    """`offered` is the offer that the customer is looking at, which a short answer refers to."""
    if offered is not None:
        text = reply_spelling(text)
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
    approves: bool = False  # "Thursday was right": a wish, but no yes to anything
    away: bool = False  # "kal bahar jana hai": its day or slot does not suit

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
        return asks and self.hints(Hint.ARRIVES, Hint.STATUS) and not self.hints(Hint.SEND)


@dataclass(frozen=True, slots=True)
class _Time:
    day: DayWords | None
    other_days: tuple[DayWords, ...]  # other names of that day, as in "Friday 22 Dec"
    refused_days: tuple[DayWords, ...]
    slot: Slot | None
    unclear: bool  # something about the time
    day_unclear: bool
    slot_unclear: bool


class _Message:
    def __init__(self, text: str, reading: Reading, offered: Action | None) -> None:
        self._text = text
        self._reading = reading
        self._offered = offered
        self._marks = _settle(reading)
        self._clauses = [_Clause(marks) for marks in _cut(reading, self._marks)]
        for clause in self._clauses:
            told = clause.has(Kind.PAST) and not _missed_a_day(clause)
            clause.approves = told and self._approves_a_time(clause)
            clause.past = told and not clause.approves
            clause.asked = self._word_at(clause.marks[-1].end) == "?"
            _negate(reading, clause)
        times = sum(clause.has(*_TIMES) and not clause.past for clause in self._clauses)
        at_home = any(
            self._is_home(clause) and not clause.has(Kind.DAY, Kind.SLOT)
            for clause in self._clauses
        )
        for clause in self._clauses:
            clause.away = (
                _may_be_away(clause)
                and not at_home
                and (times > 1 or not self._only_names_a_place(clause))
                and not self._is_free(clause)
            )
        self._has_if = any(mark.kind is Kind.IF for mark in self._marks)

    def facts(self) -> Understood:
        time = self._time()
        day, slot, day_unclear = time.day, time.slot, time.day_unclear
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
        # "Yes, send it" or "yes, no" while we offer to take it back: which one was meant?
        yes_and_no = self._offered is Action.RTO and want is None and self._says_yes_then_no()
        contradicts = (self._offered is Action.RTO and yes and deliver) or yes_and_no
        return Understood(
            stop=stop,
            maybe_stop=maybe_stop,
            yes=yes or yes_and_no,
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
                time.unclear
                or contradicts
                or (yes and (self._adds_something() or self._is_no_bare_yes()))
                or self._unplaced(settled=settled, placed=placed)
                or self._only_shops()
                or (yes and "?" in self._text)  # "Thursday ok?" asks us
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
            refused_days=time.refused_days,
            time_left_out=time.slot_unclear
            or any(
                clause.has(Kind.DAY, Kind.SLOT)
                and not (clause.past or clause.asked or _speaks_of_delivery(clause))
                and not clause.hints(Hint.GREETS)
                and not clause.has(Kind.TOPIC, Kind.QUESTION, Kind.CALL, Kind.ABUSE)
                for clause in self._clauses
            ),
            odd_note=odd_note,
            other_days=time.other_days,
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

    def _only_names_a_place(self, clause: _Clause) -> bool:
        """ "Tomorrow at my office" may be where they want it. "I am at the office" is a reason."""
        words = self._words(clause)
        absent = [mark for mark in clause.marks if mark.value is Hint.AWAY]
        return all(self._reading.words(mark) in _PLACES for mark in absent) and not words & _BEING

    def _says(self, clause: _Clause, words: frozenset[str]) -> bool:
        """One of these words, and neither "not at home" nor "call me back"."""
        return not clause.has(*_NEGATIONS, Kind.NO, Kind.CALL, Kind.WANT) and bool(
            self._words(clause) & words
        )

    def _is_home(self, clause: _Clause) -> bool:
        """ "I am at home", but not "ghar se bahar"."""
        if not self._says(clause, _HOME):
            return False
        for position, mark in enumerate(clause.marks):
            if set(self._reading.words(mark).split()) & _HOME:
                beside = [
                    clause.marks[i] for i in (position - 1, position + 1) if clause.kind_at(i)
                ]
                if not any(self._reading.words(other) in _OUT_OF for other in beside):
                    return True
        return False

    def _is_free(self, clause: _Clause) -> bool:
        """At home, or back by then. "After office I am travelling" names a second absence."""
        away = [i for i, mark in enumerate(clause.marks) if mark.value is Hint.AWAY]
        apart = sum(i - 1 not in away for i in away)
        return self._is_home(clause) or (apart <= 1 and self._says(clause, _AFTERWARDS))

    def _word_at(self, token: int) -> str:
        tokens = self._reading.tokens
        return tokens[token].word if token < len(tokens) else ""

    def _words(self, clause: _Clause) -> set[str]:
        return {token for mark in clause.marks for token in self._reading.words(mark).split()}

    # Day and slot

    def _time(self) -> _Time:
        """The wish that is left after past days, negations and corrections."""
        days = _Choice()
        slots = _Choice()
        some_later_day = absent = False
        for clause in self._clauses:
            away = clause.away
            counts = away or _speaks_of_delivery(clause)  # "stuck at the office tomorrow", too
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
                    absent = absent or away
                elif mark.kind is Kind.SLOT:
                    slots.add(mark.value, negated=away or position in clause.negated)
            days.interrupt()
        # "Kal shaam nahi, subah": only the slot was refused, so the day still stands. "Kal office
        # hai, shaam ko aana" means the evening of that day, too.
        if slots.kept and (slots.refused or absent) and not days.kept and days.refused:
            days.kept = days.refused[-1:]
        day = _merge_days(days.kept) if days.mergeable else _only(days.kept)
        slot = _only(slots.kept)
        kept = [d for d in days.kept if isinstance(d, DayWords)]
        refused = [d for d in days.refused if isinstance(d, DayWords) and d not in kept]
        day_unclear = some_later_day or (day is None and bool(days.kept))
        slot_unclear = slot is None and bool(slots.kept)
        return _Time(
            day=day if isinstance(day, DayWords) else None,
            other_days=tuple(d for d in kept if d != day) if day else (),
            refused_days=tuple(refused),
            slot=slot if isinstance(slot, Slot) else None,
            unclear=day_unclear or slot_unclear or any(c.only_asks for c in self._clauses),
            day_unclear=day_unclear,
            slot_unclear=slot_unclear,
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

    def _adds_something(self) -> bool:
        """ "Ok ek kaam karo", "ok is it out for delivery": more than a yes, so we ask again."""
        beside_a_yes = (Hint.ASIDE, Hint.STATUS, Hint.GREETS)
        return any(
            clause.hints(*beside_a_yes) or (clause.hints(Hint.AWAY) and not self._is_free(clause))
            for clause in self._clauses
        )

    def _says_yes_then_no(self) -> bool:
        """ "Aama venda" agrees and refuses at once. "Not ok" is only a no."""
        kinds = [mark.kind for mark in self._marks]
        return Kind.YES in kinds and any(
            kind in (Kind.NO, *_NEGATIONS) for kind in kinds[kinds.index(Kind.YES) :]
        )

    def _is_no_bare_yes(self) -> bool:
        """ "Ok, I am at home" when we offer a return, a payment or an address: we ask again."""
        if self._offered not in _NEEDS_A_BARE_YES:
            return False
        named = any(self._names_offer(mark) for mark in self._marks)
        said = [word for mark in self._marks for word in self._reading.words(mark).split()]
        pairs = list(pairwise(said))
        asks = any(one in _ASKS_FIRST and other in _ASKS_ABOUT for one, other in pairs)
        if self._offered is Action.RTO and ("mere", "ko") in pairs:
            return True  # "haan wapas mere ko": back to me
        return (
            asks
            or self._cancels_the_return()
            or not all(
                self._names_offer(mark) or self._fits_a_yes(mark, named=named)
                for mark in self._marks
            )
        )

    def _names_offer(self, mark: Mark) -> bool:
        if self._offered is Action.RTO:
            return mark.value in _REFUSALS or self._refuses_parcel(mark)
        if self._offered is Action.PAYMENT_MODE:
            return mark.kind in (Kind.PAY, Kind.ONLINE) or mark.value is Want.PAY_ONLINE
        return mark.kind is Kind.ADDRESS

    def _refuses_parcel(self, negation: Mark) -> bool:
        """The "nahi" of "nahi chahiye", which is one phrase and asks for the return."""
        return negation.kind in _NEGATIONS and any(
            mark.start == negation.start and mark.value in _REFUSALS for mark in self._marks
        )

    def _fits_a_yes(self, mark: Mark, *, named: bool) -> bool:
        words = set(self._reading.words(mark).split())
        returns = self._offered is Action.RTO
        if mark.kind is Kind.AGREE:
            return not (returns and words & _KEEPS)
        if mark.kind in (Kind.FILLER, Kind.TO):
            fits = _ADDS_NOTHING
            if named or sum(other.kind is Kind.YES for other in self._marks) > 1:
                fits = fits | _WHEN_NAMED  # "yes, I am sure"
            clear = any(self._words(clause) & _TO_DO for clause in self._clauses) or any(
                self._refuses_parcel(other) for other in self._marks
            )
            if named and (clear or not returns):
                fits = fits | _TO_ME
            return words <= fits
        if mark.kind in (Kind.CHANGE, Kind.VAGUE):
            # We ask "shall we switch to online payment?", but "is this address correct?"
            return self._offered is Action.PAYMENT_MODE and words <= _CHANGES | _ADDS_NOTHING
        if mark.value is Hint.PARCEL:  # "yes, cancel my order", but not "GPay to the delivery boy"
            return named and (returns or not words & _AT_THE_DOOR)
        return mark.kind in (Kind.YES, Kind.AND) or mark.kind in _SMALL_TALK

    def _cancels_the_return(self) -> bool:
        """ "Cancel the return" and "return nahi chahiye", but not "cancel karke return karo"."""
        wishes = [i for i, mark in enumerate(self._marks) if mark.value is Want.RETURN]
        if self._offered is not Action.RTO or len(wishes) < 2:
            return False
        between = self._marks[wishes[0] : wishes[-1] + 1]
        said = [set(self._reading.words(mark).split()) for mark in between]
        joined = any(mark.kind in (Kind.AND, Kind.BREAK) for mark in between)
        joined = joined or any(words & _JOINS for words in said)
        opposite = any(words & _CANCELS for words in said) or any(
            map(self._refuses_parcel, between)
        )
        return opposite and not joined

    def _yes(self) -> bool:
        for clause in self._clauses:
            if clause.approves:
                continue
            for position, mark in enumerate(clause.marks):
                if mark.kind is not Kind.YES:
                    continue
                following = clause.marks[position + 1 :]
                agrees = self._offered is Action.RTO and any(map(self._refuses_parcel, following))
                if agrees or position not in clause.negated:
                    return True  # "haan, nahi chahiye" is a yes to the return
        return self._has(Kind.AGREE) and all(
            mark.kind in _SMALL_TALK | {Kind.AGREE} for mark in self._marks
        )

    def _no(self, *, named: bool) -> bool:
        if (
            not named
            and self._offered in (None, Action.REATTEMPT)
            and any(clause.away and clause.has(Kind.DAY, Kind.SLOT) for clause in self._clauses)
        ):
            return True  # "I am at the office on Monday", and no other day
        for clause in self._clauses:
            if clause.past:
                continue
            for position, mark in enumerate(clause.marks):
                if self._offered is Action.RTO and self._refuses_parcel(mark):
                    continue  # "haan, nahi chahiye" is no no to the return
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
                if mark.kind in (Kind.CHANGE, Kind.VAGUE) and self._fits_a_yes(mark, named=True):
                    continue  # "yes, change it" is what we offer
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
        """ "Yes, waiting" is a yes. "Waiting since the morning" is a story of its own.

        Nobody waits for a return, so there it is a contradiction.
        """
        return (
            self._offered is not Action.RTO
            and self._has(Kind.YES)
            and all(
                mark.value is Hint.WAITS or mark.kind in _SMALL_TALK | {Kind.YES, Kind.AGREE}
                for mark in clause.marks
            )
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
        elif kind is Kind.PLACE_PART and reading.words(mark) == "main":
            # "Kal main nahi hoon" is Hindi for "I". "12th main" and "main gate" are places.
            kind = kind if {before, after} & _BESIDE_MAIN else Kind.FILLER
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
        for part in _cut_after_past([*carried, *piece]):
            clauses.extend(_cut_after_away(reading, part))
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


def _cut_after_away(reading: Reading, marks: list[Mark]) -> list[list[Mark]]:
    """ "Aaj busy hoon | kal bhej do", "busy today | tomorrow evening": one absence, one time.

    The time before the word belongs to it, otherwise the one after it.
    """
    away = next((i for i, mark in enumerate(marks) if mark.value is Hint.AWAY), None)
    if away is None or any(mark.kind in (Kind.MOVE, Kind.GIVE) for mark in marks[:away]):
        return [marks]  # "deliver to my office tomorrow, not today"
    end = away + 1
    if not any(mark.kind in _TIMES for mark in marks[:away]):
        end = _end_of_time(marks, end)
    words: set[str] = set()
    while end < len(marks) and (
        marks[end].kind in _CLOSES or reading.words(marks[end]) in _BEING - _IS
    ):
        words.add(reading.words(marks[end]))
        end += 1
    if end < len(marks) and reading.words(marks[end]) in _AFTERWARDS:
        return [marks]  # "naalaiku office mudichitu evening"
    rest = marks[end:]
    if not any(mark.kind in _TIMES for mark in rest):
        return [marks]
    place = reading.words(marks[away]) in _PLACES
    if place and rest[0].kind in (Kind.MOVE, Kind.GIVE) and end - away <= 2 and not words & _BEING:
        return [marks]  # "aaj office bhej dena, kal nahi"
    return [marks[:end], rest]


def _end_of_time(marks: Sequence[Mark], at: int) -> int:
    """After the first day with its slot: "busy today | tomorrow evening"."""
    found: set[Kind] = set()
    end = at
    for position in range(at, len(marks)):
        kind = marks[position].kind
        if kind in found:
            break
        if kind in _TIMES:
            found.add(kind)
            end = position + 1
        elif found and kind not in _CLOSES:
            break
    return end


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


def _may_be_away(clause: _Clause) -> bool:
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
    if clause.past or clause.only_asks or (clause.hints(Hint.GREETS) and not clause.has(Kind.MOVE)):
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


def _denies_absence(reading: Reading, clause: _Clause, position: int) -> bool:
    """ "Not busy tomorrow", "kal bahar nahi hoon": that day suits them.

    "Not at the office tomorrow" stays a refusal, because the parcel may go to the office.
    """
    step = 1 if clause.marks[position].kind is Kind.NOT else -1
    at = position + step
    while clause.kind_at(at) is Kind.FILLER:
        at += step
    if clause.kind_at(at) is None or clause.marks[at].value is not Hint.AWAY:
        return False
    return reading.words(clause.marks[at]) not in _PLACES


def _negate(reading: Reading, clause: _Clause) -> None:
    for position, mark in enumerate(clause.marks):
        if mark.kind in _NEGATIONS and _denies_absence(reading, clause, position):
            continue
        if mark.kind in (Kind.NOT, Kind.SWAP_AFTER):
            ahead, passed_verb = _reach(clause, position, 1)
            behind, _ = _reach(clause, position, -1)
            times_behind = [i for i in behind if clause.marks[i].kind is not Kind.YES]
            following = clause.marks[position + 1 : position + 2]
            suits = any(reading.words(other) in _SUITS for other in following)
            # "tomorrow I am not at home, Friday": the day before it is the refused one.
            hit = behind if times_behind and (passed_verb or suits or not ahead) else ahead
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


# Other word lists hold these too, but they say nothing about the language.
_ENGLISH_TOO = (
    "use bus bar log shift den price rate problem time pin week waste band extra kind man "
    "call panni book collect receive accept fellow night run pass hmm ah"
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
