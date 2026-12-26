"""What the rules read out of one message, with the traps that a word match falls into."""

import time
from typing import Any

import pytest

from app.core.rules import Slot
from app.language.normalize import normalize
from app.language.types import DayWords, Language, Understood, Want
from app.language.understand import understand
from app.tms.types import Action

MORNING, AFTERNOON, EVENING = Slot.MORNING, Slot.AFTERNOON, Slot.EVENING
TODAY, TOMORROW, AFTER = (DayWords(offset=n) for n in range(3))
BEYOND = DayWords(beyond=True)
MONTH_END = DayWords(month_end=True)
CALL, FAMILY = "CALL BEFORE ARRIVAL", "HAND TO FAMILY AT HOME"
SECURITY = "LEAVE WITH SECURITY"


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
        ("24-12-2026", DayWords(day=24, month=12, year=2026), None),
        ("24/12/27", DayWords(day=24, month=12, year=2027), None),
        ("24 Dec 2027", DayWords(day=24, month=12, year=2027), None),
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
        ("maine order nahi kiya", Want.NOT_ORDERED),
        ("I never ordered this", Want.NOT_ORDERED),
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


@pytest.mark.parametrize(
    ("text", "want"),
    [
        *(
            (text, Want.NOT_ORDERED)
            for text in (
                *("I never ordered this", "I didn't order anything", "i have not ordered it"),
                *("this is not my order", "Not mine", "I did not place any order", "never bought"),
                *("maine kuch order nahi kiya", "ye order maine kiya hi nahi", "nahi mangwaya"),
                *("maine ye mangaya hi nahi", "order nhi kiya bhai", "mera order nahi hai"),
                *("maine koi order nahi diya", "ye parcel kisi aur ka hai", "book nahi kiya"),
                *("मैंने ऑर्डर नहीं किया", "यह मेरा ऑर्डर नहीं है", "मैंने नहीं मंगाया", "मंगवाया ही नहीं"),
                *("நான் ஆர்டர் செய்யவில்லை", "ஆர்டர் பண்ணல", "இது என்னுடைய ஆர்டர் இல்லை"),
                *("naan order pannala", "order pannave illa", "idhu ennoda order illa"),
                *("cancel it, I never ordered this", "maine order nahi kiya, wapas le jao"),
            )
        ),
        ("why was it not ordered on time, did it", None),
        ("order nahi aaya", None),
        ("mera order nahi aaya abhi tak", None),
        ("delivery boy ne order nahi diya", None),
        ("ye mera address nahi hai", Want.ADDRESS),
        ("ye address mera nahi hai", Want.ADDRESS),
        ("mujhe ye order nahi chahiye", Want.RETURN),
        ("order nahi chahiye", Want.RETURN),
        ("kal aao warna maine order nahi kiya", None),
        *(
            (text, Want.PAY_ONLINE)
            for text in (
                *("UPI se de dunga", "online kar do", "link bhejo", "can I pay by card", "card se"),
                *("send me the link", "gpay kar dunga", "payment link bhej do", "make it prepaid"),
                *("ऑनलाइन कर दो", "लिंक भेज दीजिए", "यूपीआई से दे दूंगा", "कार्ड से पेमेंट"),
                *("ஆன்லைனில் கட்டுகிறேன்", "ஆன்லைனில் கட்டலாமா", "லிங்க் அனுப்புங்க", "ஜிபே பண்றேன்"),
                *("online la katren", "upi la pannaren", "link anuppunga"),
            )
        ),
        *((text, None) for text in ("online nahi karna", "upi nahi hai", "tracking link bhejo")),
        *((text, None) for text in ("cash dunga", "cash on delivery hi rakho")),
    ],
)
def test_never_ordered_and_paying_online(text: str, want: Want | None) -> None:
    check(text, want=want, plain_yes=False, deliver=False, off_topic=False)


