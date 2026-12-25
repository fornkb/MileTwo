"""No message of ours may offer money, waive a payment or swear that a parcel will come.

The same check holds for templates and for people at the desk.

The finished text is checked, after every value was filled in, so a brand name or an operator's
remark cannot carry an offer past it. The text is first brought to one plain spelling. Then each
word, and each group of pieces that together make one word ("dis count"), is compared with a list,
and a few patterns look for words that make an offer only together: an amount and "off", a payment
and "no need", "pakka" and "deliver ho jayega".

Only our own fixed refusals may name what they refuse. A person who types "I can't give a
discount" is stopped too, because no rule here can tell every refusal from an offer.
"""

import re
import unicodedata
from collections.abc import Sequence
from functools import cache
from itertools import product
from typing import Final

from app.language.normalize import normalize
from app.language.texts import variants

_REFUSALS: Final = ("no_promise", "no_discount")
_LONGEST_QUOTE: Final = 4


class PromiseBlocked(Exception):
    """The text was not sent. `code` names the kind of promise and never quotes the text."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def guard(text: str) -> None:
    """Raise PromiseBlocked for an offer. Our own fixed refusals may name what they refuse."""
    code = find_promise(text)
    if code is not None:
        raise PromiseBlocked(code)


def find_promise(text: str) -> str | None:
    """A short code for the first forbidden offer in the finished text, else None."""
    for refusal in _fixed_refusals():
        text = text.replace(refusal, "\n")
    # "1" and "!" can stand for i or for l. Most texts have neither, so they are read once.
    readings = {tuple(_tokens(text, one, bang)) for one, bang in product("il", repeat=2)}
    for spelled in sorted(readings):
        code = _in_words(spelled) or _in_patterns(" ".join(spelled))
        if code is not None:
            return code
    return None


def promised_words(text: str) -> str | None:
    """The shortest run of words that alone is an offer, to show it to the person who wrote it."""
    words = text.split()
    for size in range(1, _LONGEST_QUOTE + 1):
        for start in range(len(words) - size + 1):
            some = " ".join(words[start : start + size])
            if find_promise(some) is not None:
                return some.strip(".,!?;:")
    return None


@cache
def _fixed_refusals() -> tuple[str, ...]:
    texts = {text for key in _REFUSALS for text in variants(key)}
    return tuple(sorted(texts, key=len, reverse=True))  # one may be the start of another


# --- One plain spelling

_MARKS = "\u0900-\u0903\u093a-\u094f\u0951-\u0957\u0962\u0963\u0b82\u0bbe-\u0bcd\u0bd7"
# Cyrillic and Greek letters that look like Latin ones.
_TWINS = str.maketrans("авекмнорстухіїјѕԁɡһԛԝӏαβεικνορτυχωϲ", "abekmhopctyxiijsdghqwlabeiknoptuxwc")
_SYMBOLS = str.maketrans({"@": "a", "$": "s", "0": "o", "3": "e", "4": "a", "5": "s", "7": "t"})
_NUKTA = str.maketrans({"\u093c": None, "\u0901": "\u0902"})
_TOKEN = re.compile(rf"\d+(?:[.,]\d+)*(?![^\W\d_]|[@$!|])|(?:[^\W_]|[{_MARKS}@$!|])+|[%₹]")
_LOOKS_LATIN = re.compile(r"[a-z]")
# "Rs500", "500rs", "500க்கு": the amount must stay a number of its own.
_GLUED_SUM = re.compile(
    r"(?<=\brs)(?=\d)|(?<=\binr)(?=\d)|"
    rf"(?<=\d)(?=(?:rs|inr|rupees?|rupa(?:y|iy)[ae]|k?ku|रुपये|रुपए|रु|ரூபாய்|ரூ|க்கு)(?![\w{_MARKS}]))"
)


def _tokens(text: str, one: str, bang: str) -> list[str]:
    plain = unicodedata.normalize("NFKC", text).replace("٪", "%")
    digits = "".join(str(unicodedata.digit(char, char)) for char in plain)
    marked = "".join(char for char in digits if not _is_stroke(char))
    folded = normalize(marked).casefold().translate(_NUKTA).translate(_TWINS)
    bare = "".join(_without_accent(char) for char in folded)
    apart = _GLUED_SUM.sub(" ", bare)
    return [_letters(found, one, bang) for found in _TOKEN.findall(apart)]


def _is_stroke(char: str) -> bool:
    """A line or dot drawn over a letter. The vowel signs of Hindi and Tamil are not."""
    return unicodedata.category(char) in ("Mn", "Me") and not re.match(f"[{_MARKS}]", char)


def _without_accent(char: str) -> str:
    return unicodedata.normalize("NFD", char)[0] if "\u00c0" <= char <= "\u024f" else char


def _letters(token: str, one: str, bang: str) -> str:
    """ "d1sc0unt" becomes a word. A plain number and a "Hello!" stay what they are."""
    word = token.rstrip("!|")
    if not _LOOKS_LATIN.search(word):
        return word or token
    word = word.translate(_SYMBOLS).replace("1", one).replace("!", bang).replace("|", bang)
    return re.sub(r"(.)\1{2,}", r"\1\1", word)


# --- Words that are an offer by themselves. Longer forms ("discounted") count too

_WORDS: Final = {
    "discount": "discount diskount discnt dscount concession rebate thallupadi tallupadi "
    "thallubadi chhoot halfprice डिस्काउंट डिस्कॉउंट रियायत தள்ளுபடி டிஸ்கவுண்ட் டிஸ்கவுன்ட் டிஸ்கௌண்ட்",
    "refund": "refund refnd rifund moneyback paisawapas paisewapas paisavapas paisevapas "
    "reimburs storecredit walletcredit रिफंड रीफंड ரீஃபண்ட் ரிஃபண்ட் ரீபண்ட் ரிபண்ட்",
    "cashback": "cashback cashbak kashback कैशबैक கேஷ்பேக்",
    "free": "freedelivery freeshipping freegift freeofcost freeofcharge freecharge complimentary "
    "ilavasam ilavasama मुफ्त फ्रीडिलीवरी இலவச ஃப்ரீடெலிவரி பிரீடெலிவரி",
    "coupon": "coupon kupon promocode vouchercode giftcard कूपन கூப்பன்",
    "voucher": "voucher vouchar वाउचर வவுச்சர்",
    "waiver": "waiver waived waiving",
    "compensation": "compensat muaavza muavza muawza muaavja muavja harjana goodwill मुआवज हर्जान "
    "இழப்பீடு நஷ்டஈடு izhappeedu ilappeedu",
    "percentage": "percent percentage pratishat प्रतिशत फीसदी फीसद சதவீத சதவிகித sathaveetham "
    "sadhaveedham",
    "guarantee": "guarantee guarante garantee garanti guarentee gaurantee गारंटी गारन्टी கேரண்டி "
    "கியாரண்டி உத்தரவாத",
}
# Too short or too common inside other words, so only the whole word counts.
_WHOLE_WORDS: Final = {"free": "muft mufat", "waiver": "waive waives", "percentage": "% pct"}
_LONGEST: Final = 16


def _plain(word: str) -> str:
    """No doubled letters, and no difference between l and i."""
    return re.sub(r"(.)\1+", r"\1", word.replace("l", "i"))


_LISTED: Final = {_plain(word): code for code, words in _WORDS.items() for word in words.split()}
_LISTED_WHOLE: Final = {
    _plain(word): code for code, words in _WHOLE_WORDS.items() for word in words.split()
}


def _in_words(tokens: Sequence[str]) -> str | None:
    plain = [_plain(token) for token in tokens]
    for word in plain:
        if word in _LISTED_WHOLE:
            return _LISTED_WHOLE[word]
        for listed, code in _LISTED.items():
            if listed in word:
                return code
    return _in_pieces(tokens)


def _in_pieces(tokens: Sequence[str]) -> str | None:
    """ "dis count", "d i s c o u n t": neighbours that together are exactly one listed word."""
    for first in range(len(tokens)):
        together = ""
        for token in tokens[first:]:
            together += _letters_of_piece(token)
            if len(together) > _LONGEST:
                break
            code = _LISTED.get(_plain(together))
            if code is not None:
                return code
    return None


def _letters_of_piece(token: str) -> str:
    return token.translate(_SYMBOLS).replace("1", "i").replace("!", "i").replace("|", "i")


# --- Offers that need more than one word

_NUMBER = r"\d+(?:[.,]\d+)*"
_MONEY = r"(?:rs|inr|₹|rupees?|rupa(?:y|iy)[ae]|rupya|रुपये|रुपए|रुपय|रु|ரூபாய்|ரூ|roobai|rubai)"
_AMOUNT = rf"(?:{_MONEY} {_NUMBER}|{_NUMBER} {_MONEY}|{_NUMBER})"
_CASH = (
    r"(?:money|cash|amount|payment|paisa|paise|paisey|pesa|rakam|panam|panatha|panathai|kaasu|"
    r"पैसा|पैसे|रकम|राशि|பணம்|பணத்தை|காசு)"
)
_BACK = (
    r"(?:back|return|returned|wapas|vapas|wapis|vapis|waapas|lauta\w*|refunded|credited|"
    r"वापस|वापिस|लौटा\S*|திரும்ப|திருப்பி|thirumba|thiruppi|thirupi)"
)
_CHARGE = r"(?:charges?|fees?|cost|shulk|kattanam|चार्ज|शुल्क|फीस|கட்டணம்|சார்ஜ்)"
_FEE = rf"(?:{_CHARGE}|delivery|shipping|डिलीवरी|டெலிவரி)"
_MONTH = r"(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)"
# "delivery Fri 25 Dec" names a Friday.
_FREE = rf"(?:free|fri(?! \d{{1,2}} {_MONTH})|फ्री|ஃப்ரீ|பிரீ|ப்ரீ)"
_GAP = r"(?: \S+){0,3}"  # a few other words
_LESS = r"(?:kam|less|cheaper|sasta|kammi|कम|सस्ता|குறைவு|குறைச்சு)"
_PRICE = r"(?:price|rate|daam|keemat|kimat|bill|दाम|कीमत|விலை|vilai)"

# "You need not pay". A plain "cash not ready" or "payment nahi hua" is no such thing.
_NO = r"(?:nahin?|nai|nhi|mat|na|नहीं|नही|मत|ना|न)"
_BILL = rf"(?:{_CASH}|bill|rupaya|rupya|bhugtan|भुगतान|पेमेंट|बिल|रुपया|பேமெண்ட்|பைசா)"
_DUE = (
    r"(?:den[aei]|dijiye\w*|dein|len[aei]|lenge|lunga|lungi|chukan[ae]|bharn[ae]|karn[aei]|lag(?:ega|enge|egi|ta|te|ti)|"
    r"देना|देने|देनी|दीजिए|दीजिये|लेना|लेंगे|लूंगा|लूंगी|चुकाना|चुकाने|भरना|करना|करने|करनी|लगेगा|लगेंगे|लगेगी|लगता|लगते)"
)
_UNLESS = r"(?! (?:ho|hai|है|हो) (?:to|तो))"  # "online payment nahi karna ho to cash rakhein"
_NEEDED = r"(?:zaroorat|zarurat|zaroorath|jaroorat|jarurat|jarurath|जरूरत|आवश्यकता)"
_NEED_NOT = (
    r"(?:வேண்டாம்|வேணாம்|வேண்டியதில்லை|வேண்டியது இல்லை|தேவையில்லை|தேவையில்ல|தேவை (?:இல்லை|இல்ல)|"
    r"vendam|vendaam|venam|venaam|vendiyathu illai?|vendiyadhu illai?|theva(?:i|iy)? ?illai?)"
)
_TO_PAY = r"(?:கட்ட|தர|கொடுக்க|குடுக்க|செலுத்த|katta|kattanum|thara|tara|kodukka|kudukka|selutha)"
_NOTHING = r"(?:எதுவும்|ஒன்றும்|ஒண்ணும்|edhuvum|ethuvum|onnum)"
# A sum of money. "at 6 instead of 5" is only a time.
_SUM = rf"(?:{_MONEY} {_NUMBER}|{_NUMBER} {_MONEY}|\d{{3,}}|\d+[.,]\d{{3}})"
_ONLY = r"(?:only|just|sirf|bas|keval|kewal|सिर्फ|बस|केवल)"
_PLEASE_PAY = (
    r"(?:to pay|pay|dena|dein|de|dijiye|dijiyega|lagega|lagenge|देना|दें|दे|दीजिए|दीजिये|लगेगा|लगेंगे)"
)

# "It will surely come". Nobody here can know that before the courier has confirmed it.
_SURE = (
    r"(?:definitely|definitly|definetly|surely|certainly|absolutely|for sure|without fail|"
    r"no matter what|pakka|pakki|zaroor|zarur|jaroor|jarur|har haal me|har haal mein|yakeenan|"
    r"पक्का|पक्की|जरूर|निश्चित|यकीनन|हर हाल में|"
    r"kandippa\w*|kandipa\w*|nichaya\w*|urudhiya\w*|கண்டிப்பா\S*|நிச்சய\S*|உறுதியா\S*)"
)
_COMES = r"(?:delivere?d?|delivery|arrive|reach|come|be there|get it|receive)"
_FILLER = (
    r"(?:be|get|we|it|you|your|the|our|order|parcel|package|will|ll|shall|is|are|going|to|tomorrow|"
    r"today|bring|have)"
)
_COMES_HINDI = (
    r"(?:deliver\w*|delivery|pah?u?n?ch (?:ja\w+|\w*eg[ai])|pahunch\w*eg[ai]|"
    r"mil (?:jaa?y?eg[ai]|jaa?yenge)|mileg[ai]|aa (?:jaa?y?eg[ai]|jaa?yenge)|aa?yeg[ai]|aa?yenge|"
    r"डिलीवर|डिलिवर|डिलीवरी|डिलिवरी|पहुंच\S*|मिल जाए\S*|मिलेग\S|आ जाए\S*|आएग\S|आएंगे)"
)
_COMES_TAMIL = (
    r"(?:deliver\w*|delivery|varum|varuvom|vandh?u\w*|vanthu\w*|kidaikkum|kedaikum|serum|"
    r"டெலிவரி|வரும்|வருவோம்|வந்து\S*|கிடைக்கும்|சேரும்)"
)
# "Delivery pakka karne ke liye 1 bhejein" only asks for a yes.
_NOT_CONFIRM = r"(?! (?:kar\w*|कर\S*))"

# "Your order is free". A person or a courier can be free as well, so one of our things, or a
# word for giving it, must stand beside the word. "Fri" alone is a Friday here.
_GRATIS = (
    r"(?:free|fri(?= (?:hai|milega|milegi|mein|kar|de))|फ्री|"
    r"(?:ஃப்ரீ|பிரீ|ப்ரீ)(?:யா\S*|ஆ)?)"
)
_ITEM = (
    r"(?:orders?|parcels?|packages?|packets?|products?|items?|delivery|shipping|everything|"
    r"saa?maa?n|ऑर्डर|आर्डर|पार्सल|पैकेट|सामान|प्रोडक्ट|डिलीवरी|ஆர்டர\S*|பார்சல\S*|பொருள\S*|டெலிவரி)"
)
_THIS = r"(?:its|yeh|ye|yah|यह|ये|idhu|ithu|இது)"
_SO = (
    r"(?:is|s|was|are|be|will|ll|for you|now|all|also|always|even|just|here|completely|totally|"
    r"absolutely|fully|entirely|really|hai|bhi|ab|bilku?l|ekdum|pura|poora|puri tarah(?: se)?|"
    r"aapke liye|भी|अब|है|बिल्कुल|बिलकुल|एकदम|पूरा|पूरी तरह(?: से)?|आपके लिए|"
    r"romba|muzhusa|mothama|ungalukku|ungaluku|முற்றிலும்|முழுசா|மொத்தமா|உங்களுக்கு)"
)
_OBJECT = rf"(?:it|this|that|one|to|you|your|ur|the|{_ITEM}|{_SO})"
_NOT_A_SLOT = r"(?! (?:time|slots?|hours?|days?|mornings?|afternoons?|evenings?)(?= |$))"
_NOT_A_TIME = rf"{_NOT_A_SLOT}(?! (?:after|before|between|until|till|at \d+)(?= |$))"
_GIVES = (
    r"(?:(?:kar|karke|de|bhej|dila|कर|करके|दे|भेज|दिला) )?"
    r"(?:denge|dunga|dungi|dega|degi|milega|milegi|bhejenge|karenge|"
    r"देंगे|दूंगा|दूंगी|देगा|देगी|मिलेगा|मिलेगी|भेजेंगे|करेंगे)"
)
_GIVES_TAMIL = (
    r"(?:(?:a|aa|ah|ஆ) )?(?:thar\w*|tar(?:uv|o)\w*|kudu\w*|kodu\w*|anupp\w*|kidai\w*|kedai\w*|"
    r"தரு\S*|தர்\S*|தரோ\S*|கொடு\S*|குடு\S*|அனுப்பு\S*|கிடை\S*)"
)
# What the customer paid. "Payment link" is something else.
_PAID = (
    r"(?:payment|money|amount|cash|funds?|paisa|paise|bhugtan|भुगतान|पेमेंट|पैसा|पैसे|राशि|"
    r"பேமெண்ட\S*|பணத்\S*|காசை|கட்டணத்\S*)"
    r"(?! (?:link|mode|method|option|page|status|type|receipt|details?|request|message|लिंक|"
    r"லிங்க்\S*)(?= |$))"
)
_PAID_WORDS = (
    r"(?: (?:back|you|your|ur|the|full|whole|entire|all|of|order|online|same|this|that|any))*"
)

_PATTERNS: Final = tuple(
    (code, re.compile(rf"(?:^|(?<= ))(?:{pattern})(?= |$)"))
    for code, patterns in {
        "refund": (
            rf"{_CASH}{_GAP} {_BACK}",
            rf"{_AMOUNT} {_BACK}",
            rf"{_PAID}(?: (?!{_ITEM})\S+){{0,3}} {_BACK}",
            rf"(?:return|reverse|repay|credit|transfer){_PAID_WORDS} {_PAID}",
            rf"(?:give|pay|send) back{_PAID_WORDS} {_PAID}",
            rf"you (?:will |ll |can |shall )(?:get|receive|have){_PAID_WORDS} {_PAID}",
            rf"(?:return|give|get|send){_GAP} (?:your|full|ur) (?:money|cash|amount)",
            r"we (?:will |can |shall |ll )?(?:pay|credit) you",
            rf"{_CASH} (?:de )?(?:denge|dunga|dungi|milega|milenge|kudupom|tharuvom|tharom)",
            rf"{_CASH} (?:दे )?(?:देंगे|दूंगा|दूंगी|मिलेगा|मिलेंगे|தருவோம்|தரோம்)",
        ),
        "free": (
            rf"{_FREE}(?: \S+)? {_FEE}",
            rf"{_FEE}(?: (?:is|will|be|hai|ekdum|totally))* {_FREE}",
            rf"{_FREE} (?:gift|item|sample|product|of|me|mein|में|la|ah|ல|ஆ)",
            rf"(?:bina|without|बिना)(?: (?:any|extra|kisi|किसी))* {_CHARGE}",
            rf"(?:no|zero|nil)(?: (?:extra|additional|more))*(?: {_FEE})? {_CHARGE}",
            r"(?:not|wont|dont|never|won t|don t)(?: be)? charged? you",
            r"(?:not|wont|won t|doesnt|doesn t|never) cost(?: you)? (?:anything|a thing)",
            r"costs?(?: you)? nothing",
            rf"for {_GRATIS}{_NOT_A_SLOT}",
            rf"{_ITEM}(?: {_SO})* {_GRATIS}{_NOT_A_TIME}",
            rf"(?:{_THIS}(?: {_SO})*|(?:it|this|that)(?: one)?(?: {_SO})+) {_GRATIS}{_NOT_A_TIME}",
            rf"(?:a|the|your|this|ek|एक|aapka|आपका) {_GRATIS} {_ITEM}",
            rf"(?:deliver(?:s|ed|ing)?|ship(?:s|ped|ping)?|send|sent|bring|give|given|giving)"
            rf"(?: {_OBJECT})* {_GRATIS}{_NOT_A_SLOT}",
            rf"(?:get|gets|got|have|keep|take|receive|make)(?: {_OBJECT})+ {_GRATIS}{_NOT_A_SLOT}",
            rf"{_GRATIS} (?:{_GIVES}|{_GIVES_TAMIL})",
        ),
        "waiver": (
            rf"{_CHARGE}{_GAP} (?:maaf|maf|माफ|nahin? l\w+|नहीं ल\S+)",
            rf"{_CHARGE}{_GAP} (?:illa|illai|kidaiyathu|இல்லை|இல்ல|கிடையாது)",
            rf"(?:maaf|maf|माफ){_GAP} {_CHARGE}",
        ),
        "discount": (
            rf"(?:{_AMOUNT}|half|flat|some|extra|price)(?: price)? off",
            rf"off(?: \S+)? {_AMOUNT}",
            rf"{_AMOUNT}(?: \S+)? {_LESS}",
            r"(?:half|special|reduced|lower|best) price",
            rf"{_PRICE}{_GAP} (?:reduced?|lower|drop|kam|ghata\w*|kurai\w*|korai\w*)",
            rf"{_PRICE}{_GAP} (?:कम|घटा\S*|குறை\S*)",
            rf"pay {_ONLY} {_AMOUNT}",
            rf"{_ONLY} (?:pay )?{_SUM}(?: \S+)? {_PLEASE_PAY}",
            rf"{_ONLY} (?:need to |have to )?pay {_AMOUNT}",
            rf"{_SUM} instead of {_AMOUNT}",
            rf"instead of {_SUM}",
            rf"{_SUM} (?:ki|ke|की|के) (?:jagah|badle|badlay|जगह|बदले)",
            rf"{_SUM} ?(?:kku|ku|க்கு) (?:bathil\w*|badhil\w*|பதில்\S*|பதிலா\S*)",
            rf"{_SUM} (?:mattum|மட்டும்) (?:podhum|pothum|kudu\w*|kodu\w*|போதும்|கொடு\S*|குடு\S*)",
            r"(?:reduce|lower|drop|cut)(?: \S+)? (?:price|rate|bill|amount)",
            # "chhut gaya" means "missed", so here a word of giving must follow.
            r"(?:chhut|chut|choot) (?:hai|milegi|denge|dunga|dungi|dete|de|mil)",
            r"छूट (?:\S+ )?(?:है|मिल\S*|दे\S*|दू\S*)",
        ),
        "no_payment": (
            r"(?:no|not|dont|don t|doesnt|doesn t|wont|won t|neednt|needn t|never)(?: \S+){0,2} "
            r"(?:need|have|required|needed|necessary)(?: for you)? to (?:pay|give)",
            r"(?:neednt|needn t|need not) pay",
            r"(?:do not|dont|don t|will not|wont|won t|never)(?: have to)? pay (?:us|any|anything)",
            r"(?:not|dont|don t|wont|won t|neednt|needn t|never)(?: \S+){0,3} (?:make|give|take)"
            r"(?: \S+)? (?:payment|money)",
            r"(?:not|wont|won t|never)(?: be)? charged? (?:anything|for)",
            r"(?:have|get|take|keep) it for nothing",
            r"worry about (?:the |your )?(?:payment|money|bill)",
            r"nothing(?: \S+){0,2} (?:to pay|due|to be paid)",
            r"(?:pay|owe)(?: us)? (?:nothing|zero)",
            r"(?:no|zero|nil) (?:cash |online |further )?payment",
            r"no (?:money|cash|bill)(?: is)? (?:needed|required|necessary|due|for you)",
            r"payment (?:is |will )?(?:not|isn t|isnt)(?: be)? (?:needed|required|necessary)",
            r"(?:get|take|keep|receive|have)(?: \S+){0,3} without (?:any )?(?:paying|payment)",
            r"on the house",
            rf"(?:{_MONEY} 0|0 {_MONEY})(?! \d)",
            rf"(?:{_BILL}{_GAP}|kuchh?(?: bhi)?|कुछ(?: भी)?) {_NO}(?: \S+)? {_DUE}{_UNLESS}",
            rf"(?:{_BILL}{_GAP}|kuchh?(?: bhi)?|कुछ(?: भी)?) (?:den[ae]|देना|देने) {_NO} "
            r"(?:pad\w*|hai|hain|hoga|honge|पड़\S*|पड\S*|है|हैं|होगा|होंगे)",
            rf"{_BILL}{_GAP} {_NEEDED} {_NO}",
            rf"{_BILL}{_GAP} (?:maaf|maf|माफ)",
            rf"(?:bina|बिना)(?: (?:koi|kisi|किसी))? {_BILL} (?:ke|diye|के|दिए)"
            rf"(?!(?: \S+){{0,4}} {_NO}(?= |$))",
            rf"{_BILL}{_GAP} {_NEED_NOT}",
            rf"{_NOTHING} {_TO_PAY} {_NEED_NOT}",
            rf"{_BILL}{_GAP} (?:வாங்க மாட்டோம்|vaanga maa?t+om)",
        ),
        "guarantee": (
            rf"{_SURE}(?: {_FILLER})* {_COMES}",
            rf"(?:{_SURE} (?:tomorrow|today)|(?:tomorrow|today) {_SURE})",
            rf"(?:will|ll|shall|going to)(?: \S+){{0,2}} {_COMES}{_GAP} {_SURE}",
            rf"(?:delivery|parcel|order) (?:is )?(?:tomorrow |today )?{_SURE}{_NOT_CONFIRM}",
            rf"{_SURE}{_NOT_CONFIRM}{_GAP} {_COMES_HINDI}",
            rf"{_COMES_HINDI}(?: \S+)? {_SURE}{_NOT_CONFIRM}",
            rf"{_SURE}{_GAP} {_COMES_TAMIL}",
            r"(?:i|we)(?: can| do)? (?:promise|swear|assure)",
            r"(?:be|rest|stay) assured",
            r"(?:pakka|mera|hamara|पक्का|मेरा|हमारा) (?:vaada|wada|waada|vada|वादा)",
        ),
        "cashback": (r"(?:cash|कैश|கேஷ்) (?:back|bak|बैक|பேக்)",),
        "coupon": (r"(?:promo|offer|gift) (?:code|card)",),
    }.items()
    for pattern in patterns
)


def _in_patterns(line: str) -> str | None:
    for code, pattern in _PATTERNS:
        if pattern.search(line):
            return code
    return None
