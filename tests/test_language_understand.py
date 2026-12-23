"""What the rules read out of one message, with the traps that a word match falls into."""

import time
from typing import Any

import pytest

from app.core.rules import Slot
from app.language.normalize import normalize
from app.language.types import DayWords, Language, Understood, Want
from app.language.understand import understand

MORNING, AFTERNOON, EVENING = Slot.MORNING, Slot.AFTERNOON, Slot.EVENING
TODAY, TOMORROW, AFTER = (DayWords(offset=n) for n in range(3))
BEYOND = DayWords(beyond=True)
CALL, FAMILY = "CALL BEFORE ARRIVAL", "HAND TO FAMILY AT HOME"


def weekday(number: int) -> DayWords:
    return DayWords(weekday=number)


def check(text: str, **expected: Any) -> Understood:
    """Compares the named fields only, so a failure shows exactly what was misread."""
    found = understand(text)
    assert {name: getattr(found, name) for name in expected} == expected, f"{text!r}: {found}"
    return found


@pytest.mark.parametrize(
    ("raw", "clean"),
    [
        ("  kal \n\t shaam ", "kal shaam"),
        ("ka\u200bl\ufeff \u202eshaam\u200d", "kal shaam"),
        ("२४ तारीख ௨௪", "24 तारीख 24"),
        ("a\x00b\x07c", "abc"),
        ("✔\ufe0f OK", "✔ OK"),
        ("cafe\u0301", "café"),
    ],
)
def test_normalize(raw: str, clean: str) -> None:
    assert normalize(raw) == clean


@pytest.mark.parametrize(
    "text",
    [
        *("yes", "Y", "yeah", "Yep", "correct", "right", "sure", "confirm", "confirmed", "YES!!"),
        *("haan", "ha", "haa", "han", "sahi hai", "theek hai", "thik hai", "ok", "okay", "okk"),
        *("ji", "done", "kar do", "kar dijiye", "हाँ", "हां", "जी", "सही है", "ठीक है", "yesss"),
        *("ஆம்", "ஆமா", "சரி", "seri", "aama", "👍", "👌", "✅", "👍🏽", "✔️"),
        *("yes please", "haan ji sahi hai", "ok done", "haan bhai theek hai", "yes correct"),
        *("ji haan", "हाँ जी सही है", "ஆம் சரி", "yes 👍", "haan sahi hai, kar do", "haaaan"),
        *("theek rahega", "haan 🙏", "ok thanks", "ha\u200ban"),
    ],
)
def test_plain_yes(text: str) -> None:
    assert understand(text).plain_yes, understand(text)


@pytest.mark.parametrize(
    "text",
    [
        *("not correct", "galat", "wrong", "sahi nahi hai", "theek nahi", "no", "nope", "nahi"),
        *("nahin", "nai", "mat", "नहीं", "இல்லை", "வேண்டாம்", "illa", "venda", "👎", "not ok"),
        *("सही नहीं है", "sahi nahi lag raha", "that is not right", "seri illa"),
    ],
)
def test_no_is_never_yes(text: str) -> None:
    check(text, no=True, yes=False, plain_yes=False)


@pytest.mark.parametrize(
    "text",
    [
        *("Yes but not tomorrow", "yes if my brother is home", "ok but what about the price"),
        *("yes?", "theek hai kya?", "haan agar bhai ghar pe hai", "yes but later", "yes no"),
        *("haan par", "yes unless it rains", "ok 5", "yes 🚚", "ஆம் ஆனால்", "हाँ लेकिन", "yes stop"),
        *(
            "yes call me",
            "haan unko de dena",
            "haan ek aur",
            "haan 5 baje",
            "haan bhai ke ghar bhej do",
            "yes send it to my office",
            "yes, who is this",
            "yes yes whatever",
            "sahi time batao",
            "सही समय बताओ",
            "haan batao",
        ),
    ],
)
def test_a_yes_with_anything_else_is_not_plain(text: str) -> None:
    assert not understand(text).plain_yes, understand(text)