@pytest.mark.parametrize(
    "text",
    [
        *("deliver it again", "please deliver", "send it", "I still want it", "I need it", "come"),
        *("yes I want my parcel", "Can you deliver again?", "please resend", "try again please"),
        *("reschedule", "nobody came, send it again", "nobody came send it again", "bring it pls"),
        *("don't cancel, send it", "I am at home, please come", "No, I still want the parcel"),
        *("haan mujhe chahiye", "bhej do", "parcel bhej do", "chahiye", "dobara bhejo", "aa jao"),
        *("koi nahi aaya dobara bhej do", "deliver kar do", "kya dobara bhej sakte ho?"),
        *("order chahiye mujhe", "mujhe parcel chahiye bhai", "nahi cancel mat karo, bhej do"),
        *("main ghar pe nahi hoon kal bhej dena", "jaldi bhejo yaar"),
        *("भेज दो", "मुझे चाहिए", "दोबारा भेजिए", "पार्सल भेज दीजिए", "आ जाओ", "हाँ चाहिए"),
        *("அனுப்புங்கள்", "வேண்டும்", "எனக்கு வேண்டும்", "மீண்டும் அனுப்புங்கள்", "பார்சல் வேணும்"),
        *("anuppunga", "enakku venum", "marubadiyum vaanga", "parcel venum", "thirumba anuppunga"),
    ],
)
def test_wants_the_parcel(text: str) -> None:
    check(text, deliver=True, want=None, off_topic=False, stop=False)


def test_wants_the_parcel_at_another_address() -> None:
    check("naye address par bhej do", deliver=True, want=Want.ADDRESS)


@pytest.mark.parametrize(
    "text",
    [
        *("don't deliver", "do not send it", "I don't want it", "please do not come", "cancel it"),
        *("did you send it", "you did not deliver", "when will you come", "where is my parcel?"),
        *("why did you come?", "send me the OTP", "send refund", "I need a job", "I want a refund"),
        *("mat bhejo", "nahi chahiye", "bhejna mat", "kal mat aana", "parcel kahan hai?"),
        *("kab bhejoge", "kab tak aayega", "wapas bhej do", "refund bhejo", "otp bhejo"),
        *("parcel bheja kya?", "mujhe pizza chahiye", "agent chahiye", "kya chahiye", "ok", "hi"),
        *("मत भेजो", "नहीं चाहिए", "कब आएगा?", "वापस भेज दो", "मेरा पार्सल कहाँ है?"),
        *("அனுப்ப வேண்டாம்", "வேண்டாம்", "எப்போ வருவீங்க?", "பார்சல் எங்கே?", "வராதீங்க"),
        *("anuppa venda", "parcel enga?", "eppo varuveenga", "enakku loan venum"),
        *("fake attempt, parcel mil gaya", "ghar pe hoon", "address galat hai", "call me"),
    ],
)
def test_does_not_ask_for_the_parcel(text: str) -> None:
    check(text, deliver=False)


@pytest.mark.parametrize(
    ("text", "day"),
    [
        *((text, None) for text in ("aaj aayega kya?", "aaj aayega kya", "aaj aayega?")),
        *((text, None) for text in ("kal milega kya", "aaj delivery hogi kya?", "aaj mil jayega?")),
        *((text, None) for text in ("will it come today", "Will my parcel arrive tomorrow?")),
        *((text, None) for text in ("आज आएगा क्या?", "कल मिलेगा क्या", "இன்று வருமா?", "inniku varuma")),
        ("aaj aa sakte ho kya?", TODAY),
        ("kal aaoge?", TOMORROW),
        ("can you come today?", TODAY),
        ("aaj bhej do", TODAY),
        ("aaj aayega kya? nahi to kal bhejo", TOMORROW),
    ],
)
def test_a_question_about_the_parcel_is_no_wish(text: str, day: DayWords | None) -> None:
    check(text, day=day, plain_yes=False, off_topic=False)
    assert day or understand(text).unknown


@pytest.mark.parametrize(
    "text",
    [
        *("leave it with security", "leave with the guard", "give it to the watchman"),
        *("please drop it at the reception", "hand it over to security", "deliver to reception"),
        *(
            "can you leave it with the guard?",
            "leave it at the security gate",
            "guard will take it",
        ),
        *("guard ko de dena", "security ke paas chhod do", "watchman ko de do", "guard le lega"),
        *("reception pe rakh do", "gate pe guard ko de dena", "chowkidar ko pakda dena"),
        *("गार्ड को दे देना", "सिक्योरिटी के पास छोड़ दो", "चौकीदार को दे दीजिए", "रिसेप्शन पर रख दो"),
        *("செக்யூரிட்டியிடம் கொடுங்கள்", "வாட்ச்மேன் கிட்ட குடுங்க", "காவலாளியிடம் கொடுத்துடுங்க"),
        *("security kitta kudunga", "watchman kitta kuduthudunga", "reception la vachidunga"),
    ],
)
def test_leave_with_security(text: str) -> None:
    check(text, note=SECURITY, odd_note=False, unknown=False, off_topic=False)


