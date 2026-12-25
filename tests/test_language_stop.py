"""Opting out. A missed STOP breaks a promise, a false one ends a delivery that was wanted."""

import pytest

from app.language.understand import understand


@pytest.mark.parametrize(
    "text",
    [
        *("stop", "STOP", "Stop.", "stop!!!", "STOP 🛑", "stop stop", "sssttoppp", "please stop"),
        *(
            "stop please",
            "stop ji",
            "s\u200btop",
            "ok stop",
            "yes stop",
            "no, stop",
            "stop it",
            "स्टॉप",
            "ஸ்டாப்",
        ),
        *("stop messaging", "stop messages", "stop texting me", "stop sending messages"),
        *("stop sending me these messages", "don't message me", "Don’t text me again"),
        *("do not contact me", "never contact me again", "unsubscribe", "opt out", "opt-out"),
        *("no more messages please", "I don't want any more messages", "remove me from your list"),
        *("ab bhejna band karo, stop", "message mat karo", "msg mat bhejo", "message band karo"),
        *("messages bhejna band karo", "mujhe message mat karna", "message nahi chahiye"),
        *("mat karo message", "baar baar message kyun, band karo", "message na bhejein"),
        *("aap message karna band kar do", "whatsapp mat karo", "band karo ye messages"),
        *("मैसेज मत करो", "संदेश मत भेजो", "मैसेज भेजना बंद करो", "मुझे मैसेज मत भेजिए", "मैसेज बंद करो"),
        *("செய்தி அனுப்ப வேண்டாம்", "மெசேஜ் அனுப்பாதீங்க", "செய்தி அனுப்பாதீர்கள்", "மெசேஜ் வேண்டாம்"),
        *("message anuppadhinga", "message pannadhinga", "msg anupatheenga", "message venda"),
        *("message panna vendam", "செய்திகளை நிறுத்துங்கள்", "message niruthunga"),
        *("kal shaam aana. STOP", "idiots stop messaging me", "stop, I already got it"),
        *("band karo", "band kar do please", "बंद करो", "நிறுத்து", "நிறுத்துங்கள்", "niruthunga"),
        *("don't call or message again", "message aur call mat karo", "don't send any texts"),
        *("bar bar message mat bhejo yaar", "இனிமேல் மெசேஜ் அனுப்பாதீங்க"),
        *(
            "S.T.O.P",
            "s t o p",
            "Ｓｔｏｐ",
            "ST0P",
            "🛑",
            "STOP bhai",
            "stop yaar",
            "stop plzz",
            "stop now",
        ),
        *("please stop sending me these", "please stop writing to me", "quit messaging me"),
        *("cease all messages", "stop sending me this stuff", "kindly stop texting us"),
        *("मैसेज रोकिए", "रोकिए मैसेज", "message roko", "messages rok dijiye"),
        *("மெசேஜ் அனுப்ப கூடாது", "செய்தி அனுப்பக்கூடாது", "message anuppa koodathu"),
        *(
            "no messages",
            "no messages please",
            "no further sms",
            "I want no more messages on this number",
            "remove my number",
            "leave me alone",
        ),
        *("I told you, don't message me", "remove me", "delete my number from your list"),
        *("message mat karo call karo", "मैसेज मत करो कॉल करो"),  # we can only write
    ],
)
def test_opts_out(text: str) -> None:
    found = understand(text)
    assert found.stop, found
    assert not found.plain_yes


@pytest.mark.parametrize(
    "text",
    [
        *("STOP kal shaam", "stop Flat 12 MG Road", "Stop sending to my old flat", "stop 411001"),
        *("स्टॉप कल शाम", "ஸ்டாப் நாளை மாலை", "please stop kal shaam"),
        # Not to somebody else, not now, or not to the old number: is that an opt-out?
        *("don't text the guard", "guard ko message mat karna", "गार्ड को मैसेज मत करना"),
        *("courier ko bolo message na kare, call kare", "don't message my wife"),
        *("Don't send message to old number, send to new number", "don't message me at night"),
        *(
            "raat ko message mat karo",
            "don't message me before 10",
            "purane number pe message mat karo",
        ),
        "you don't message me",
    ],
)
def test_what_may_be_an_opt_out_is_for_a_person(text: str) -> None:
    heard = understand(text)
    assert heard.maybe_stop
    assert not heard.stop


@pytest.mark.parametrize(
    "text",
    [
        "bus stop, Flat 9",
        "stop delivery",
        "stop calling me",
        "stop by tomorrow",
        "don't stop",
        "STOP",
    ],
)
def test_other_uses_of_the_keyword_are_not_doubtful(text: str) -> None:
    assert not understand(text).maybe_stop