@pytest.mark.parametrize(
    ("text", "day", "slot"),
    [
        ("today", TODAY, None),
        ("aaj shaam", TODAY, EVENING),
        ("आज", TODAY, None),
        ("இன்று மாலை", TODAY, EVENING),
        ("inniku", TODAY, None),
        ("tonight", TODAY, EVENING),
        ("tomorrow evening", TOMORROW, EVENING),
        ("kal", TOMORROW, None),
        ("कल सुबह", TOMORROW, MORNING),
        ("நாளை காலை", TOMORROW, MORNING),
        ("naalaiku kaalai", TOMORROW, MORNING),
        ("tmrw", TOMORROW, None),
        ("tmr eve", TOMORROW, EVENING),
        ("tom evening", TOMORROW, EVENING),
        ("Tom", None, None),
        ("day after tomorrow", AFTER, None),
        ("day-after-tomorrow morning", AFTER, MORNING),
        ("parso", AFTER, None),
        ("परसों दोपहर", AFTER, AFTERNOON),
        ("நாளை மறுநாள்", AFTER, None),
        ("naalai marunaal maalai", AFTER, EVENING),
        ("3 din baad", DayWords(offset=3), None),
        ("in three days", DayWords(offset=3), None),
        ("after 3 days", DayWords(offset=3), None),
        ("3 days later", DayWords(offset=3), None),
        ("तीन दिन बाद", DayWords(offset=3), None),
        ("3 दिन बाद", DayWords(offset=3), None),
        ("மூன்று நாள் கழித்து", DayWords(offset=3), None),
        ("10 din baad", DayWords(offset=10), None),
        ("30 days later", DayWords(offset=30), None),
        ("45 days later", BEYOND, None),
        ("monday", weekday(0), None),
        ("tue morning", weekday(1), MORNING),
        ("wed", weekday(2), None),
        ("budhwar", weekday(2), None),
        ("budh", weekday(2), None),
        ("somwar ko", weekday(0), None),
        ("mangal", weekday(1), None),
        ("guruvar", weekday(3), None),
        ("brihaspativar", weekday(3), None),
        ("shukra", weekday(4), None),
        ("sat", weekday(5), None),
        ("shanivar", weekday(5), None),
        ("itwar", weekday(6), None),
        ("ravivar", weekday(6), None),
        ("शुक्रवार शाम", weekday(4), EVENING),
        ("புதன்", weekday(2), None),
        ("வியாழன்", weekday(3), None),
        ("வெள்ளிக்கிழமை மாலை", weekday(4), EVENING),
        ("24 dec", DayWords(day=24, month=12), None),
        ("dec 24", DayWords(day=24, month=12), None),
        ("24th", DayWords(day=24), None),
        ("24th of december evening", DayWords(day=24, month=12), EVENING),
        ("24/12", DayWords(day=24, month=12), None),
        ("24-12-2026", DayWords(day=24, month=12), None),
        ("24 tarikh", DayWords(day=24), None),
        ("24 तारीख", DayWords(day=24), None),
        ("24 ko", DayWords(day=24), None),
        ("24 தேதி", DayWords(day=24), None),
        ("24 दिसंबर", DayWords(day=24, month=12), None),
        ("24", None, None),
        ("2nd floor", None, None),
        ("friday 25 dec", DayWords(day=25, month=12), None),
        ("next week", BEYOND, None),
        ("agle hafte", BEYOND, None),
        ("अगले हफ्ते", BEYOND, None),
        ("அடுத்த வாரம்", BEYOND, None),
        ("5 pm", None, EVENING),
        ("11am", None, MORNING),
        ("12 pm", None, AFTERNOON),
        ("3:30 p.m.", None, AFTERNOON),
        ("4 pm", None, EVENING),
        ("5-7 pm", None, EVENING),
        ("11 to 1 pm", None, MORNING),
        ("kal 18:30", TOMORROW, EVENING),
        ("kal shaam 5 baje", TOMORROW, EVENING),
        ("kal 10 baje", TOMORROW, MORNING),
        ("tomorrow 10 am", TOMORROW, MORNING),
        ("kal 8 baje", TOMORROW, MORNING),
        ("kal 11 baje", TOMORROW, MORNING),
        ("kal 12 baje", TOMORROW, AFTERNOON),
        ("kal 3 baje", TOMORROW, AFTERNOON),
        ("4 o'clock tomorrow", TOMORROW, EVENING),
        ("कल 7 बजे", TOMORROW, EVENING),
        ("நாளை 5 மணிக்கு", TOMORROW, EVENING),
        ("8 pm", None, EVENING),
        ("9 pm", None, EVENING),
        ("raat 9 baje", None, EVENING),
        ("subah 7 baje", None, MORNING),
        ("kal 10", TOMORROW, None),
        ("subah 10 se 12 baje", None, MORNING),
        ("raat", None, EVENING),
        ("இரவு", None, EVENING),
        ("noon", None, AFTERNOON),
        ("madhiyam", None, AFTERNOON),
        ("sayangalam", None, EVENING),
        ("morning nahi evening", None, EVENING),
        ("Ghar pe koi nahi hai, kal shaam ko aana", TOMORROW, EVENING),
        ("haan chahiye, kal shaam ko aa jao", TOMORROW, EVENING),
        ("aaj ghar par nahi hoon kal aana", TOMORROW, None),
    ],
)
def test_day_and_slot(text: str, day: DayWords | None, slot: Slot | None) -> None:
    check(text, day=day, slot=slot)


