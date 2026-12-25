"""What counts as an address, in five ways of writing, and what is left of the message.

Every address, name and number here is made up.
"""

import time
from typing import Any

import pytest

from app.core.rules import Slot
from app.language.address import Asked, Found, city_name, find_address
from app.language.two_places import which_is_unclear
from app.language.types import AddressParts, DayWords, Want
from app.language.understand import understand

TOMORROW = DayWords(offset=1)
ASKED: tuple[Asked | None, ...] = (None, "house", "landmark", "pincode", "all")


def shown(found: Found) -> dict[str, Any]:
    """The parts that were found. Their repr hides them, so failures print this instead."""
    parts = found.parts or AddressParts()
    fields = ("house", "landmark", "city", "pincode", "bad_pincode")
    return {name: value for name in fields if (value := getattr(parts, name))}


def check(text: str, asked: Asked | None = None, **expected: Any) -> str:
    """Compares all parts, so that one part never hides in another. Returns the rest."""
    found = find_address(text, asked=asked)
    assert shown(found) == expected, text
    assert (found.parts is None) == (not expected)
    return found.rest


@pytest.mark.parametrize(
    ("text", "pincode"),
    [
        *(
            ("411001", "411001"),
            ("560 001", "560001"),
            ("560-001", "560001"),
            (" 411001. ", "411001"),
        ),
        *(
            ("pincode 411001", "411001"),
            ("Pin: 411001", "411001"),
            ("pin code no 411001 h", "411001"),
        ),
        *(("411001 is my pincode", "411001"), ("pincode:411001", "411001")),
        *(("pin is 5600 01", "560001"), ("pin 5 6 0 0 0 1", "560001"), ("pincod 411001", "411001")),
        *(
            ("pin cod 411001", "411001"),
            ("zip 411001", "411001"),
            ("naya pin 411001 hai", "411001"),
        ),
        *(("पिनकोड ११०००१ है", "110001"), ("मेरा पिन 110001", "110001"), ("४११००१", "411001")),
        *(("பின்கோடு 600001", "600001"), ("600001 பின்கோடு", "600001"), ("௬௦௦ ௦௦௧", "600001")),
        *(("change pincode to 411001", "411001"), ("pincode change karo 411001", "411001")),
        # The last one is the correction.
        *(("pincode 560001 nahi, 560002 hai", "560002"), ("not 560001 but 560002", "560002")),
        *(
            ("560001 galat hai, 560002 sahi", "560002"),
            ("pincode galat tha, sahi 411001", "411001"),
        ),
        ("56\u200b0001", "560001"),
    ],
)
def test_pincode_alone(text: str, pincode: str) -> None:
    assert check(text, pincode=pincode) == ""


@pytest.mark.parametrize(
    "text",
    [
        *("9000000001", "+91 90000 00001", "90000-00001", "900 000 0001", "9000 000001"),
        *("call me on 90000 00001", "my number is 9000000001", "0 90000 00001"),
        *("otp 456123", "OTP is 456123", "456123 is my OTP", "ओटीपी 456123", "ஓடிபி 456123"),
        *("order number 123456", "order id 123456", "awb 1234567890", "AWB 123456", "AWB560001"),
        *("AB-560001", "560001AB", "ref no. 123456", "tracking 560001 kahan hai", "txn 123456"),
        *("Rs 560001", "₹560001", "560001 rupees", "account no 560001", "123456789012"),
        *("123", "1234", "12345", "56000", "011001", "5600011", "24-12-2026", "10-12 ke beech"),
        *("5 baje", "24/12", "560001 galat hai", "pincode 560001 galat hai", "pincode galat hai"),
        *("pincode sahi hai", "what is the pincode?", "pincode 6 digit ka hai", "pin?"),
    ],
)
def test_no_pincode(text: str) -> None:
    assert check(text) == text


@pytest.mark.parametrize(
    ("text", "asked"),
    [
        *(("pin 56000", None), ("pincode 5600011 hai", None), ("56000 is my pincode", None)),
        *(("pincode 011001", None), ("pinode is 41100", None), ("पिनकोड 11000", None)),
        *(("பின்கோடு 60000", None), ("56000", "pincode"), ("5600011", "pincode"), ("56000", "all")),
        *(("5600", "pincode"), ("011001", "pincode"), ("41100 hai", "pincode")),
    ],
)
def test_bad_pincode(text: str, asked: Asked | None) -> None:
    assert check(text, asked, bad_pincode=True) == ""