def test_security_with_a_day() -> None:
    check("kal shaam security ko de dena", day=TOMORROW, slot=EVENING, note=SECURITY, unknown=False)
    check("kal shaam bhejna, guard ko de dena", day=TOMORROW, note=SECURITY, unknown=False)


@pytest.mark.parametrize(
    "text",
    [
        *("guard ko de diya kya", "is there a security guard?", "the guard took it yesterday"),
        *("security ne aane nahi diya", "guard ko mat dena", "haan security ko", "security"),
        *("security said no", "செக்யூரிட்டி உள்ளே விடல"),
    ],
)
def test_security_without_an_instruction(text: str) -> None:
    check(text, note=None, plain_yes=False, unknown=not understand(text).odd_note)


def test_an_instruction_with_a_condition_is_not_the_fixed_note() -> None:
    check("give it to the guard if I am out", note=None, odd_note=True, unknown=True)


@pytest.mark.parametrize(
    "text",
    [
        *("give it to my neighbour", "leave it with the neighbours", "leave at the door"),
        *("leave it outside", "keep it near the door", "put it in the shoe rack", "ring the bell"),
        *("don't ring the bell", "don't leave it with the guard", "drop it at my shop"),
        *("give it to my friend", "can you leave it at the gate?", "bring change"),
        *("padosi ko de dena", "neighbour ko de dena", "shop pe rakh do", "gate pe chhod dena"),
        *("darwaze ke paas rakh do", "bahar rakh do", "dukaan pe de dena", "padosi le lega"),
        *("padosi ko mat dena", "bagal wale ghar mein de do", "bell mat bajana"),
        *("पड़ोसी को दे दो", "दरवाजे पर रख दो", "दुकान पर दे देना", "घंटी मत बजाना", "बाहर छोड़ दो"),
        *("பக்கத்து வீட்டில் கொடுங்கள்", "வாசலில் வைங்க", "கடையில் கொடுங்க", "பெல் அடிக்காதீங்க"),
        *("pakkathu veetla kudunga", "vaasalla vachidunga", "friend kitta kudunga"),
    ],
)
def test_an_instruction_that_we_cannot_pass_on(text: str) -> None:
    check(text, odd_note=True, note=None, unknown=False, plain_yes=False, off_topic=False)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("yes, leave it at the door", {"yes": True, "odd_note": True}),
        ("haan padosi ko de dena", {"yes": True, "odd_note": True}),
        ("haan padosi", {"odd_note": False, "unknown": True}),
        ("yes, my neighbour", {"odd_note": False, "unknown": True}),
        ("padosi ko de diya tha", {"odd_note": False, "unknown": True}),
        ("kal shaam gate pe rakh do", {"odd_note": True, "day": TOMORROW, "slot": EVENING}),
        ("kal shaam padosi ko de dena", {"odd_note": True, "day": TOMORROW, "unknown": False}),
        ("I am on leave tomorrow", {"odd_note": False, "unknown": True, "day": None}),
        ("leave it", {"odd_note": False, "unknown": True}),
        ("rakh do", {"yes": True, "odd_note": False}),
        ("give it to my wife", {"note": FAMILY, "odd_note": False}),
    ],
)
def test_instructions_in_a_mixed_message(text: str, expected: dict[str, Any]) -> None:
    check(text, plain_yes=text == "rakh do", **{k: v for k, v in expected.items()})


@pytest.mark.parametrize(
    "text",
    [
        *("nobody came", "No one came to my house", "nobody called me", "he never came"),
        *("delivery boy never called", "you guys never came", "no courier came yesterday"),
        *("he did not come", "the delivery boy didn't even call", "nobody visited", "fake attempt"),
        *("I was at home all day but nobody came", "why did nobody come? nobody came at all"),
        *("why nobody came?", "koi kyun nahi aaya?", "कोई क्यों नहीं आया?"),
        *("koi nahi aaya", "koi aaya hi nahi", "kal koi nahi aaya tha", "delivery wala nahi aaya"),
        *("kisi ne call nahi kiya", "call nahi aaya", "koi nhi aya", "parcel nahi aaya"),
        *("kal kyun nahi aaye", "delivery nahi hui", "main ghar pe tha koi nahi aaya"),
        *("कोई नहीं आया", "डिलीवरी वाला नहीं आया", "कोई आया ही नहीं", "किसी ने फोन नहीं किया"),
        *("யாரும் வரவில்லை", "நேற்று யாரும் வரல", "யாரும் போன் பண்ணல", "டெலிவரி பாய் வரவே இல்லை"),
        *("yaarum varala", "nethu yaarume varala", "yaarum varave illa", "yaarum call pannala"),
    ],
)
def test_nobody_came(text: str) -> None:
    check(text, never_came=True, plain_yes=False, off_topic=False)


