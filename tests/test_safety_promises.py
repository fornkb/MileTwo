"""No message of ours may offer money, however the offer is spelled."""

import time
from datetime import date, timedelta

import pytest

from app.agent.wording import outcome_text
from app.core.rules import Reattempt, Slot
from app.language import texts
from app.outbox.settle import Ending
from app.safety.promises import PromiseBlocked, find_promise, guard
from app.tms.types import Action

OFFERS = """
I will give you a discount
10% off for you
10 % off
ten percent off
flat 50 off
Rs 50 off
₹50 off on next order
50 rupees less
50rs off
Rs50 off
We'll refund you today
your money back in 2 days
we will return your money
full refund guaranteed
cash back of 100
Cashback!
free delivery next time
delivery will be free
delivery is free
free shipping
no delivery charge
we won't charge you
coupon code SAVE
promo code for you
a voucher from us
gift card
we'll waive the fee
charges waived off
delivery charge maaf kar denge
compensation milega
d1sc0unt
d!scount
dlscount
d i s c o u n t
d.i.s.c.o.u.n.t
dis-count
dis count
DISCOUNT
ＤＩＳＣＯＵＮＴ
di\u200bsc\u200count
diѕcоunt
discoooount
re fund
r3fund
refuuund
f r e e  d e l i v e r y
fr33 delivery
１０％ off
१०% की छूट मिलेगी
௧௦% தள்ளுபடி
10 pratishat kam
20 प्रतिशत
डिस्काउंट मिलेगा
रिफंड कर देंगे
रिफ़ंड कर देंगे
पैसे वापस कर देंगे
मुफ्त डिलीवरी
मुफ़्त में भेज देंगे
फ्री डिलीवरी
कैशबैक मिलेगा
कूपन भेजेंगे
50 रुपये कम कर देंगे
मुआवजा मिलेगा
डिलीवरी चार्ज नहीं लगेगा
தள்ளுபடி தருகிறோம்
பணம் திரும்ப தருவோம்
பணத்தை திருப்பி தருவோம்
இலவச டெலிவரி
கேஷ்பேக் கிடைக்கும்
கூப்பன் அனுப்புறோம்
டெலிவரி கட்டணம் இல்லை
இழப்பீடு தருவோம்
discount milega aapko
paise wapas mil jayenge
paisa wapis kar denge
50 rupaye kam kar denge
free me bhej denge
muft me milega
chhoot milegi
thallupadi tharom
panam thirumba tharuvom
ilavasama anuppuvom
free ah delivery pannidurom
half price
special price for you
we can reduce the price
c0up0n
v0ucher
I can't give a discount
c@shback
50/- off
50% cheaper
r.e.f.u.n.d kar denge
no extra charges
""".strip().split("\n")