def test_bad_pincode_at_the_end_of_an_address() -> None:
    parts: dict[str, Any] = {"house": "Flat 12, MG Road", "city": "Pune", "bad_pincode": True}
    check("Flat 12, MG Road, Pune 41100", **parts)
    check("Flat 12, MG Road, Pune - 4110011", **parts)
    check("House 12345", house="House 12345")  # a house number, not a short pincode
    check("Flat 1204 560001", house="Flat 1204", pincode="560001")
    check("Flat 12 pincode 56000 galat, 560001 sahi", house="Flat 12", pincode="560001")


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("near SBI Bank", "SBI Bank"),
        ("Near the bus stop please", "bus stop"),
        ("nearby City Mall", "City Mall"),
        ("next to Shiv Mandir", "Shiv Mandir"),
        ("beside the old church", "old church"),
        ("opposite City Mall", "opposite City Mall"),
        ("opp. City Mall", "opp. City Mall"),
        ("opp City Mall", "opp City Mall"),
        ("behind Apollo Hospital", "behind Apollo Hospital"),
        ("in front of Metro Station", "in front of Metro Station"),
        ("landmark is City Mall", "City Mall"),
        ("Landmark: City Mall", "City Mall"),
        ("landmark:temple", "temple"),
        ("landmark - near City Mall gate no 2", "City Mall gate no 2"),
        ("landmark: temple opposite my house", "temple"),
        ("SBI Bank is the landmark", "SBI Bank"),
        ("add landmark City Mall", "City Mall"),
        ("landmark add karo City Mall", "City Mall"),
        ("landmark galat hai, sahi landmark City Mall hai", "City Mall"),
        ("SBI Bank ke paas", "SBI Bank"),
        ("sbi bank k pass", "sbi bank"),
        ("mera ghar SBI Bank ke paas hai", "SBI Bank"),
        ("mere ghar ke paas SBI Bank hai", "SBI Bank"),
        ("Shiv mandir ke samne", "Shiv mandir ke samne"),
        ("Shiv mandir ke peeche", "Shiv mandir ke peeche"),
        ("Friday Market ke paas", "Friday Market"),
        ("near Evening Bazaar", "Evening Bazaar"),
        ("Pune Station ke samne", "Pune Station ke samne"),
        ("शिव मंदिर के पास", "शिव मंदिर"),
        ("लैंडमार्क शिव मंदिर है", "शिव मंदिर"),
        ("स्कूल के पीछे", "स्कूल के पीछे"),
        ("स्टेशन के सामने", "स्टेशन के सामने"),
        ("घर के पास मंदिर है", "मंदिर"),
        ("பெரிய கோவில் அருகில்", "பெரிய கோவில்"),
        ("அம்மன் கோவில் பக்கத்தில்", "அம்மன் கோவில்"),
        ("பள்ளி எதிரில்", "பள்ளி எதிரில்"),
        ("periya kovil pakkathula", "periya kovil"),
        ("enga veedu periya kovil pakkathula iruku", "periya kovil"),
    ],
)
def test_landmark_by_its_cue(text: str, expected: str) -> None:
    rest = check(text, landmark=expected)
    assert rest in ("", "please")