def test_nobody_came_keeps_the_wish() -> None:
    check("koi nahi aaya, kal shaam bhejo", never_came=True, day=TOMORROW, slot=EVENING)
    check("nobody came. Cancel it", never_came=True, want=Want.RETURN)


@pytest.mark.parametrize(
    "text",
    [
        *(
            "he came yesterday",
            "I was not at home when he came",
            "message nahi aaya",
            "koi aaya tha",
        ),
        *("otp nahi aaya", "refund nahi aaya", "samajh nahi aaya", "koi nahi hai ghar pe"),
        *("nobody is at home", "agar koi nahi aaya to", "kal koi nahi aayega", "main nahi aaya"),
        *("maine call nahi kiya", "I did not call", "call mat karna", "don't come", "never mind"),
        *("main ghar pe nahi tha jab wo aaya", "समझ नहीं आया", "मैसेज नहीं आया", "कोई नहीं है"),
        *("மெசேஜ் வரவில்லை", "நான் வரவில்லை", "வர வேண்டாம்", "message varala", "ok", "kal aana"),
        *("nobody came?", "koi nahi aaya kya?", "kya koi nahi aaya?", "koi nahi aaya kya"),
        *("कोई नहीं आया क्या?", "யாரும் வரவில்லையா?", "did anybody come?"),
    ],
)
def test_no_claim_that_nobody_came(text: str) -> None:
    check(text, never_came=False)


@pytest.mark.parametrize(
    "text",
    [
        *("what is the cricket score", "who won the match today?", "India ka score kya hai"),
        *("how is the weather today", "will it rain tomorrow?", "tell me a joke", "sing a song"),
        *("which movie should I watch", "who is the prime minister of India", "any good recipe?"),
        *("how to make biryani", "can you do my homework", "I need a loan", "give me a job"),
        *("what does my horoscope say", "who are you", "Who are you?", "what is your name"),
        *("how are you", "hi, how are you?", "are you a robot", "what are you doing", "i love you"),
        *("hello, whats up", "what is the capital of France", "gold rate today", "thanks, a joke?"),
        *("aaj ka match kaun jeeta", "aaj mausam kaisa hai", "kal baarish hogi kya", "gaana sunao"),
        *(
            "ek joke sunao",
            "koi achhi film batao",
            "chunav kaun jeetega",
            "biryani kaise banate hain",
        ),
        *("suggest a good laptop", "which phone should I buy?", "which laptop is best?"),
        *("best mobile batao", "accha sa phone batao", "kaunsa phone lu", "best phone under 20000"),
        *("एक अच्छा फोन बताओ", "कौन सा फोन खरीदूं?", "अच्छा लैपटॉप बताओ"),
        *("ஒரு நல்ல போன் சொல்லுங்கள்", "எந்த போன் வாங்கலாம்?", "nalla phone sollunga"),
        *("homework kar do", "mujhe loan chahiye", "naukri chahiye", "mera rashifal batao"),
        *("aap kaun ho", "kaun ho tum", "aapka naam kya hai", "kaise ho", "kya kar rahe ho"),
        *("kya haal hai bhai", "khana khaya?", "bahut garmi hai aaj", "kal mausam kaisa rahega"),
        *("आज का मैच कौन जीता", "मौसम कैसा है", "एक चुटकुला सुनाओ", "गाना सुनाओ", "आप कौन हैं"),
        *("आपका नाम क्या है", "कैसे हो", "क्या कर रहे हो", "मुझे लोन चाहिए", "कल बारिश होगी क्या"),
        *("प्रधानमंत्री कौन है", "खीर कैसे बनाते हैं", "मेरा राशिफल बताओ", "कोई अच्छी फिल्म बताओ"),
        *("இன்று மழை வருமா?", "கிரிக்கெட் ஸ்கோர் என்ன", "ஒரு ஜோக் சொல்லு", "பாட்டு பாடு", "நீங்க யாரு"),
        *("உங்க பேர் என்ன", "எப்படி இருக்கீங்க", "என்ன பண்றீங்க", "எனக்கு கடன் வேண்டும்", "வேலை வேண்டும்"),
        *("தேர்தலில் யார் ஜெயிப்பாங்க", "பிரியாணி செய்வது எப்படி", "ராசிபலன் சொல்லுங்க", "நல்ல படம் சொல்லு"),
        *("match score enna", "epdi irukeenga", "saptingala", "neenga yaaru", "oru joke sollu"),
        *(
            "unga peru enna",
            "enna panreenga",
            "nalla padam epdi",
            "loan kidaikuma",
            "mazhai varuma",
        ),
    ],
)
def test_off_topic(text: str) -> None:
    check(text, off_topic=True, unknown=True, deliver=False, day=None, slot=None, want=None)


