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
        *("स्टॉप कल शाम", "ஸ்டாப் நாளை மாலை"),
    ],
)
def test_our_keyword_with_more_behind_it_is_for_a_person(text: str) -> None:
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
    ],
)
def test_does_not_opt_out(text: str) -> None:
    found = understand(text)
    assert not found.stop, found


def test_a_message_that_is_only_stop_holds_nothing_unknown() -> None:
    assert not understand("STOP").unknown