@pytest.mark.parametrize(
    "text",
    [
        *("near 5 pm", "5 baje ke paas", "near my house", "I am near", "call me when you are near"),
        *("ghar ke paas", "mere paas cash nahi hai", "Ramesh ke paas chhod do", "behind schedule"),
        *("security ke paas chhod do", "padosi ke paas rakh do", "papa ke paas rakh do"),
        *("gate ke paas rakh do", "leave it near the door", "opposite side", "beside myself"),
        *(
            "I am near SBI Bank",
            "main bus stop ke paas hoon",
            "I will be at the bank near my office",
        ),
        *("landmark nahi hai", "landmark change karna hai", "my landmark is wrong", "landmark?"),
        *("landmark pata nahi", "landmark ke paas aa jao", "ghar ke samne gaadi khadi hai"),
        *("Is this near City Mall?", "kal bazaar band hai", "evening market ke baad aana"),
        *("शाम 5 बजे के पास", "दुकान के पास छोड़ दो", "பள்ளி அருகில் இருக்கிறேன்"),
    ],
)
def test_no_landmark(text: str) -> None:
    assert check(text) == text


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        *(("Flat 12", "Flat 12"), ("Flat 12, Rose Apartments", "Flat 12, Rose Apartments")),
        ("flat no.12,rose apts,sv road", "flat no.12, rose apts, sv road"),
        ("H.No. 12/4, Gali No 5, Gandhi Nagar", "H.No. 12/4, Gali No 5, Gandhi Nagar"),
        ("h no 12 gali no 3 nehru nagar", "h no 12 gali no 3 nehru nagar"),
        ("ghar no 12 gali no 3 shastri nagar", "ghar no 12 gali no 3 shastri nagar"),
        ("#12, 2nd Cross, 3rd Main, HSR Layout", "#12, 2nd Cross, 3rd Main, HSR Layout"),
        ("B-17 Sector 5", "B-17 Sector 5"),
        ("12/4 Lake Road", "12/4 Lake Road"),
        ("A-404, Green Heights, Baner Road", "A-404, Green Heights, Baner Road"),
        ("Plot No. 5, Dr. Ambedkar Road", "Plot No. 5, Dr. Ambedkar Road"),
        ("Shop no. 4, Main Market, Sector 14", "Shop no. 4, Main Market, Sector 14"),
        ("4th floor, Rose Apartments, Baner Road", "4th floor, Rose Apartments, Baner Road"),
        ("Flat 12\nRose Apartments\nMG Road", "Flat 12, Rose Apartments, MG Road"),
        ("Flat 12 Sunday Market Road", "Flat 12 Sunday Market Road"),
        ("my address is Flat 12, MG Road", "Flat 12, MG Road"),
        ("old address: Flat 12, MG Road. New address: Flat 14, SV Road", "Flat 14, SV Road"),
        ("Old address\nFlat 12, MG Road\nNew address\nFlat 14, SV Road", "Flat 14, SV Road"),
        ("mera address flat 12 rose apartments hai", "flat 12 rose apartments"),
        ("Please note: Flat 12, MG Road.", "Flat 12, MG Road"),
        ("delivery ke liye Flat 12, MG Road", "Flat 12, MG Road"),
        ("Falt 12, Rose Apartments", "Falt 12, Rose Apartments"),
        ("Flat 12 nahi, Flat 14 Rose Apartments", "Flat 14 Rose Apartments"),
        ("address Flat 12 nahi hai, Flat 14 hai", "Flat 14"),
        # "Galat" and "nahi" reject the unit before them, and only that one.
        *(("Flat 302 galat hai, Flat 304 sahi hai", "Flat 304"), ("Flat 302 nahi, 304", "304")),
        *(
            ("Flat 302 galat hai, 304 sahi hai", "304"),
            ("Flat 302 is wrong, 304 is correct", "304"),
        ),
        *(("फ्लैट 302 गलत है, 304 सही है", "304"), ("கதவு எண் 302 தவறு, 304 சரி", "304")),
        ("Flat 302 galat hai. Flat 304, MG Road", "Flat 304, MG Road"),
        ("old address Flat 12 MG Road, new address Flat 14 SV Road", "Flat 14 SV Road"),
        ("मकान नंबर १२/४, गली नंबर ३", "मकान नंबर 12/4, गली नंबर 3"),
        ("फ्लैट 5, नेहरू नगर", "फ्लैट 5, नेहरू नगर"),
        ("கதவு எண் 12, காந்தி தெரு", "கதவு எண் 12, காந்தி தெரு"),
        ("வீட்டு எண் 5/2, நேரு நகர்", "வீட்டு எண் 5/2, நேரு நகர்"),
        ("door no 12, gandhi theru", "door no 12, gandhi theru"),
        ("kathavu en 12, gandhi theru", "kathavu en 12, gandhi theru"),
    ],
)
def test_house_and_street(text: str, expected: str) -> None:
    assert check(text, house=expected) == ""