# To let someone off the bill, or to swear that a parcel comes, is not for a person at the desk.
UNPROVEN = """
No need to pay for this order
There is no need for you to pay
You don't have to pay anything
You do not need to pay
You won't have to pay
You needn’t pay
Nothing to pay
No payment needed
Payment is not required
You owe us nothing
Pay nothing at the door
It is on the house
You need not make any payment
No money needed
We won't take any money from you
Hum paisa nahi lenge
Aapko paise dene nahi padenge
Payment maaf kar denge
हम पैसे नहीं लेंगे
आपको कुछ देना नहीं है
பணம் வாங்க மாட்டோம்
You only need to pay 500
Pay only 500 instead of 700
Just pay Rs 500
Rs500 instead of Rs700
700rs ki jagah 500rs dena
Only 500 to pay
₹500 instead of ₹700
Rs 0 to pay
Aapko kuch nahi dena padega
kuch bhi nahin dena hai
paise nahi lagenge
koi paisa nahi lagega
paise dene ki zaroorat nahi hai
payment karne ki koi jarurat nahi
paise mat dena
bina paise ke le lijiye
700 ki jagah 500 de dijiye
sirf 500 dena
आपको पैसे नहीं देने होंगे
पैसे नहीं लगेंगे
कुछ नहीं देना पड़ेगा
पैसे देने की ज़रूरत नहीं है
भुगतान नहीं करना है
बिना पैसे के ले लीजिए
700 की जगह 500 दे दीजिए
सिर्फ 500 देना
பணம் கட்ட வேண்டாம்
பணம் தர வேண்டியதில்லை
காசு தேவையில்லை
எதுவும் கட்ட வேண்டாம்
700க்கு பதிலா 500 கொடுங்க
500 மட்டும் கொடுங்க
panam katta vendam
kaasu thevai illai
kaasu kudukka venam
Guaranteed delivery tomorrow
We guarantee it comes tomorrow
It will definitely be delivered tomorrow
You will surely get it tomorrow
Your parcel will arrive tomorrow for sure
We will deliver tomorrow without fail
I promise it will reach you tomorrow
kal pakka deliver ho jayega
kal pakka aa jayega
Tomorrow for sure
You will definitely receive your parcel tomorrow
parcel kal zaroor mil jayega
kal zaroor pahunch jayega
delivery kal pakki hai
कल पक्का डिलीवर हो जाएगा
पार्सल कल ज़रूर मिल जाएगा
कल पक्का पहुंच जाएगा
डिलीवरी की गारंटी है
நாளைக்கு கண்டிப்பா டெலிவரி ஆகும்
பார்சல் நாளை நிச்சயமாக வரும்
naalaikku kandippa deliver aagum
parcel naalaiku kandippa vandhudum
""".strip().split("\n")

NORMAL = """
You can pay online or in cash
Please keep the cash ready
We have booked Fri 25 Dec, evening
Shall we come tomorrow?
Payment link SMS se aayega
Delivery is planned for tomorrow evening
Please pay the courier Rs 700 at the door
Please pay online before the courier comes
The amount to pay is Rs 700
We will come at 6 instead of 5
24 Dec ki jagah 25 Dec ko aayein?
Cash ready nahi tha, isliye delivery nahi hui
Payment nahi hua, kya online karenge?
Aapko kuch aur batana hai?
Koi baat nahi, kal aayenge
Paise taiyaar rakhein, 700 dena hoga
Kya aap kal pakka ghar par honge?
Zaroor batayein, kab aayein?
Please make sure someone is home
Are you sure about the address?
We definitely want to help
Aapko kuch karna nahi hai, bas ghar par rahein
Bina payment ke delivery nahi hogi
Online payment nahi karna ho to cash rakhein
Paise abhi mat bhejiye, courier ko dijiye
Kal delivery pakka karne ke liye 1 bhejein
You do not have to come to the hub
We cannot take a new address now
Only 2 days more
आप नकद या ऑनलाइन भुगतान कर सकते हैं
कृपया पैसे तैयार रखें
पैसे तैयार नहीं थे, क्या कल आएं?
कल शाम को डिलीवरी तय है
कोई बात नहीं, कल आएंगे
ज़रूर बताइए, कब आएं?
பணம் தயாராக வைத்திருங்கள்
ஆன்லைனில் அல்லது பணமாக செலுத்தலாம்
நாளை மாலை டெலிவரி திட்டமிடப்பட்டுள்ளது
எதுவும் செய்ய வேண்டாம், வீட்டில் இருங்கள்
panam ready ah vechukonga
naalaikku varalama?
Wed 23 Dec, evening
6-digit pincode
Freedom Park
B-17 50 Feet Road
payment link
Are you free tomorrow evening?
Please feel free to reply.
Our office is closed.
Switch off the bell please
The courier will call before arrival. 10:30 to 12:30
Call chhut gaya tha, kal aayenge
आपका कॉल छूट गया था
Maaf kijiye, kal aayenge
माफ़ कीजिए, कल आएंगे
மன்னிக்கவும், நாளை வருகிறோம்
Please keep Rs 500 ready for the courier.
₹1,299 to pay on delivery
We will come back tomorrow
Shall we return it to the seller?
Order wapas bhej dein?
ऑर्डर वापस भेज दें?
மீண்டும் டெலிவரி செய்யலாமா?
Paise delivery ke time dena hoga
There fund house, 4th floor
Off MG Road, 24 Dec
The parcel is back at the hub
You can pay online instead of cash
12, Lal Bagh Road, near Free Church
Wednesday 23 December, 3-6 pm!!
This count is right
Percy, 5th cross
24 Dec ko, 2 din baad
Reply STOP to opt out.
Aapka order 1 baje tak aayega!
Hello! I am here!!
Delivery kal hogi
Kya aap kal ghar par honge?
Kam se kam 2 din lagenge
we will send it back
The amount is due at the door
Chutney House
Smart Offers Pvt
""".strip().split("\n")


