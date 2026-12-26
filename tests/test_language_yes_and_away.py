"""Words beside a yes, and days on which somebody is away. Two things that look simple.

A review found most of these sentences. The first rules for them booked, or took a parcel back,
although the customer had said something else beside the yes.
"""

from dataclasses import replace
from datetime import date, datetime
from uuid import UUID

import pytest

from app.agent.guess import from_model
from app.agent.policy import decide
from app.agent.states import State
from app.agent.steps import (
    Book,
    PendingOffer,
    Reply,
    ShowOutcome,
    Situation,
    known_details,
)
from app.ai.types import Classified, Intent
from app.clock import IST
from app.core.rules import AddressChange, Payload, PaymentChange, Reattempt, Return, Slot
from app.language.dates import resolve_day
from app.language.lexicon import Hint, entries
from app.language.normalize import normalize
from app.language.reader import tokenize
from app.language.types import Language
from app.language.understand import understand
from app.tms.types import Action

NOW = datetime(2026, 12, 21, 10, tzinfo=IST)  # a Monday
TOMORROW, SATURDAY = date(2026, 12, 22), date(2026, 12, 26)
OFFERS: dict[str, tuple[Payload, Action]] = {
    "time": (Reattempt(date=date(2026, 12, 24), slot=Slot.EVENING), Action.REATTEMPT),
    "return": (Return(reason="CUSTOMER REQUESTED RETURN"), Action.RTO),
    "payment": (PaymentChange(), Action.PAYMENT_MODE),
    "address": (
        AddressChange(line1="Flat 12B", landmark="Clock Tower", city="Testville", pincode="999001"),
        Action.ADDRESS,
    ),
}


def books(kind: str, text: str) -> bool:
    payload, action = OFFERS[kind]
    offer = PendingOffer(UUID(int=1), "digest", 1, payload)
    state = State.AWAITING_CONFIRMATION
    chat = Situation(version=1, state=state, language=Language.ENGLISH, offer=offer)
    step = decide(chat, understand(text, offered=action), saw=1, received=NOW, now=NOW)
    return isinstance(step, Book)


@pytest.mark.parametrize("kind", OFFERS)
@pytest.mark.parametrize(
    "text", ["Hann", "haann", "yess", "jii", "yupp", "okayy", "theekk", "confirmm"]
)
def test_doubled_final_letter_in_a_reply(kind: str, text: str) -> None:
    assert books(kind, text)
    for extra in ("?", " but wait", " nahi", " if free", " par subah", " 👎"):
        assert not books(kind, text + extra)


@pytest.mark.parametrize("text", ["noo", "nopee", "nahinn", "illaii"])
def test_a_stretched_no_is_still_a_refusal(text: str) -> None:
    for _, action in OFFERS.values():
        heard = understand(text, offered=action)
        assert heard.no
        assert not heard.plain_yes


def test_a_doubled_ending_cannot_turn_any_word_into_agreement() -> None:
    for text in ("yy", "hmm", "hann maybe", "not yess", "confirmm?", "noo yess", "yess if paid"):
        assert not books("time", text)


@pytest.mark.parametrize(
    "text",
    [
        "Thursday was fine when I ordered",
        "Thursday was okay last week",
        "Thursday evening was good originally",
        "Thursday was right then",
        "Thursday tha theek us waqt",
        "Thursday tha sahi pehle to",
        "guruvar tha theek",
        "गुरुवार था ठीक पहले",
        "गुरुवार था सही",
        "Thursday was sari munnadi",
        "வியாழன் was சரி",
        "ok so is it out for delivery",
        "yes out for delivery today",
        "haan out for delivery hai kya",
        "ok out for delivery ho gaya",
        "हां out for delivery है",
        "sari out for delivery ah",
        "சரி out for delivery ஆ",
        "yes Thursday holiday",
        "ok but Thursday is a holiday",
        "ok it is a holiday",
        "haan Thursday ko chhutti hai",
        "theek hai chutti hai",
        "haan us din holiday hai",
        "हां गुरुवार को छुट्टी है",
        "ठीक है छुट्टी है",
        "sari viyazhan leavu",
        "ok annaiku leavu",
        "சரி அன்று விடுமுறை",
        "haan ek kaam karo",
        "ठीक है एक काम करो",
    ],
)
def test_a_yes_with_something_else_books_no_time(text: str) -> None:
    assert not books("time", text), understand(text)