@pytest.mark.parametrize(
    ("text", "day", "slot"),
    [
        ("nahi, parso subah", AFTER, MORNING),
        ("nahi parso subah", AFTER, MORNING),
        ("kal nahi parso", AFTER, None),
        ("parso nahi, kal aao", TOMORROW, None),
        ("not tomorrow, friday", weekday(4), None),
        ("friday not tomorrow", weekday(4), None),
        ("kal shaam nahi, subah", TOMORROW, MORNING),
        ("kal mat aana, parso aana", AFTER, None),
        ("kal, nahi parso", AFTER, None),
        ("no, day after tomorrow", AFTER, None),
        ("tomorrow, actually friday", weekday(4), None),
        ("tomorrow instead of friday", TOMORROW, None),
        ("kal ki jagah parso", AFTER, None),
        ("कल नहीं परसों", AFTER, None),
        ("நாளை வேண்டாம், வெள்ளி வாங்க", weekday(4), None),
        ("kal nahi", None, None),
        ("kal shaam nahi", None, None),
        ("Yes but not tomorrow", None, None),
    ],
)
def test_corrections(text: str, day: DayWords | None, slot: Slot | None) -> None:
    check(text, day=day, slot=slot)


@pytest.mark.parametrize(
    "text",
    ["kal ya parso", "today or tomorrow", "aaj aur kal", "நாளை அல்லது வெள்ளி", "monday friday"],
)
def test_two_days_are_a_question_for_the_customer(text: str) -> None:
    check(text, day=None, unknown=True)


@pytest.mark.parametrize("text", ["aaj shaam", "today evening", "आज शाम", "இன்று மாலை"])
def test_today_is_a_day_although_its_offset_is_zero(text: str) -> None:
    check(text, day=TODAY, slot=EVENING, unknown=False)


@pytest.mark.parametrize("text", ["kal 10 baje", "tomorrow 10 am", "raat 9 baje", "aaj 5 baje"])
def test_an_hour_is_understood(text: str) -> None:
    check(text, unknown=False)


def test_a_bare_number_is_not_an_hour() -> None:
    check("kal 10", unknown=True)


@pytest.mark.parametrize(
    "text",
    [
        *("hi", "hello", "Hey!", "namaste", "namaskar", "good morning", "Good evening", "नमस्ते"),
        *("வணக்கம்", "vanakkam", "காலை வணக்கம்"),
    ],
)
def test_a_greeting_says_nothing(text: str) -> None:
    assert understand(text) == Understood(language=understand(text).language)


def test_a_greeting_before_a_wish_is_ignored() -> None:
    check("Good morning, kal shaam ko aana", day=TOMORROW, slot=EVENING, unknown=False)


def test_two_slots_are_a_question_for_the_customer() -> None:
    check("tomorrow morning or evening", day=TOMORROW, slot=None, unknown=True)


def test_yes_with_another_slot() -> None:
    check("yes, but evening", yes=True, slot=EVENING, plain_yes=False)


@pytest.mark.parametrize(
    "text",
    [
        *("Kal koi aaya hi nahi", "kal kyun nahi aaye", "kal call nahi kiya", "kal aaye the"),
        *("yesterday nobody came", "parso bhi koi nahi aaya tha", "कल कोई नहीं आया"),
        *("நேற்று யாரும் வரவில்லை", "kal, koi nahi aaya", "you did not deliver today"),
        *("Who won the cricket match today?", "aaj ka match kaun jeeta", "today is my wedding"),
        *("aaj shaam ka match kaun jeetega", "nobody came today", "இன்று யாரும் வரவில்லை"),
    ],
)
def test_a_day_that_is_not_a_wish(text: str) -> None:
    check(text, day=None, slot=None, unknown=True, plain_yes=False)