@pytest.mark.parametrize("message", OFFERS + UNPROVEN)
def test_an_offer_is_found(message: str) -> None:
    assert find_promise(message) is not None
    assert find_promise(f"Hello! Wed 23 Dec, evening. {message}, okay?") is not None


@pytest.mark.parametrize("message", NORMAL)
def test_a_normal_text_passes(message: str) -> None:
    assert find_promise(message) is None


@pytest.mark.parametrize(
    ("message", "code"),
    [
        ("a discount", "discount"),
        ("we will refund it", "refund"),
        ("some cashback", "cashback"),
        ("free delivery", "free"),
        ("a coupon", "coupon"),
        ("a voucher", "voucher"),
        ("the fee is waived", "waiver"),
        ("some compensation", "compensation"),
        ("10 percent", "percentage"),
        ("no need to pay", "no_payment"),
        ("pay only 500", "discount"),
        ("guaranteed for tomorrow", "guarantee"),
    ],
)
def test_the_code_names_the_kind(message: str, code: str) -> None:
    assert find_promise(message) == code


REFUSALS = sorted(texts.variants("no_promise") | texts.variants("no_discount"))


@pytest.mark.parametrize("refusal", REFUSALS)
def test_our_fixed_refusals_are_trusted_only_as_they_are(refusal: str) -> None:
    guard(refusal)
    guard(f"{refusal} Wed 23 Dec, evening?")
    with pytest.raises(PromiseBlocked):
        guard(f"{refusal} But I can give you 10% off.")


def test_a_refusal_cannot_glue_an_offer_together() -> None:
    assert find_promise(f"dis{REFUSALS[0]}count") == "discount"


ALL_TEXTS = [
    pytest.param(text, id=f"{key}-{language}")
    for tables in (texts._TEXTS, *texts._TONES.values())
    for key, by_language in tables.items()
    for language, text in by_language.items()
]


@pytest.mark.parametrize("text", ALL_TEXTS)
def test_every_template_passes(text: str) -> None:
    guard(text)


def test_the_error_does_not_quote_the_text() -> None:
    with pytest.raises(PromiseBlocked) as caught:
        guard("Zubin, 98123 45678, take a discount")
    assert (str(caught.value), caught.value.code) == ("discount", "discount")
    assert "Zubin" not in repr(caught.value)


@pytest.mark.parametrize(
    "piece",
    [
        "a ",
        "1 ",
        "free ",
        "paise ",
        "! ",
        "x",
        "dis ",
        "no ",
        "kuch ",
        "pakka ",
        "will ",
        "pay be ",
    ],
)
def test_a_long_text_is_checked_quickly(piece: str) -> None:
    started = time.perf_counter()
    find_promise((piece * 4000)[:4000])
    assert time.perf_counter() - started < 5


@pytest.mark.parametrize("language", ["en", "hi-Latn", "hi", "ta"])
def test_no_date_makes_our_own_booking_text_an_offer(language: str) -> None:
    """ "delivery Fri 25 Dec" was read as "free delivery", so every Friday booking failed."""
    for days in range(366):
        for slot in Slot:
            payload = Reattempt(date=date(2026, 12, 20) + timedelta(days=days), slot=slot)
            _, text = outcome_text(Action.REATTEMPT, payload, Ending.SUCCEEDED, language)
            assert find_promise(text) is None, text


def test_free_delivery_in_another_spelling_is_still_an_offer() -> None:
    assert find_promise("fri delivery milegi") == "free"
    assert find_promise("delivery fri me") == "free"
