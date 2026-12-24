"""No message of ours may offer money, however the offer is spelled."""

import time

import pytest

from app.language import texts
from app.safety.promises import PromiseBlocked, find_promise, guard

OFFERS = """
I will give you a discount
10% off for you
10 % off
ten percent off
flat 50 off
Rs 50 off
₹50 off on next order
50 rupees less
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

NORMAL = """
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


@pytest.mark.parametrize("message", OFFERS)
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


@pytest.mark.parametrize("piece", ["a ", "1 ", "free ", "paise ", "! ", "x", "dis "])
def test_a_long_text_is_checked_quickly(piece: str) -> None:
    started = time.perf_counter()
    find_promise((piece * 4000)[:4000])
    assert time.perf_counter() - started < 5