@pytest.mark.parametrize(
    "text",
    [
        "yes I'm waiting",
        "ok will wait",
        "yes still waiting for it",
        "haan intezaar kar raha hoon",
        "theek hai wait karungi",
        "haan ji wait kar rahe hain",
        "हां इंतजार कर रही हूं",
        "ठीक है इंतजार करूंगा",
        "sari wait panren",
        "ok waiting la iruken",
        "சரி காத்திருக்கேன்",
        "ok is it out for delivery now",
        "yes it is out for delivery",
        "हां out for delivery है",
        "sari out for delivery",
        "yes day off",
        "சரி லீவு",
        "ok ek kaam karo",
    ],
)
def test_a_yes_with_something_else_takes_nothing_back(text: str) -> None:
    assert not books("return", text), understand(text)


@pytest.mark.parametrize(
    "text",
    [
        "Thursday is right",
        "haan Thursday theek hai",
        "ஆமா வியாழன் சரி",
        "yes, waiting",
        "haan wait karunga",
    ],
)
def test_a_clear_yes_still_books(text: str) -> None:
    assert books("time", text), understand(text)


AT_HOME = (
    *("ok i am at home", "haan ghar pe hoon", "हां घर पर हूं", "sari veetla iruken"),
    *("சரி வீட்ல இருக்கேன்", "ok i will be there", "yes available", "ok im free", "ok anytime"),
    *("yes home now", "சரி இருப்பேன்", "ok come home", "haan aa jao", "sari vaanga"),
    *("ok aa raha hai", "haan aayega na", "haan mil jayega", "हां आ जाएगा", "हां मिल जाएगा"),
    *("ஆமா வரும்", "ok, waiting", "ok holiday"),
)


@pytest.mark.parametrize("text", AT_HOME)
@pytest.mark.parametrize("kind", ["return", "payment", "address"])
def test_a_yes_about_the_delivery_confirms_nothing_else(kind: str, text: str) -> None:
    """These customers wait for a parcel. Without this rule we took it back."""
    assert not books(kind, text), understand(text, offered=OFFERS[kind][1])


@pytest.mark.parametrize(
    ("kind", "text"),
    [
        ("return", "haan lena hai"),
        ("return", "haan rakh lo"),
        ("return", "aama venda"),
        ("return", "ஆமா வேண்டாம்"),
        ("payment", "ok on delivery"),
        ("payment", "yes at delivery time"),
        ("payment", "ok gpay to delivery boy"),
        ("address", "yes old address"),
        ("address", "yes purana address"),
        ("address", "yes new house"),
        ("address", "haan pin galat hai"),
        ("address", "aama aana landmark thappu"),
        # They name the offer, and still want something else.
        ("return", "yes i havent cancelled"),
        ("return", "aama naan cancel pannala"),
        ("return", "ஆமா நான் கேன்சல் பண்ணல"),
        ("return", "ok cancel the return"),
        ("return", "haan return cancel karo"),
        ("return", "haan return ko cancel karo"),
        ("return", "haan return nahi chahiye"),
        ("return", "yes return should be cancelled"),
        ("return", "aama return a cancel pannunga"),
        ("return", "haan mujhe wapas bhej do"),
        ("return", "yes send it back to me"),
        ("return", "haan wapas mere ko"),
        ("return", "हां मुझे वापस भेज दो"),
        ("return", "ஆமா எனக்கு திருப்பி அனுப்புங்க"),
        ("return", "yes can i return it"),
        ("return", "haan main hoon"),
        ("return", "yes i am"),
        ("payment", "yes could it be online"),
        ("address", "yes would the address be this"),
        ("return", "yes cancel later"),
        ("return", "yes return only after refund"),
        ("return", "haan mera hai"),
        ("return", "yes its mine"),
        ("return", "haan mujhe dena"),
        ("return", "हां मेरा है"),
        ("return", "aama enakku dhan"),
        ("return", "ஆமா என்னோட தான்"),
        ("payment", "yes i didnt pay online"),
        ("payment", "haan baad mein online"),
        ("payment", "ok half online"),
        ("payment", "yes discount milega online"),
        ("payment", "ghar pe online kar dunga ok"),
        ("address", "haan dusra address"),
        ("address", "yes different address"),
        ("address", "ஆமா வேற முகவரி"),
        ("address", "ok address change karo"),
        ("address", "ok change it"),
    ],
)
def test_a_yes_that_may_mean_the_opposite(kind: str, text: str) -> None:
    assert not books(kind, text), understand(text, offered=OFFERS[kind][1])