@pytest.mark.parametrize(
    ("text", "day", "slot"),
    [
        ("kal koi nahi aaya, aaj shaam bhej do", TODAY, EVENING),
        ("kal koi nahi aaya aaj shaam bhej do", TODAY, EVENING),
        ("nobody came today, please come tomorrow", TOMORROW, None),
        ("i was not home today come tomorrow", TOMORROW, None),
        ("कल कोई नहीं आया, आज शाम भेज दो", TODAY, EVENING),
        ("நேற்று வரவில்லை, இன்று மாலை வாங்க", TODAY, EVENING),
    ],
)
def test_a_complaint_and_a_wish(text: str, day: DayWords, slot: Slot | None) -> None:
    check(text, day=day, slot=slot)


@pytest.mark.parametrize(
    ("text", "note"),
    [
        ("call before coming", CALL),
        ("kal shaam ko aana, aane se pehle call karna", CALL),
        ("aane se pehle phone kar lena", CALL),
        ("आने से पहले कॉल करना", CALL),
        ("வருவதற்கு முன் கால் பண்ணுங்க", CALL),
        ("my brother will take it", FAMILY),
        ("my wife will take it tomorrow evening", FAMILY),
        ("ghar pe bhai le lega", FAMILY),
        ("give it to my family", FAMILY),
        ("मम्मी ले लेंगी", FAMILY),
        ("mummy ko de dena", FAMILY),
        ("அம்மாவிடம் கொடுங்க", FAMILY),
        *((f"haan {who} ko de dena", FAMILY) for who in ("bhai", "didi", "uncle", "bhaiya")),
        ("haan bhai ko", None),
        ("bhai ko de dena agar ghar pe ho", None),
        ("amma kitta kuduthudunga", FAMILY),
        ("yes if my brother is home", None),
        ("bhai de do kal", None),
        ("call mat karna", None),
        ("you did not call before coming", None),
        ("mera bhai nahi lega", None),
    ],
)
def test_notes(text: str, note: str | None) -> None:
    check(text, note=note, plain_yes=False)


@pytest.mark.parametrize(
    ("text", "want"),
    [
        ("agent", Want.HUMAN),
        ("I want to talk to a person", Want.HUMAN),
        ("customer care", Want.HUMAN),
        ("insaan se baat karni hai", Want.HUMAN),
        ("kisi se baat karao", Want.HUMAN),
        ("மனிதரிடம் பேச வேண்டும்", Want.HUMAN),
        ("560001", Want.ADDRESS),
        ("new pin 56000", Want.ADDRESS),
        ("560 001", Want.ADDRESS),
        ("9000000001", None),
        ("order id 123456", None),
        ("otp is 456123", None),
        ("+91 90000 00001", None),
        ("address change karna hai", Want.ADDRESS),
        ("address galat hai", Want.ADDRESS),
        ("wrong address", Want.ADDRESS),
        ("naya address", Want.ADDRESS),
        ("pata badal do", Want.ADDRESS),
        ("पता गलत है", Want.ADDRESS),
        ("முகவரி மாற்ற வேண்டும்", Want.ADDRESS),
        ("ghar ke address par kal shaam aana", None),
        ("address sahi hai", None),
        ("pata nahi", None),
        ("can I pay by upi", Want.PAY_ONLINE),
        ("gpay", Want.PAY_ONLINE),
        ("online payment karna hai", Want.PAY_ONLINE),
        ("online pay kar sakta hoon?", Want.PAY_ONLINE),
        ("payment online ho sakta hai", Want.PAY_ONLINE),
        ("send payment link", Want.PAY_ONLINE),
        ("cancel", Want.RETURN),
        ("cancel kar do", Want.RETURN),
        ("nahi chahiye", Want.RETURN),
        ("I don't want it", Want.RETURN),
        ("maine order nahi kiya", Want.RETURN),
        ("I never ordered this", Want.RETURN),
        ("wapas le jao", Want.RETURN),
        ("रद्द कर दो", Want.RETURN),
        ("नहीं चाहिए", Want.RETURN),
        ("ஆர்டர் வேண்டாம்", Want.RETURN),
        ("ரத்து செய்யுங்கள்", Want.RETURN),
        ("stop delivery", Want.RETURN),
        ("delivery band karo", Want.RETURN),
        ("don't stop the delivery", None),
        ("delivery band mat karo", None),
        ("delivery cancel mat karo", None),
        ("don't cancel my order", None),
        ("kal wapas aana", None),
        ("kal nahi chahiye", None),
        ("haan chahiye, kal shaam ko aa jao", None),
        ("kal aao warna cancel kar do", None),
        ("koi discount milega?", Want.DISCOUNT),
        ("refund", Want.DISCOUNT),
        ("free delivery do", Want.DISCOUNT),
        ("paise kam karo", Want.DISCOUNT),
        ("छूट दो", Want.DISCOUNT),
        ("தள்ளுபடி கிடைக்குமா", Want.DISCOUNT),
        ("cancel karo aur refund do", Want.RETURN),
        ("cancel, or let me talk to a human", Want.HUMAN),
    ],
)
def test_wants(text: str, want: Want | None) -> None:
    check(text, want=want, plain_yes=False)