@pytest.mark.parametrize(
    "text",
    [
        *("yes", "hi", "thanks", "asdf", "what?", "ok good", "no", "?", "how much", "why", "STOP"),
        *(
            "where is my parcel",
            "who will deliver it",
            "who is the delivery boy",
            "how will you come",
        ),
        *("it is raining, come tomorrow", "yes unless it rains", "no, it is raining", "ye kya hai"),
        *("after the match please come", "bring my order after the movie", "near the cinema hall"),
        *("near Cricket Ground road", "address does not match", "biryani order kahan hai"),
        *("kal match hai, parso aana", "kal match hai to parso", "baarish ho rahi hai, shaam ko"),
        *("ha match ke baad", "loan nahi order chahiye", "stop sending me jokes and messages"),
        *("suggest a time", "batao kab aaoge", "phone karke batao", "phone karo aane se pehle"),
        *("phone kharab hai", "accha phone karo", "accha phone number batao", "फोन करके बताओ"),
        *("best mobile batao, kal shaam", "which phone should I buy? deliver it tomorrow"),
        *("yes. which phone should I buy?", "accha batao mera phone kab aayega", "போன் பண்ணுங்க"),
        *("suggest a good laptop, evening is fine", "which phone number should I call?"),
        *("cancel karo, mausam kharab hai", "mere parcel ka kya haal hai", "kaise bhejoge"),
        *("baarish me delivery hogi?", "job pe hoon shaam ko aana", "मौसम खराब है, कल आना"),
        *("मेरा पार्सल कैसे आएगा", "மழை பெய்யுது நாளைக்கு வாங்க", "பார்சல் எப்படி வரும்"),
        *("mazhai, naalaiku vaanga", "I will be back from my movie at 6 pm", "kaun aaya tha"),
    ],
)
def test_not_off_topic(text: str) -> None:
    check(text, off_topic=False)


@pytest.mark.parametrize(
    ("text", "foreign"),
    [
        *((text, True) for text in ("আগামীকাল আসুন", "రేపు రండి", "ನಾಳೆ ಬನ್ನಿ", "നാളെ വരൂ", "કાલે આવજો")),
        *((text, True) for text in ("ਕੱਲ੍ਹ ਆਓ", "کل آنا", "ok రేపు రండి", "明天来", "завтра")),
        *((text, False) for text in ("tomorrow", "कल आना", "நாளை வாங்க", "café", "👍", "12", "...")),
        *((text, False) for text in ("कल evening வாங்க", "please deliver రేపు tomorrow evening")),
    ],
)
def test_foreign_scripts(text: str, foreign: bool) -> None:
    check(text, foreign=foreign)
    assert not (foreign and understand(text).plain_yes)


@pytest.mark.parametrize(
    "text",
    [
        *("terrible service", "you are all liars", "shame on you", "get lost", "this app sucks"),
        *("jhoothe ho tum log", "besharam", "faltu company", "bhaad mein jao", "kutte", "chor ho"),
        *("शर्म करो", "झूठे हो", "कुत्ते", "भाड़ में जाओ", "फालतू"),
        *("நாயே", "திருடன்", "மடையன்", "கேவலமான சேவை", "வெட்கமா இல்லையா"),
        *("madaiya", "thiruttu pasanga", "loosu paya", "kevalam", "naaye"),
    ],
)
def test_more_abuse(text: str) -> None:
    check(text, abuse=True, stop=False, plain_yes=False, off_topic=False)