@pytest.mark.parametrize("kind", ["return", "payment", "address"])
@pytest.mark.parametrize(
    "text",
    [
        *("yes", "ok sir please", "yes do it", "haan kar do", "haan ji bhai kar dijiye"),
        *("हां कर दो", "जी हां", "sari pannunga", "சரி பண்ணுங்க", "ok 👍", "yes thank you"),
    ],
)
def test_a_bare_yes_confirms_every_offer(kind: str, text: str) -> None:
    assert books(kind, text), understand(text, offered=OFFERS[kind][1])


@pytest.mark.parametrize(
    ("kind", "text"),
    [
        ("return", "yes return it"),
        ("return", "haan wapas bhej do"),
        ("return", "yes, cancel the delivery and return the order"),
        ("return", "haan delivery cancel karke order wapas bhej do"),
        ("return", "हां डिलीवरी रद्द करके ऑर्डर वापस भेज दो"),
        ("return", "ஆமா டெலிவரியை ரத்து செய்து ஆர்டரைத் திருப்பி அனுப்புங்க"),
        ("return", "yes return my order"),
        ("return", "haan nahi chahiye"),
        ("return", "haan mujhe nahi chahiye"),
        ("return", "हां नहीं चाहिए"),
        ("return", "yes dont want it"),
        ("return", "haan wapas bhej dein"),
        ("return", "हां वापस भेज दें"),
        ("return", "haan mujhe return karna hai"),
        ("return", "yes i want to return it"),
        ("return", "yes i am sure"),
        ("return", "ஆம், ரத்து செய்து திருப்பி அனுப்புங்கள்"),
        ("return", "ஆமா திருப்பி அனுப்பலாம்"),
        ("payment", "haan main online pay karunga"),
        ("payment", "yes i want to pay online"),
        ("payment", "ஆமா மாத்தலாம்"),
        ("payment", "aama maathunga"),
        ("address", "haan yehi sahi hai"),
        ("payment", "yes switch it"),
        ("payment", "हां बदल दो"),
        ("payment", "ok i will pay online"),
        ("payment", "haan link bhej do"),
        ("address", "yes this address is right"),
        ("address", "haan yahi address sahi hai"),
    ],
)
def test_a_yes_that_names_the_offer(kind: str, text: str) -> None:
    assert books(kind, text), understand(text, offered=OFFERS[kind][1])


@pytest.mark.parametrize(
    "text",
    [
        "I finish office at 5, tomorrow evening is fine",
        "tomorrow evening once I'm back from work",
        "I'm busy today, tomorrow evening works",
        "today I'm travelling tomorrow evening is good",
        "my wife is out tomorrow but I'm home in the evening",
        "kal shaam office se lautne ke baad",
        "office ke baad kal shaam ko ghar pe milunga",
        "aaj bahar hoon kal shaam ko aana",
        "kal din mein office hai, shaam ko bhejna",
        "kal busy nahi hoon, shaam ko aa jao",
        "कल शाम ऑफिस से आने के बाद",
        "आज बाहर हूं कल शाम को आना",
        "कल दिन में ऑफिस है, शाम को भेज दो",
        "कल शाम को दफ्तर के बाद घर पर हूं",
        "naalaiku evening office mudinja apram veetla irupen",
        "naalaiku saayangalam oorla irupen",
        "inniku velila iruken, naalaiku evening vaanga",
        "நாளைக்கு சாயங்காலம் ஆபீஸ் முடிஞ்சதும் வாங்க",
        "நாளை மாலை ஊரில் இருப்பேன்",
    ],
)
def test_the_time_after_an_absence_is_the_wish(text: str) -> None:
    heard = understand(text)
    assert heard.day is not None, heard
    assert (resolve_day(heard.day, NOW), heard.slot) == (TOMORROW, Slot.EVENING), heard