HOUSE = "Flat 302, Gali No 12, Shanti Nagar"
TAMIL_HOUSE = "கதவு எண் 302, காந்தி தெரு"


@pytest.mark.parametrize("between", [". ", ", ", "\n", ".\n", " - ", "! "])
@pytest.mark.parametrize(
    ("complaint", "house"),
    [
        *(("The address is wrong", HOUSE), ("Wrong address", HOUSE), ("It is not correct", HOUSE)),
        *(("my address is not correct", HOUSE), ("That is my old address", HOUSE)),
        *(("Address galat hai", HOUSE), ("address galat", HOUSE), ("galat address", HOUSE)),
        *(("address sahi nahi hai", HOUSE), ("ye purana address hai", HOUSE)),
        *(("purana address galat hai", HOUSE), ("address galat hai", "45B Lake Road")),
        *(("address galat hai", "House 45, Lake Road"), ("address galat hai", "Plot 7, Sector 9")),
        *(("address galat hai", "B-17, Lake Road"), ("address galat hai", "12, Lake Road")),
        *(("पता गलत है", "फ्लैट 302, गली नंबर 12"), ("यह पुराना पता है", "मकान नंबर 302, शांति नगर")),
        *(("पता सही नहीं है", "फ्लैट 302, गली नंबर 12"), ("முகவரி தவறு", TAMIL_HOUSE)),
        *(("இது பழைய முகவரி", TAMIL_HOUSE), ("முகவரி சரியில்லை", TAMIL_HOUSE)),
        *(("address thappu", "door no 302, gandhi theru"), ("idhu pazhaya address", HOUSE)),
    ],
)
def test_complaint_never_rejects_what_follows(complaint: str, house: str, between: str) -> None:
    """Without its door number the customer would confirm an address that nobody can find."""
    text = f"{complaint}{between}{house}"
    for asked in ("house", "all"):
        check(text, asked, house=house)
    rest = check(text, house=house)
    left = understand(rest)
    assert not any((left.day, left.slot, left.note, left.off_topic)), rest


def test_complaint_never_rejects_a_pincode_or_landmark_that_follows() -> None:
    check("pincode galat hai. 411001", pincode="411001")
    check("wrong pincode, 411001", pincode="411001")
    check("landmark galat hai. SBI Bank ke paas", landmark="SBI Bank")
    check("city galat hai. Pune, Flat 302", house="Flat 302", city="Pune")
    check("302 galat hai, 304 sahi hai", "house", house="304")
    check("302 nahi, 304", "house", house="304")
    assert check("Flat 14 pe bhejo, Flat 12 pe nahi", house="Flat 14") == "bhejo"


@pytest.mark.parametrize(
    "text",
    [
        *("Flat 302 galat hai", "old address Flat 12, MG Road", "302 nahi, 304"),
        *("Flat 12 me nahi hoon, 2 din baad aana", "Flat 12 me nahi hoon, 10 ko aana"),
        *("do not deliver to Flat 12, MG Road", "not Flat 12"),
    ],
)
def test_refused_unit_alone_is_no_address(text: str) -> None:
    assert check(text) == text


@pytest.mark.parametrize(
    "text",
    [
        *("house pe aao", "ghar par rahunga", "ghar aa jao", "2nd floor nahi hoon", "24th", "12"),
        *("door pe rakh do", "shop 5 baje band hoti hai", "flat 50% off do", "flat 50 off", "plot"),
        *("block my number", "my flat is on 2nd floor", "MG Road pe aao", "MG Road pe hoon"),
        *("main road se 5 min", "cross check kar lo", "sector 5 me hoon", "ghar 5 log hain"),
        *("give it to my neighbour in flat 14", "padosi ke flat 14 me de dena", "12/4 ko aana"),
        *("Flat 12 pe mat bhejo", "I never lived at Flat 12", "flat number galat hai", "AB12"),
        *("address same hai", "same address", "address sahi hai", "address change karna hai"),
        *("घर पर रहूंगा", "घर पर आओ", "மதியம் வீட்டில் இருப்பேன்", "வீட்டுக்கு வாங்க"),
        *("veetla irupen", "5 maniku vaanga", "kal 5 log aayenge", "2 din baad", "gate 2 pe aana"),
    ],
)
def test_no_house(text: str) -> None:
    assert check(text) == text