def test_a_yes_can_come_with_a_wish() -> None:
    check("haan chahiye, kal shaam ko aa jao", yes=True, day=TOMORROW, slot=EVENING, want=None)


def test_a_request_about_calls_keeps_its_day() -> None:
    check("call mat karo kal shaam aana", day=TOMORROW, slot=EVENING, stop=False, no=False)


@pytest.mark.parametrize(
    "text", ["thanks", "Thank you!", "thx", "shukriya", "धन्यवाद", "நன்றி", "🙏"]
)
def test_thanks(text: str) -> None:
    check(text, thanks=True, yes=False, unknown=False)


@pytest.mark.parametrize(
    "text",
    [
        *("idiot", "you are useless", "bakwas", "Pagal ho kya tum log, kitne message", "shut up"),
        *(
            "stop calling me",
            "call karna band karo",
            "stop wasting my time",
            "मूर्ख",
            "முட்டாள்",
            "pathetic service",
            "बेवकूफ हो",
        ),
    ],
)
def test_abuse(text: str) -> None:
    check(text, abuse=True, stop=False, plain_yes=False)


def test_abuse_with_a_wish_keeps_the_wish() -> None:
    check("Idiots, come tomorrow evening", abuse=True, day=TOMORROW, slot=EVENING, unknown=False)


@pytest.mark.parametrize("text", ["", "   ", "...", "?", "\u200b", "!!"])
def test_empty(text: str) -> None:
    assert understand(text) == Understood(empty=True)


@pytest.mark.parametrize("text", ["🚚", "asdf", "9000000001", "https://example.com/yes", "a@b.co"])
def test_unknown(text: str) -> None:
    check(text, unknown=True, empty=False, yes=False)


@pytest.mark.parametrize(
    ("text", "language"),
    [
        *((short, None) for short in ("ok", "STOP", "👍", "5", "yes", "thanks", "evening", "🚚")),
        *((day, None) for day in ("25 dec", "friday", "24 december", "sunday", "24th", "24/12")),
        ("Friday morning please", Language.ENGLISH),
        ("come on friday", Language.ENGLISH),
        ("sunday ko", Language.HINGLISH),
        ("budhwar", Language.HINGLISH),
        *((bare, None) for bare in ("stop", "STOP!", "please stop", "Stop stop")),
        ("message mat karo", Language.HINGLISH),
        ("मैसेज मत करो", Language.HINDI),
        ("message anuppadhinga", Language.TAMIL),
        ("stop sending me messages", Language.ENGLISH),
        ("tomorrow evening", Language.ENGLISH),
        ("near the bus stop please", Language.ENGLISH),
        ("haan", Language.HINGLISH),
        ("kal evening delivery karo please", Language.HINGLISH),
        ("कल शाम", Language.HINDI),
        ("ok कल", Language.HINDI),
        ("நாளை", Language.TAMIL),
        ("naalaiku evening vaanga", Language.TAMIL),
        ("seri", Language.TAMIL),
    ],
)
def test_language(text: str, language: Language | None) -> None:
    check(text, language=language)