@pytest.mark.parametrize(
    "text",
    [
        "I'm travelling tomorrow",
        "tomorrow I'm stuck at the office all day",
        "kal gaon ja raha hoon",
        "kal poora din office mein hoon",
        "कल मैं बाहर हूं",
        "कल गांव जा रहा हूं",
        "naalaiku velila poren",
        "நாளைக்கு ஊர்ல இல்ல",
    ],
)
def test_an_absence_refuses_its_day(text: str) -> None:
    heard = understand(text)
    assert (heard.day, heard.no) == (None, True), heard
    assert resolve_day(heard.refused_days[0], NOW) == TOMORROW


@pytest.mark.parametrize(
    "text",
    [
        "Sania ko dena",
        "give it to Sania",
        "sania will collect it",
        "meri wife Sania ghar pe hai",
        "Sania madam kitta kudunga",
        "my name is Sania",
    ],
)
def test_a_name_is_no_weekday(text: str) -> None:
    assert understand(text).day is None


@pytest.mark.parametrize(
    ("text", "day"),
    [
        ("tomorrow is a holiday, come", TOMORROW),
        ("kal chutti hai, aa jao", TOMORROW),
        ("naalaikke vaanga", TOMORROW),
        ("நாளைக்கே வாங்க", TOMORROW),
        ("sani kizhamai vaanga", SATURDAY),
        ("சனிக்கிழமையே வாங்க", SATURDAY),
    ],
)
def test_a_day_with_a_reason_or_an_ending(text: str, day: date) -> None:
    heard = understand(text)
    assert heard.day is not None
    assert resolve_day(heard.day, NOW) == day


def booked() -> Situation:
    payload = Reattempt(date=TOMORROW, slot=Slot.EVENING)
    return Situation(
        version=1,
        state=State.RESOLVED,
        language=Language.ENGLISH,
        finished=True,
        case_open=False,
        booked=payload,
    )


@pytest.mark.parametrize(
    "text",
    [
        "after Friday please",
        "Friday ke baad bhejna",
        "Wednesday or Thursday would be better",
        "something came up cant do tomorrow",
        "i changed my mind",
    ],
)
def test_half_a_wish_after_a_booking_goes_to_a_person(text: str) -> None:
    step = decide(booked(), understand(text), saw=1, received=NOW, now=NOW)
    assert isinstance(step, Reply)
    assert (step.template, step.state) == ("change_to_desk", State.NEEDS_HUMAN)


@pytest.mark.parametrize(
    "text",
    ["thanks, have a nice Sunday", "ok see you tomorrow", "dhanyavaad, kal milte hain"],
)
def test_a_goodbye_after_a_booking_is_no_change(text: str) -> None:
    step = decide(booked(), understand(text), saw=1, received=NOW, now=NOW)
    thanks = isinstance(step, Reply) and (step.template, step.state) == ("thanks", State.RESOLVED)
    assert thanks or isinstance(step, ShowOutcome), step


def test_a_refused_day_does_not_come_back_with_the_next_slot() -> None:
    offer = PendingOffer(UUID(int=1), "digest", 1, Reattempt(date=TOMORROW, slot=Slot.EVENING))
    state = State.AWAITING_CONFIRMATION
    chat = Situation(version=1, state=state, language=Language.ENGLISH, offer=offer)
    step = decide(chat, understand("not tomorrow, morning"), saw=1, received=NOW, now=NOW)
    payload = getattr(step, "payload", None)
    assert payload is None or payload.date != TOMORROW, step


def test_a_repeated_wish_does_not_bring_the_same_question_without_end() -> None:
    offer = PendingOffer(UUID(int=1), "digest", 1, Return(reason="CUSTOMER REQUESTED RETURN"))
    chat = Situation(
        version=1, state=State.AWAITING_CONFIRMATION, language=Language.ENGLISH, offer=offer
    )
    first = decide(chat, understand("cancel it"), saw=1, received=NOW, now=NOW)
    assert isinstance(first, Reply)
    assert (first.template, first.unclear) == ("confirm_rto", True)
    second = decide(
        replace(chat, unclear_turns=1), understand("cancel it"), saw=2, received=NOW, now=NOW
    )
    assert isinstance(second, Reply)
    assert second.state is State.NEEDS_HUMAN