@pytest.mark.parametrize(
    ("spelling", "city"),
    [
        *(("Pune", "Pune"), ("bangalore", "Bengaluru"), ("BENGALURU", "Bengaluru")),
        *(("Bombay", "Mumbai"), ("Gurgaon", "Gurugram"), ("New Delhi", "New Delhi")),
        *(("Trichy", "Tiruchirappalli"), ("दिल्ली", "Delhi"), ("पुणे", "Pune"), ("मुंबई", "Mumbai")),
        *(("சென்னை", "Chennai"), ("சென்னையில்", "Chennai"), ("மதுரை", "Madurai")),
        *(("கோவை", "Coimbatore"), ("பெங்களூரு", "Bengaluru")),
    ],
)
def test_city(spelling: str, city: str) -> None:
    check(
        f"Flat 12, MG Road, {spelling} 411001",
        house="Flat 12, MG Road",
        city=city,
        pincode="411001",
    )
    check(f"near SBI Bank {spelling}", landmark="SBI Bank", city=city)
    check(f"{spelling}-411001", city=city, pincode="411001")


def test_city_only_as_a_city() -> None:
    """ "Delhi Gate" is a landmark, and "I am in Pune" says where somebody is, not lives."""
    check("Delhi Gate ke paas, Flat 9, Agra", house="Flat 9", landmark="Delhi Gate", city="Agra")
    check("Flat 9, Pune Road, Nashik", house="Flat 9, Pune Road", city="Nashik")
    check(
        "Flat 12, MG Road, Bangalore, Karnataka, India", house="Flat 12, MG Road", city="Bengaluru"
    )
    for text in ("Pune", "main Pune me hoon", "I am in Mumbai till Friday", "Mumbai se bahar hoon"):
        assert check(text) == text
    check("Pune", "all", city="Pune")


def test_city_name_compares_spellings() -> None:
    assert city_name("bangalore") == city_name("बेंगलुरु") == city_name(" Bengaluru ") == "Bengaluru"
    assert city_name("new  delhi") == "New Delhi"
    assert city_name("Rose Apartments") is None
    assert city_name("") is None


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        (
            "my address is Flat 12, Rose Apartments, 4th Cross, Indiranagar, near SBI Bank, "
            "Bangalore 560001",
            ("Flat 12, Rose Apartments, 4th Cross, Indiranagar", "SBI Bank", "Bengaluru", "560001"),
        ),
        (
            "FLAT 12 ROSE APARTMENTS SV ROAD NEAR SBI BANK MUMBAI 400054",
            ("FLAT 12 ROSE APARTMENTS SV ROAD", "SBI BANK", "Mumbai", "400054"),
        ),
        (
            "flat 12 rose appartments near sbi bnk pune 411001",
            ("flat 12 rose appartments", "sbi bnk", "Pune", "411001"),
        ),
        (
            "Flat 12 Rose Apartments SBI Bank ke paas Pune 411001",
            ("Flat 12 Rose Apartments", "SBI Bank", "Pune", "411001"),
        ),
        (
            "A-404, Baner Road, Pune 411045 landmark hai Reliance Mart ke samne",
            ("A-404, Baner Road", "Reliance Mart ke samne", "Pune", "411045"),
        ),
        (
            "Landmark City Mall. Pincode 411001. City Pune. House Flat 12",
            ("House Flat 12", "City Mall", "Pune", "411001"),
        ),
        (
            "makan no 7, ram gali, purani mandi ke paas, agra 282001",
            ("makan no 7, ram gali", "purani mandi", "Agra", "282001"),
        ),
        (
            "मेरा पता है मकान नंबर 12, गांधी नगर, शिव मंदिर के पास, दिल्ली 110001",
            ("मकान नंबर 12, गांधी नगर", "शिव मंदिर", "Delhi", "110001"),
        ),
        (
            "கதவு எண் 12, காந்தி தெரு, பெரிய கோவில் அருகில், சென்னை 600001",
            ("கதவு எண் 12, காந்தி தெரு", "பெரிய கோவில்", "Chennai", "600001"),
        ),
        (
            "door no 12 gandhi street, periya kovil pakkathula, chennai 600 001",
            ("door no 12 gandhi street", "periya kovil", "Chennai", "600001"),
        ),
    ],
)
def test_whole_address(text: str, expected: tuple[str, str, str, str]) -> None:
    house, landmark, city, pincode = expected
    assert check(text, house=house, landmark=landmark, city=city, pincode=pincode) == ""