@pytest.mark.parametrize(
    "text",
    [
        *("don't bother me", "Dont disturb me", "do not disturb me please", "stop bothering me"),
        *("stop disturbing me", "You people are useless, don't bother me", "useless"),
        *("pareshan mat karo", "mujhe pareshan mat kijiye", "disturb mat karo", "tang mat karo"),
        *("परेशान मत करो", "मुझे परेशान मत कीजिए", "मुझे तंग मत करो"),
        *("தொந்தரவு செய்யாதீர்கள்", "என்னை தொந்தரவு செய்யாதீர்கள்", "தொல்லை செய்யாதீர்கள்"),
        *("என்னை தொல்லை செய்யாதீர்கள்", "தொந்தரவு பண்ணாதீங்க", "பயனற்ற சேவை", "பயனற்றவர்கள்"),
        *("thontharavu pannadheenga", "ennai thollai pannadhinga"),
    ],
)
def test_leave_me_alone(text: str) -> None:
    """The same wish in each language, so that the answer is the same."""
    check(text, abuse=True, unknown=False, no=False, stop=False, off_topic=False)


def test_time_beside_leave_me_alone() -> None:
    check("don't disturb me in the afternoon", slot=None, abuse=True)
    check("don't disturb me in the afternoon, come in the evening", slot=EVENING, abuse=True)
    check("pareshan mat karo, kal aana", day=TOMORROW, abuse=True)


def test_phone_is_still_a_call() -> None:
    check("phone karo aane se pehle", note=CALL, off_topic=False)
    check("suggest a good laptop, deliver tomorrow evening", day=TOMORROW, slot=EVENING)
    check("best mobile batao aur kal shaam bhejna", day=TOMORROW, slot=EVENING, off_topic=False)


@pytest.mark.parametrize(
    ("offered", "text", "expected"),
    [
        *(
            (Action.ADDRESS, text, {"plain_yes": True, "yes": True, "want": None})
            for text in (
                *("haan address sahi hai", "yes the address is correct", "sahi pata hai", "yes"),
                *("ஆம் முகவரி சரி", "हाँ पता सही है", "address sahi hai", "pincode correct"),
                *("haan yahi address hai", "aama address seri"),
            )
        ),
        *(
            (Action.ADDRESS, text, {"plain_yes": False, "yes": False, "want": Want.ADDRESS})
            for text in ("address galat hai", "wrong address", "पता गलत है", "முகவரி தவறு")
        ),
        (Action.ADDRESS, "address sahi nahi hai", {"yes": False, "want": Want.ADDRESS}),
        (Action.ADDRESS, "haan par address badal do", {"plain_yes": False}),
        (Action.ADDRESS, "yes but the flat is wrong", {"plain_yes": False}),
        *(
            (
                Action.PAYMENT_MODE,
                text,
                {"yes": True, "want": Want.PAY_ONLINE, "unknown": False},
            )
            for text in (
                *("haan online payment kar do", "yes online", "ok UPI", "yes pay online"),
                *("हाँ ऑनलाइन", "ஆம் ஆன்லைன்", "haan online kar do", "ok gpay"),
            )
        ),
        (Action.PAYMENT_MODE, "yes", {"plain_yes": True}),
        (Action.PAYMENT_MODE, "online nahi", {"no": True, "yes": False, "want": None}),
        (Action.PAYMENT_MODE, "how much do I pay online?", {"plain_yes": False, "unknown": True}),
        *(
            (
                Action.RTO,
                text,
                {"yes": True, "want": Want.RETURN, "unknown": False, "deliver": False},
            )
            for text in (
                *("haan cancel kar do", "yes return it", "haan wapas bhej do", "ok cancel"),
                *("हाँ रद्द कर दो", "ஆம் ரத்து செய்யுங்கள்", "seri cancel pannunga"),
            )
        ),
        *(
            (Action.RTO, text, {"no": True, "want": None, "yes": False, "unknown": False})
            for text in (
                *("cancel mat karo", "don't return it", "cancel nahi karna", "wapas mat bhejo"),
                *("don't cancel", "रद्द मत करो", "cancel panna vendam"),
            )
        ),
        (Action.RTO, "yes", {"plain_yes": True}),
        (Action.RTO, "haan bhej do", {"plain_yes": False, "deliver": True, "unknown": True}),
        (Action.RTO, "nahi, mujhe chahiye", {"no": True, "deliver": True, "want": None}),
        (Action.REATTEMPT, "cancel mat karo", {"no": False, "want": None, "unknown": True}),
        (Action.REATTEMPT, "haan address sahi hai", {"yes": True, "unknown": True}),
        (Action.REATTEMPT, "yes online", {"yes": True, "unknown": True}),
        (None, "haan address sahi hai", {"yes": True, "unknown": True}),
    ],
)
def test_the_offer_gives_short_answers_their_meaning(
    offered: Action | None, text: str, expected: dict[str, Any]
) -> None:
    found = understand(text, offered=offered)
    assert {name: getattr(found, name) for name in expected} == expected, f"{text!r}: {found}"