@pytest.mark.parametrize("text", ["not tomorrow", "kal nahi", "im out tomorrow"])
def test_a_refused_day_stays_refused_in_the_next_message(text: str) -> None:
    offer = PendingOffer(UUID(int=1), "digest", 1, Reattempt(date=TOMORROW, slot=Slot.EVENING))
    state = State.AWAITING_CONFIRMATION
    chat = Situation(version=1, state=state, language=Language.ENGLISH, offer=offer)
    first = decide(chat, understand(text), saw=1, received=NOW, now=NOW)
    assert isinstance(first, Reply)
    assert first.draft is not None
    assert first.draft.day is None
    chat = replace(
        chat, state=first.state, offer=None, draft=first.draft, last_question=first.template
    )
    second = decide(chat, understand("morning"), saw=2, received=NOW, now=NOW)
    assert isinstance(second, Reply), "we ask for the day and do not pick one"
    assert second.template == "ask_when"
    assert second.draft is not None
    assert second.draft.slot is Slot.MORNING


NO_DAY = (
    *(
        "not tomorrow",
        "kal nahi hoga shaam ko",
        "tomorrow not possible, morning",
        "im out tomorrow",
    ),
    *("tomorrow or wednesday", "kal exam hai parso shaam", "not wednesday", "yes", "any day"),
)


@pytest.mark.parametrize("first", NO_DAY)
@pytest.mark.parametrize("second", NO_DAY)
def test_nobody_is_asked_for_the_day_without_end(first: str, second: str) -> None:
    """Two messages in turn, eight times. An offer or a person must come soon."""
    chat = Situation(version=1, state=State.OPENED, language=Language.ENGLISH)
    for asked, text in enumerate((first, second) * 4, start=1):
        step = decide(chat, understand(text), saw=99, received=NOW, now=NOW)
        if not isinstance(step, Reply) or step.state is State.NEEDS_HUMAN:
            return
        assert asked <= 4, (first, second)
        chat = replace(  # as the store keeps it
            chat,
            state=step.state,
            last_question=step.template,
            draft=step.draft or known_details(chat),
            unclear_turns=chat.unclear_turns + 1 if step.unclear else 0,
        )


@pytest.mark.parametrize(
    ("text", "day"),
    [
        ("today not possible tomorrow evening", TOMORROW),
        ("out of station tomorrow come wednesday evening", date(2026, 12, 23)),
        ("tomorrow after office im travelling", None),
        ("naalaiku office mudinja apram velila poren", None),
        ("kal main nahi hu", None),
        ("kal ghar se bahar hoon", None),
        ("kal exam hai parso shaam", None),
        ("12th main gate, tomorrow", TOMORROW),
    ],
)
def test_which_day_is_left(text: str, day: date | None) -> None:
    heard = understand(text)
    assert (heard.day and resolve_day(heard.day, NOW)) == day, heard


def test_a_model_does_not_bring_back_a_day_that_was_left() -> None:
    said = Classified(
        intent=Intent.RESCHEDULE,
        day="none",
        slot="none",
        talks_about_past=False,
        says_courier_never_came=False,
        courier_note="none",
        language="en",
    )
    heard = from_model(said, understand("after Friday some jugaad"), TOMORROW)
    assert heard.day_unclear


def test_a_word_for_an_absence_has_no_second_first_meaning() -> None:
    """The first meaning in the word list wins. "Office" stood there twice, in two languages."""
    special = {Hint.AWAY, Hint.WAITS, Hint.STATUS, Hint.ASIDE, Hint.GREETS}
    first: dict[str, object] = {}
    for _, phrase, meaning in entries():
        words = " ".join(token.word for token in tokenize(normalize(phrase)))
        assert words, "an empty phrase"
        first.setdefault(words, meaning[0].value)
        if meaning[0].value in special:
            assert first[words] == meaning[0].value, words