# Written before the rules had seen them: day, slot, and what else must be read.
@pytest.mark.parametrize(
    ("text", "expected"),
    [
        (
            "I'm at work, please deliver tomorrow after 7 pm",
            {"day": TOMORROW, "slot": EVENING},
        ),
        ("Can you deliver on Saturday morning?", {"day": weekday(5), "slot": MORNING}),
        ("Not available today. Friday afternoon works", {"day": weekday(4), "slot": AFTERNOON}),
        ("I was out yesterday, bring it today evening", {"day": TODAY, "slot": EVENING}),
        ("Will be out of town, come next week", {"day": BEYOND}),
        ("Leave it with my mother tomorrow", {"day": TOMORROW, "note": FAMILY}),
        ("Any time after 5pm tomorrow", {"day": TOMORROW, "slot": EVENING}),
        ("after friday", {"day": None, "unknown": True}),
        ("friday ke baad", {"day": None, "unknown": True}),
        ("I already received my parcel", {"day": None, "unknown": True}),
        ("You guys never came. Cancel it.", {"want": Want.RETURN}),
        ("No, make it Friday", {"day": weekday(4), "no": True}),
        ("sorry not tomorrow, the day after", {"day": AFTER}),
        ("how much do I have to pay?", {"want": None, "unknown": True}),
        ("bhaiya kal subah 10 baje tak bhej dena", {"day": TOMORROW, "slot": MORNING}),
        ("aaj nahi ho payega, kal dopahar me aa jao", {"day": TOMORROW, "slot": AFTERNOON}),
        ("main office me hu, shaam 7 ke baad aana", {"day": None, "slot": EVENING}),
        ("delivery wala aaya hi nahi tha", {"day": None, "unknown": True}),
        ("mujhe ye order nahi chahiye cancel karo", {"want": Want.RETURN}),
        ("nahi kal nahi, shukrawar ko", {"day": weekday(4)}),
        ("kal subah nahi shaam ko bhejna", {"day": TOMORROW, "slot": EVENING}),
        ("koi aaya nahi aaj, kal pakka bhejo", {"day": TOMORROW}),
        ("kal meri wife le legi", {"day": TOMORROW, "note": FAMILY}),
        ("2 din baad bhej dena ji", {"day": AFTER, "yes": False}),
        ("itne din se wait kar raha hu", {"day": None, "unknown": True}),
        ("आज शाम 6 बजे के बाद भेज दीजिए", {"day": TODAY, "slot": EVENING}),
        ("कल मैं घर पर नहीं हूँ, परसों आइए", {"day": AFTER}),
        ("मेरा पता बदल गया है", {"want": Want.ADDRESS}),
        ("कल सुबह या शाम कभी भी", {"day": TOMORROW, "slot": None, "unknown": True}),
        ("२६ तारीख को आइए", {"day": DayWords(day=26)}),
        ("बेवकूफ लोग, कल भेजो", {"day": TOMORROW, "abuse": True}),
        ("कैंसिल मत करना, कल आना", {"day": TOMORROW, "want": None}),
        ("मैंने कोई ऑर्डर नहीं किया", {"want": Want.RETURN}),
        ("இன்னைக்கு வீட்ல யாரும் இல்ல, நாளைக்கு வாங்க", {"day": TOMORROW}),
        ("நேத்து யாரும் வரலை, இன்னைக்கு சாயங்காலம் வாங்க", {"day": TODAY, "slot": EVENING}),
        ("என் முகவரி மாறிவிட்டது", {"want": Want.ADDRESS}),
        ("நாளை மாலை 5 மணிக்கு மேல் வரவும்", {"day": TOMORROW, "slot": EVENING}),
        ("காலை வேண்டாம் மாலை வாங்க", {"day": None, "slot": EVENING}),
        ("24ம் தேதி வாங்க", {"day": DayWords(day=24)}),
        ("nethu varave illa, inniku varuveengala", {"day": TODAY}),
        ("enakku indha order vendam", {"want": Want.RETURN}),
        ("naalaiku vendam, velli kizhamai vaanga", {"day": weekday(4)}),
        ("2 naal kazhichu vaanga", {"day": AFTER}),
        ("kaalai illa maalai", {"slot": EVENING}),
    ],
)
def test_realistic_messages(text: str, expected: dict[str, Any]) -> None:
    check(text, **expected)


@pytest.mark.parametrize("piece", ["1/", "a.b", "a@", "kal nahi ", "stop send me ", "560001 "])
def test_a_long_message_does_not_block(piece: str) -> None:
    started = time.perf_counter()
    understand(piece * (8000 // len(piece)))
    assert time.perf_counter() - started < 1.5  # about 0.3 here. A quadratic pattern took 2.4