@pytest.mark.parametrize(
    "text",
    [
        *(
            "near the bus stop",
            "don't stop the delivery",
            "stop wasting my time",
            "bus stop ke paas",
        ),
        *(
            "Pagal ho kya tum log, kitne message",
            "non stop baarish",
            "call mat karo kal shaam aana",
        ),
        *(
            "delivery mat roko",
            "message karo jab aao",
            "ruko",
            "band",
            "delivery band karo",
            "roko",
        ),
        *("message me when you reach the stop", "near bus stop message me", "message nahi aaya"),
        *("message karna mat bhoolna", "don't forget to message me", "I did not get any message"),
        *("why don't you message me before coming", "call mat karna, message karna", "nahi"),
        *("message karo call mat karo", "மெசேஜ் வரவில்லை", "मैसेज करो", "kal mat bhejo", "venda"),
        *(
            "don't stop messaging me",
            "stop the delivery",
            "2nd stop, main road",
            "order nahi chahiye",
        ),
        *("dukaan band hai", "gaadi band karo", "கடை நிறுத்து", "don't call before 5"),
        *("call or message me tomorrow", "haan band"),
        # They miss our messages, they do not refuse them.
        *(
            "no message came from the courier",
            "I got no messages from the courier",
            "no sms received",
        ),
        *(
            "why no message",
            "you never message before coming",
            "you guys don't message before coming",
        ),
        *(
            "there was no message",
            "I got no more messages",
            "koi message nahi aaya",
            "no message yet",
        ),
        *(
            "remove this number and add new one",
            "take my number",
            "don't just message me, come tomorrow",
        ),
        *("leave me alone parcel at gate", "don't leave me alone with this"),
        *(
            "call mat karo message karo",
            "call band karo message karo",
            "phone mat karo message bhejo",
        ),
        *("delivery roko message karo", "message rokna mat", "message mat roko"),
        *("मैसेज मत रोको", "कॉल मत करो मैसेज करो", "call pannadhinga message pannunga"),
    ],
)
def test_does_not_opt_out(text: str) -> None:
    found = understand(text)
    assert not found.stop, found


def test_a_message_that_is_only_stop_holds_nothing_unknown() -> None:
    assert not understand("STOP").unknown


@pytest.mark.parametrize(
    "text",
    [
        "I want to stop receiving messages, come tomorrow",
        "please don't send me another message, deliver tomorrow",
        "how do I stop receiving these messages",
        "don't send me a single message",
        "I no longer want to receive messages",
        "please opt me out and deliver tomorrow",
        "I cannot unsubscribe",
        "why can't I unsubscribe",
        "not interested unsubscribe",
        "no please unsubscribe",
        "unsubscribe kar do na",
        "mujhe unsubscribe karna hai",
        "mujhe aur message mat bhejna, kal shaam ko aana",
        "मुझे अनसब्सक्राइब करना है",
        "मुझे और मैसेज नहीं चाहिए, कल आ जाना",
        "எனக்கு மெசேஜ் வேண்டாம், நாளைக்கு வாங்க",
        "enakku message venam, naalaikku vaanga",
        "unsubscribe pannunga",
    ],
)
def test_a_wish_for_a_delivery_does_not_hide_the_opt_out(text: str) -> None:
    assert understand(text).stop


@pytest.mark.parametrize(
    "text",
    [
        "don't opt out",
        "do not opt me out",
        "I do NOT want to unsubscribe",
        "I never asked to unsubscribe",
        "don't unsubscribe me, come tomorrow",
        "I don't want to stop receiving messages",
        "don't stop messaging me",
        "do not remove my number",
        "why did I stop receiving messages",
        "unsubscribe mat karo",
        "mujhe unsubscribe nahi karna hai",
        "opt out nahi karna",
        "messages band mat karna, kal aana",
        "अनसब्सक्राइब मत करो",
        "अनसब्सक्राइब नहीं करना है",
        "unsubscribe வேண்டாம்",
        "unsubscribe பண்ணாதீங்க",
        "unsubscribe panna vendam",
        "unsubscribe pannadheenga",
        "மெசேஜ் நிறுத்தாதீங்க",
    ],
)
def test_who_wants_to_keep_our_messages_is_not_opted_out(text: str) -> None:
    heard = understand(text)
    assert not heard.stop
    assert not heard.maybe_stop


@pytest.mark.parametrize(
    "text",
    [
        "stop mat karo",
        "stop na karo",
        "don't want unsubscribe",
        "you never stop messaging me",
        "stop messaging mat karo",
        "unsubscribe mat karo kal shaam ko aana",
        "unsubscribe nahi ho raha",
    ],
)
def test_a_denial_that_can_mean_both_is_for_a_person(text: str) -> None:
    heard = understand(text)
    assert not heard.stop
    assert heard.maybe_stop
