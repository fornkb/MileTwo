"""Staff lists show the wish and never who or where."""

import pytest

from app.language.display import safe_ai_text, safe_display
from app.language.ordinary import ORDINARY
from app.language.reader import read


@pytest.mark.parametrize(
    ("text", "shown"),
    [
        ("kal shaam ko aana", "kal shaam ko aana"),
        ("haan ji, 5 baje shaam", "haan ji, 5 baje shaam"),
        ("कल शाम को आइए", "कल शाम को आइए"),
        ("நாளை மாலை வாங்க", "நாளை மாலை வாங்க"),
        ("kal shaam Sharma ji ke ghar, 9000000001", "kal shaam [hidden] ji ke ghar, [hidden]"),
        ("Ramesh Kumar Gupta", "[hidden]"),
        ("Mangal Pandey", "[hidden]"),
        ("mangal ko shaam", "mangal ko shaam"),
        ("write to a.b@example.com tomorrow", "write to [hidden] tomorrow"),
        ("https://example.com/kal/shaam", "[hidden]"),
        ("example.com", "[hidden]"),
        ("98 76 54 32 10", "[hidden]"),
        ("560001", "[hidden]"),
        ("९८७६५४३२१०", "[hidden]"),
        ("", ""),
    ],
)
def test_safe_display(text: str, shown: str) -> None:
    assert safe_display(text) == shown


def test_a_house_number_is_hidden() -> None:
    assert "12" not in safe_display("flat 12, Gandhi road, kal shaam")
    assert "7" not in safe_display("24/7 Gandhi road")


def test_length_is_limited() -> None:
    assert len(safe_display("kal shaam " * 100)) <= 300


@pytest.mark.parametrize(
    "text",
    [
        "The box was damaged so I refused it",
        "I already paid online, why do you ask for cash?",
        "Your delivery boy was rude and left without ringing the bell",
        "Hello, one moment please. I am checking this for you.",
        "Paise ka intezaam nahi hua, do din baad bhej do",
        "मेरा सामान कब आएगा? बहुत देर हो गई",
        "நான் வீட்டில் இருந்தேன், யாரும் அழைக்கவில்லை",
    ],
)
def test_an_operator_can_read_ordinary_sentences(text: str) -> None:
    assert safe_display(text) == text


@pytest.mark.parametrize(
    ("text", "shown"),
    [
        (
            "My name is Asha Verma, House 14, Green Park, near Hanuman Mandir, Pune 411001",
            "My name is [hidden], House [hidden], [hidden], near [hidden], [hidden]",
        ),
        (
            "I refused it, give it to Ramesh at the shop",
            "I refused it, give it to [hidden] at the shop",
        ),
        ("मेरा नाम आशा वर्मा है", "मेरा नाम [hidden] है"),
        ("என் பெயர் மணி", "என் பெயர் [hidden]"),
        ("My name is Mangal, come on Sunday", "My name is [hidden], come on Sunday"),
        ("mera naam Som hai", "mera naam [hidden] hai"),
        ("Diya ko de do", "[hidden] ko de do"),
        ("call Kalai before coming", "call [hidden] before coming"),
        ("Mani will be at home", "[hidden] will be at home"),
        ("give it to Mangal", "give it to [hidden]"),
        ("Bina will take it", "[hidden] will take it"),
        ("flat 14 tomorrow", "flat [hidden] tomorrow"),
        ("ghar 14 kal shaam", "ghar [hidden] kal shaam"),
        ("the box number 12", "the box number [hidden]"),
        ("the box was damaged, call 98765 43210", "the box was damaged, call [hidden]"),
        ("you useless people", "you [hidden] people"),
    ],
)
def test_who_and_where_stay_hidden_between_ordinary_words(text: str, shown: str) -> None:
    assert safe_display(text) == shown


@pytest.mark.parametrize(
    "text",
    ["usne parcel nahi diya", "at 5 mani", "kalai 10 mani", "mangal ko shaam", "mangal", "5 shaam"],
)
def test_the_same_words_stay_where_they_are_no_name(text: str) -> None:
    assert safe_display(text) == text


def test_the_text_for_a_model_is_covered_like_the_message() -> None:
    masked = "can babloo collect it from the office, call [PHONE] or [NAME]"
    assert safe_ai_text(masked) == "can [hidden] collect it from the office, call [PHONE] or [NAME]"


def test_no_name_or_place_is_an_ordinary_word() -> None:
    """Whoever adds a word looks here first. All of these are also something else in India."""
    names = """
    aana aarti aasha aman amar anand anita arjun asha baby bala bharat bindu chand chanda deep
    deepa devi dilip dolly geeta gopal grace happy hari hema honey hope indira jaya jyoti kala
    kamal karan khushi kiran komal kumar lakshmi lal lata lucky mala mani manju maya mili mina
    mohan moti naya neha nisha pinky pooja prem prince puri raj raja rajan ram rani ravi rekha
    rosy roshni rose sagar sandhya santosh sapna saroj seema shanti sharma sheela shyam sita
    soni sundar suman sunil sunny suraj swati tara uma umeed usha varsha verma vijay vimal agra
    chennai colony delhi gandhi garden gate green gurgaon hospital kolkata lake lane market
    mandir mumbai nagar nehru new noida park pune road rampur salem school station street surat
    temple thane tower town vihar आशा मणि सोनी राज लाल दिल्ली पुणे மணி செல்வம் ராஜா மதுரை சென்னை
    """
    found = {token.word for token in read(names).tokens} & ORDINARY
    assert not found - {"new"}, "names and places do not belong into the list"