def test_phone_number_never_becomes_a_part() -> None:
    parts: dict[str, Any] = {"house": "Flat 12, MG Road", "city": "Pune", "pincode": "411001"}
    assert check("Flat 12, MG Road, 90000 00001, Pune 411001", **parts) == "9000000001"
    check("Flat 12, MG Road, Pune 411001, phone 9000000001", **parts)
    check("411001 9000000001", pincode="411001")


# An answer to our own question


@pytest.mark.parametrize(
    "text",
    [
        *("SBI Bank", "City Mall", "Raj Cinema", "cricket ground", "bus stop", "school", "MG Road"),
        *("Anna Nagar", "Amma Unavagam", "Evening Bazaar", "Sunday Market", "Reliance Fresh"),
        *("gate no 2", "Metro pillar 45", "purana kuan", "SBI Bank opposite", "शिव मंदिर"),
        *("பெரிய கோவில்", "periya kovil"),
    ],
)
def test_bare_landmark(text: str) -> None:
    assert check(text, "landmark", landmark=text) == ""


@pytest.mark.parametrize(
    "text",
    [
        *("Flat 12", "14/2 second floor", "12/4", "24/12", "B-17", "A 404", "4th floor, B wing"),
        *("Sharma Niwas", "second floor", "Rose Apartments ka 3rd floor", "14", "मकान नंबर 12"),
        *("12, காந்தி தெரு", "மூன்றாவது மாடி"),
    ],
)
def test_bare_house(text: str) -> None:
    assert check(text, "house", house=text) == ""


def test_bare_answer_in_a_sentence() -> None:
    assert check("ji, SBI Bank hai", "landmark", landmark="SBI Bank") == "ji"
    assert check("there is a temple", "landmark", landmark="temple") == ""
    rest = check("SBI Bank, kal shaam bhejna", "landmark", landmark="SBI Bank")
    assert understand(rest).day == TOMORROW
    check("flat 12 hai", "house", house="flat 12")
    check("Flat 12, SBI Bank", "landmark", house="Flat 12", landmark="SBI Bank")
    check("near SBI Bank", "house", landmark="SBI Bank")
    check("pincode 411001", "landmark", pincode="411001")


@pytest.mark.parametrize("asked", ASKED)
@pytest.mark.parametrize(
    "text",
    [
        *("yes", "haan", "ok", "no", "nahi", "हाँ", "नहीं", "ஆம்", "இல்லை", "aama", "👍", "...", ""),
        *("kal", "kal shaam", "tomorrow evening", "sunday", "5 baje", "after 5 pm", "कल शाम"),
        *("நாளை மாலை", "naalai kaalai", "what?", "kya matlab?", "who are you", "why do you need it"),
        *("landmark kyun chahiye?", "cancel kar do", "cancel", "I don't want it", "return it"),
        *(
            "agent se baat karni hai",
            "talk to a person",
            "call me",
            "thanks",
            "thank you",
            "धन्यवाद",
        ),
        *("நன்றி", "stop", "STOP", "band karo", "stop messaging me", "idiot", "I don't know"),
        *("pata nahi", "पता नहीं", "தெரியாது", "theriyala", "nothing", "none", "kuch nahi hai"),
        *("mummy ko de dena", "leave with security", "cash dunga", "pay online", "bhej do"),
        *("suggest a good laptop", "best mobile batao", "cricket", "tell me a joke"),
        *("don't bother me", "pareshan mat karo", "தொந்தரவு செய்யாதீர்கள்", "useless"),
        *("later", "I will tell you later", "same address", "https://example.com/a", "asdf?"),
    ],
)
def test_never_an_address(text: str, asked: Asked | None) -> None:
    """These are answers about something else, whatever our last question was."""
    assert check(text, asked) == text