@pytest.mark.parametrize("offered", [None, *Action])
@pytest.mark.parametrize("text", ["bhej do", "send it", "भेज दो", "அனுப்புங்கள்"])
def test_send_it_is_clear_with_any_offer(text: str, offered: Action | None) -> None:
    found = understand(text, offered=offered)
    assert found.deliver
    assert not found.unknown
    assert not found.yes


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
        ("send me the link", Language.ENGLISH),
        ("leave it with the guard", Language.ENGLISH),
        ("send it to my shop", Language.ENGLISH),
        ("guard ko de dena", Language.HINGLISH),
        ("security kitta kudunga", Language.TAMIL),
        ("कल शाम", Language.HINDI),
        ("ok कल", Language.HINDI),
        ("நாளை", Language.TAMIL),
        ("naalaiku evening vaanga", Language.TAMIL),
        ("seri", Language.TAMIL),
        ("hmm hold on, bring it tomorrow afternoon", Language.ENGLISH),
        ("ah ok, tomorrow works", Language.ENGLISH),
        ("hmm", None),
        ("hmm theek hai", Language.HINGLISH),
        ("hmm sari", Language.TAMIL),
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
        ("मैंने कोई ऑर्डर नहीं किया", {"want": Want.NOT_ORDERED}),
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
    started = time.process_time()  # our own work, not the waiting on a busy machine
    understand(piece * (8000 // len(piece)))
    assert time.process_time() - started < 1.5  # about 0.3 here. A quadratic pattern took 2.4


@pytest.mark.parametrize(
    "text",
    [
        *("Call me please", "call me", "please call me", "call karo", "mujhe call karo"),
        *("मुझे फोन करो", "கால் பண்ணுங்க"),
    ],
)
def test_a_wish_for_a_call_and_nothing_else_goes_to_a_person(text: str) -> None:
    check(text, want=Want.HUMAN, unknown=False)


@pytest.mark.parametrize(
    "text",
    [
        *("yes call me", "tomorrow evening, call me", "call me when you are near", "don't call me"),
        *("kab call karoge", "call nahi aaya", "best phone batao", "call karke aana"),
    ],
)
def test_a_call_beside_something_else_does_not(text: str) -> None:
    assert understand(text).want is not Want.HUMAN, understand(text)


@pytest.mark.parametrize(
    "text",
    [
        *("10% off do to le lunga", "Give me 10% off and I take it", "10 percent off"),
        *("50 rupees off do", "flat 50% off do", "10% discount do"),
    ],
)
def test_money_off_in_numbers(text: str) -> None:
    check(text, want=Want.DISCOUNT, day=None, slot=None)


def test_a_day_that_was_missed_is_still_wanted() -> None:
    for text in ("Saturday chahiye tha", "शनिवार चाहिए था"):
        check(text, day=DayWords(weekday=5), unknown=False)
    check("26 dec chahiye tha", day=DayWords(day=26, month=12), unknown=False)
    # "Kal" and "parso" also mean yesterday, and beside "tha" they do.
    for text in ("kal chahiye tha", "parso chahiye tha", "Saturday aaya tha"):
        check(text, day=None, unknown=True)


# --- Found with the open hard cases. These sentences are others, so they test the rule.


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("tomorrow I am travelling, come on Thursday morning", {"day": weekday(3), "no": False}),
        ("not in town on Friday. Saturday evening please", {"day": weekday(5), "slot": EVENING}),
        ("kal office hai, friday shaam", {"day": weekday(4), "slot": EVENING}),
        ("subah office hota hai, shaam ko aana", {"day": None, "slot": EVENING}),
        ("कल बाहर हूं, परसों सुबह", {"day": AFTER, "slot": MORNING}),
        ("naalaiku oorla illa, velli kaalaila vaanga", {"day": weekday(4), "slot": MORNING}),
        ("monday busy hu", {"day": None, "no": True}),
        # The parcel goes there, so the place says nothing against that day.
        ("office pe bhejo monday ko", {"day": weekday(0), "no": False}),
        ("deliver to my office on friday morning", {"day": weekday(4), "slot": MORNING}),
        ("it says out for delivery today", {"day": TODAY, "no": False}),
    ],
)
def test_a_day_on_which_they_are_away_is_no_wish(text: str, expected: dict[str, Any]) -> None:
    check(text, **expected)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("is saturday chutti hai, shaam ko aa jao", {"day": weekday(5), "slot": EVENING}),
        ("naalaiku leavu, madhiyam vaanga", {"day": TOMORROW, "slot": AFTERNOON}),
        ("friday was better, same time", {"day": weekday(4), "unknown": False}),
        ("no, monday was fine", {"day": weekday(0), "no": True}),
        ("friday was terrible, nobody came", {"day": None, "never_came": True}),
        ("come at the end of the month in the evening", {"day": MONTH_END, "slot": EVENING}),
        ("mahine ke aakhir me subah bhejna", {"day": MONTH_END, "slot": MORNING}),
    ],
)
def test_other_ways_to_name_a_day(text: str, expected: dict[str, Any]) -> None:
    check(text, **expected)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("நாளைக்கே காலையில வாங்க", {"day": TOMORROW, "slot": MORNING, "unknown": False}),
        ("innaike anuppunga", {"day": TODAY, "unknown": False}),
        ("naalaiku kaalaila vandha nallarkum", {"day": TOMORROW, "slot": MORNING}),
        ("மாலையே வாங்க", {"slot": EVENING, "unknown": False}),
        ("kaale kutta", {"slot": None, "unknown": True}),  # no Tamil time is left in it
    ],
)
def test_tamil_endings_that_only_add_weight(text: str, expected: dict[str, Any]) -> None:
    check(text, **expected)