# What is left for the other rules


@pytest.mark.parametrize(
    ("text", "slot"),
    [
        (
            "Flat 12 Sunday Market Road near Evening Bazaar 411001, kal shaam bhejna",
            Slot.EVENING,
        ),
        ("Kal subah bhejna. Address: Flat 12, MG Road, Pune 411001", Slot.MORNING),
        ("kal shaam ko SBI Bank ke paas Flat 12 pe aana", Slot.EVENING),
        ("near Sunday Bazaar tomorrow evening please", Slot.EVENING),
        ("मकान नंबर 12, गांधी नगर, कानपुर 208001, कल सुबह भेजना", Slot.MORNING),
        ("வீட்டு எண் 5/2, நேரு நகர், சென்னை 600001 நாளை மாலை வாங்க", Slot.EVENING),
        ("naalai maalai flat 12, gandhi theru, chennai 600001 ku anuppunga", Slot.EVENING),
    ],
)
def test_rest_keeps_the_time_and_nothing_else(text: str, slot: Slot) -> None:
    found = find_address(text)
    left = understand(found.rest)
    assert found.parts is not None
    assert (left.day, left.slot) == (TOMORROW, slot)
    assert not any((left.no, left.want, left.unknown, left.off_topic, left.odd_note)), left


def test_rest_keeps_the_other_wishes() -> None:
    address = "Flat 12, MG Road, Pune 411001"
    assert understand(find_address(f"{address}, agent se baat karao").rest).want is Want.HUMAN
    assert (
        understand(find_address(f"{address} and I want to pay online").rest).want is Want.PAY_ONLINE
    )
    assert understand(find_address(f"{address}. Cancel the order").rest).want is Want.RETURN
    guard = understand(find_address(f"{address}, leave with security").rest)
    assert guard.note == "LEAVE WITH SECURITY"
    assert understand(find_address(f"yes, {address}").rest).yes
    assert understand(find_address(f"No, {address}").rest).no


@pytest.mark.parametrize(
    "text",
    [
        "pincode galat tha, sahi pincode 411001 hai",
        "address galat hai, sahi address Flat 12, MG Road, Pune 411001 hai",
        "address is wrong. Flat 12, MG Road, Pune 411001 is correct",
        "pincode 560001 nahi, 560002 hai",
        "Flat 14 hai, 12 nahi",
        "பின்கோடு தவறு. சரியான பின்கோடு 600002",
    ],
)
def test_talk_about_the_address_is_no_refusal(text: str) -> None:
    left = understand(find_address(text).rest)
    assert not any((left.no, left.want, left.unknown)), left


def test_stop_beats_an_address() -> None:
    text = "STOP. Flat 12, MG Road, Pune 411001"
    assert check(text) == text
    assert understand(text).stop


# Safety


def test_values_are_clean() -> None:
    check("Flat \x00{12},\u202e <MG>   Road, 411001", house="Flat 12, MG Road", pincode="411001")
    check("near   [SBI]\tBank!!", landmark="SBI Bank")


def test_too_long_is_no_part() -> None:
    street = "Road ".join(f"Rose{n} " for n in range(40))
    found = find_address(f"Flat 12 {street} Road, near SBI Bank, Pune 411001")
    assert found.parts is not None
    assert shown(found) == {"landmark": "SBI Bank", "city": "Pune", "pincode": "411001"}


def test_nothing_personal_in_the_repr() -> None:
    found = find_address("Flat 12, MG Road, near SBI Bank, Pune 411001, kal bhejna")
    for secret in ("Flat", "MG Road", "SBI", "Pune", "411001", "kal"):
        assert secret not in repr(found)


@pytest.mark.parametrize("asked", ASKED)
@pytest.mark.parametrize(
    "piece",
    [
        *(
            "1",
            "1 ",
            "1-",
            "12/",
            "5 6 0 0 0 1 ",
            "560001 ",
            "560001 nahi ",
            "90000 ",
            "otp no is ",
        ),
        *(
            "near ",
            "near near SBI ",
            "ke paas ",
            "SBI ke paas ",
            "landmark is ",
            "Flat ",
            "flat no ",
        ),
        *(
            ", 1",
            "12, ",
            "rose, ",
            "MG road ",
            "road, ",
            "A ",
            "a",
            "New Delhi, ",
            "சென்னை ",
            "கோவில் ",
            "evening bazaar ",
        ),
        *("pincode is ", "old address ", "not ", ",", ".", ":", "a:", "\n", "<", "🚚", "ka ke ki "),
    ],
)
def test_long_message_stays_fast(piece: str, asked: Asked | None) -> None:
    text = (piece * 2000)[:2000]
    started = time.process_time()
    find_address(text, asked=asked)
    assert time.process_time() - started < 1


@pytest.mark.parametrize(
    "text",
    [
        "14 Lotus Enclave near SBI Bank Pune 411045 is my old address",
        "I don't live at 14 Lotus Enclave Pune 411045 anymore",
        "I moved from 14 Lotus Enclave Mumbai to 22 Rose Villa Pune 411045",
        "22 Rose Villa Pune 411045, not 14 Lotus Enclave Mumbai 400001",
        "14 Lotus Enclave Mumbai 400001 galat hai, 22 Rose Villa Pune 411045 sahi hai",
        "14 Lotus Enclave 411045 pe mat bhejna",
        "do not go to flat 12, come to flat 14",
        "मकान नंबर 14, नेहरू नगर, पुणे 411045 मेरा पुराना पता है",
        "கதவு எண் 14, நேரு தெரு, சென்னை 600001 என் பழைய முகவரி",
        "door no 14 nehru theru chennai 600001 ku anuppa vendam",
    ],
)
def test_an_address_that_may_be_the_wrong_one_is_not_taken(text: str) -> None:
    found = find_address(text)
    assert found.parts is None
    assert found.rest == text


def test_we_ask_when_nothing_says_which_address() -> None:
    assert find_address("22 Rose Villa Pune 411045, 14 Lotus Enclave Mumbai 400001").unclear
    assert find_address("Flat 12, MG Road, Pune 411045 or 411046").unclear
    assert not find_address("kal shaam ko aana").unclear


@pytest.mark.parametrize("piece", ["not 12 MG Road ", "old address ", "from 12 to ", "flat 12 "])
def test_the_check_for_two_addresses_stays_fast(piece: str) -> None:
    text = (piece * 1000)[:4000]
    started = time.perf_counter()
    which_is_unclear(text, text, pincodes=1, cities=1)
    assert time.perf_counter() - started < 0.5


@pytest.mark.parametrize(
    ("text", "house"),
    [
        ("Flat 12, New Shanti Nagar, Pune 411045", "Flat 12, New Shanti Nagar"),
        ("12 New Shanti Nagar Pune 411045", "12 New Shanti Nagar"),
        ("flat 12, new shanti nagar, pune 411045", "flat 12, new shanti nagar"),
        ("my new address is 12 New Colony Road Pune 411045", "12 New Colony Road"),
        ("new house 14 MG Road Pune 411045", "house 14 MG Road"),
        ("mera new Shanti Nagar 12 Pune 411045", "Shanti Nagar 12"),
        ("new 14 MG Road Pune 411045", "14 MG Road"),
        ("12 MG Road, Pune new pincode 411045", "12 MG Road"),
    ],
)
def test_new_stays_only_in_the_name_of_a_place(text: str, house: str) -> None:
    check(text, house=house, city="Pune", pincode="411045")


def test_a_word_for_new_never_ends_a_house() -> None:
    check("12 MG Road new pincode 411045", house="12 MG Road", pincode="411045")


@pytest.mark.parametrize("but", ["lekin", "but", "magar", "par"])
def test_an_office_and_another_address_are_never_joined(but: str) -> None:
    text = f"mera office 22 Rose Villa Pune 411045 me hai {but} 14 Lotus Enclave Mumbai 400001"
    assert find_address(text).unclear


def test_a_corrected_pincode_does_not_look_like_a_second_address() -> None:
    house = "Flat 302, Gali No 12"
    check(f"{house}, Pune 411045 nahi, 411046", house=house, city="Pune", pincode="411046")