@pytest.mark.parametrize(
    "text", ["thirumba eduthutu ponga", "திரும்ப எடுத்துக்கோங்க", "idhu vendam, return eduthukonga"]
)
def test_take_it_back_in_tamil(text: str) -> None:
    check(text, want=Want.RETURN)


@pytest.mark.parametrize(
    "text", ["yes, waiting", "ok, i will wait", "haan wait kar raha hu", "चलो ठीक है"]
)
def test_a_yes_with_an_empty_word_beside_it(text: str) -> None:
    assert understand(text, offered=Action.REATTEMPT).plain_yes


@pytest.mark.parametrize("text", ["waiting", "yes, waiting since morning", "waiting since friday"])
def test_waiting_is_no_yes_and_names_no_time(text: str) -> None:
    found = check(text, day=None, slot=None)
    assert not found.plain_yes


@pytest.mark.parametrize(
    ("text", "past"),
    [
        ("kal poora din ghar pe tha, koi nahi aaya", True),
        ("nobody came yesterday", True),
        ("nobody came yesterday, send it today", False),
        ("why did nobody come yesterday?", False),
        ("yes", False),
    ],
)
def test_a_story_without_a_wish(text: str, past: bool) -> None:
    check(text, only_past=past)


def test_an_unclear_day_is_said_to_be_unclear() -> None:
    check("kal ya parso subah", day=None, slot=MORNING, day_unclear=True)
    check("kal subah", day=TOMORROW, day_unclear=False)
    check("subah", day=None, slot=MORNING, day_unclear=False)


def test_a_time_among_strange_words_is_reported() -> None:
    check("blorp subah wala scene", slot=None, unknown=True, time_left_out=True)
    check("subah aana", slot=MORNING, time_left_out=False)
    check("kal aayega kya?", time_left_out=False)
    check("ek kaam karo, kal aana", day=TOMORROW, unknown=False)


def test_an_address_shows_no_language() -> None:
    check("3rd cross street, no 19", language=None)
    check("my flat is on 3rd cross street", language=Language.ENGLISH)


def test_knocking_off_money_is_no_note_for_the_courier() -> None:
    check(
        "knock off some money and come tomorrow", want=Want.DISCOUNT, odd_note=False, day=TOMORROW
    )
    check("knock on the door", odd_note=True)
