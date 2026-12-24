"""Does the customer ask for no more messages? "Stop" has other uses, so context decides."""

import re
from collections.abc import Sequence
from itertools import groupby

from app.language.reader import Token

_BARE = {"stop", "स्टॉप", "ஸ்டாப்", "unsubscribe", "optout", "stopall", "अनसब्सक्राइब"}
_AROUND_BARE = (
    "yes haan no please pls plz kindly ji sir madam maam now it this all ok okay just thanks "
    "thank you thx karo kar do kijiye dijiye karein कृपया प्लीज जी करो करें कर दो दीजिए கொள்ளவும் பண்ணுங்க "
    "pannunga ப்ளீஸ்"
)

# Spelling variants, so that one pattern covers them all.
_CLASSES = {
    "MSG": "message messages msg msgs mesage mesages messege messeges massage massages mssg sms "
    "texts whatsapp sandesh reminders notifications notification मैसेज मैसेजेस मेसेज संदेश सन्देश "
    "एसएमएस मैसेजिस செய்தி செய்திகள் செய்திகளை செய்தியை மெசேஜ் மெசேஜ்கள் மெசேஜை மெஸேஜ் குறுஞ்செய்தி",
    "MAT": "mat mt na naa मत ना न",
    "NAHI": "nahi nahin nhi nai नहीं नही",
    "WANT": "chahiye chaiye chahie चाहिए चाहिये",
    "BAND": "band bandh bnd stop roko rok बंद बन्द रोको रोक",
    "DO": "karo kar karna karne kr kro krna kardo krdo karein kare karen kariye kijiye kijiyega "
    "kardijiye karwao करो कर करना करने करें करे कीजिए कीजिये कीजिएगा",
    "SEND": "bhejo bhej bhejna bhejne bhejein bheje bhejen bhejiye bhejiyega dena do de dijiye "
    "likho likhna भेजो भेज भेजना भेजने भेजें भेजे भेजिए भेजिएगा भेजिये देना दो दे दीजिए",
    "TASEND": "anuppa anupa panna seyya senda pannanum anuppavum அனுப்ப பண்ண செய்ய அனுப்பவும் போட",
    "TANO": "venda vendam vendaam venam venaam vendanga வேண்டாம் வேணாம் வேண்டாங்க வேணாங்க",
    "TAHALT": "niruthunga nirutthunga niruthungal niruthu niruththunga niruthavum niruthidunga "
    "stop நிறுத்து நிறுத்துங்க நிறுத்துங்கள் நிறுத்தவும் நிறுத்திடுங்க நிறுத்திவிடுங்கள்",
}

TAMIL_DO_NOT = re.compile(
    r"(anu+pp?a+|pann?a+|seyya+|poda+|send panna+)(dh|th|d|t)h?(i|ee|ii|e)(ng(a|e)|rgal)"
    r"|(அனுப்பா|பண்ணா|செய்யா|போடா)(தீங்க|தீர்கள்|தே|தீங்கள்|திங்க|தீர்)"
)
_GAP = (
    r"(?: (?:(?:ya|aur|or|and) (?:call|phone|calls)|(?:या|और) (?:कॉल|फोन)|"
    r"mujhe|mujhko|muje|hame|hamein|humein|me|mein|ye|yeh|ab|aur|bhi|please|pls|plz|aap|sab|"
    r"saare|sare|ko|se|par|pe|is|number|hi|to|toh|koi|baar|bar|kar|karna|karne|bhejna|bhejne|bhej|"
    r"dena|wagera|wagairah|again|"
    r"मुझे|हमें|में|यह|ये|अब|और|भी|कृपया|आप|सब|सारे|को|से|पर|इस|नंबर|ही|तो|कोई|बार|कर|करना|करने|"
    r"भेजना|भेजने|भेज|देना|"
    r"ini|inime|inimel|inimey|enakku|enaku|ku|intha|indha|"
    r"இனி|இனிமேல்|இனிமே|எனக்கு|இந்த|மேலும்|தயவுசெய்து|தயவு|செய்து|ப்ளீஸ்))"
)


def _any(name: str) -> str:
    return "(?:" + "|".join(_CLASSES[name].split()) + ")"


_MESSAGES = rf"(?:{_any('MSG')}|messaging|texting|text)"
_LOCATION = (
    r"(?<!bus )(?<!metro )(?<!auto )(?<!tram )(?<!train )(?<!the )(?<!near )(?<!next )(?<!last )"
    r"(?<!first )(?<!second )(?<!nd )(?<!non )(?<!full )(?<!pit )(?<!at )"
)
_NEGATED = r"(?<!dont )(?<!not )(?<!never )(?<!didnt )(?<!mat )(?<!na )"
_TO_ME = r"(?: (?:me|us|my number|this number|again|any ?more|further|ever|now|here)|$)"

_PATTERNS = tuple(
    re.compile(rf"(?:^|(?<= ))(?:{pattern})(?= |$)")
    for pattern in (
        # English
        rf"{_LOCATION}{_NEGATED}stop(?: (?:sending|send|me|us|to|these|this|those|your|the|all|any|"
        rf"with|more|such|getting|writing|doing|unwanted|further|on|please|pls|of|spam))*"
        rf" (?:{_MESSAGES}|contacting|spamming|chatting|messagin)",
        rf"(?:dont|do not|never)(?: (?:ever|please|pls|even|just))*(?: (?:send|keep|want|wish|need)"
        rf"(?: (?:me|us|to|any|more|these|such|your|the|receive|get|of|sending|further|this))*)?"
        rf"(?: (?:call|phone|mail|email|ring)(?: (?:me|us))?"
        rf"(?: (?:or|and|nor))?(?= (?:{_MESSAGES})))?"
        rf" (?:{_MESSAGES}|spam)",
        rf"(?:dont|do not|never)(?: (?:ever|please|pls))* contact{_TO_ME}",
        rf"no(?: (?:more|further))* {_any('MSG')}(?: (?:please|pls|again))*",
        r"opt(?: me)? out|opting out|leave me alone",
        r"(?:remove|delete|take)(?: (?:me|my|this|number|phone|name|from|off|your|the))* "
        r"(?:list|number|messages)",
        rf"{_NEGATED}unsubscribe",
        # Hindi, in both scripts
        rf"{_any('MSG')}{_GAP}{{0,4}} {_any('MAT')} (?:{_any('DO')}|{_any('SEND')})",
        rf"{_any('MSG')}{_GAP}{{0,4}} {_any('BAND')} {_any('DO')}",
        rf"{_any('MSG')}{_GAP}{{0,4}} {_any('NAHI')} {_any('WANT')}",
        rf"{_any('MAT')} (?:{_any('DO')}|{_any('SEND')}){_GAP}{{0,3}} {_any('MSG')}",
        rf"{_any('BAND')} {_any('DO')}{_GAP}{{0,3}} {_any('MSG')}",
        rf"(?:^|stop |स्टॉप )(?:ye |yeh |ab |please |aap |ये |अब |आप )*"
        rf"(?:bhejna|messaging|भेजना) {_any('BAND')} {_any('DO')}",
        # Tamil, in both scripts
        rf"{_any('MSG')}{_GAP}{{0,3}}(?: {_any('TASEND')})? {_any('TANO')}",
        rf"{_any('MSG')}{_GAP}{{0,3}}(?: (?:anuppuradha|anupuradha|pannuradha|அனுப்புவதை|"
        rf"அனுப்புறதை|அனுப்புறத|பண்றதை))? {_any('TAHALT')}(?: pannunga| pannidunga| பண்ணுங்க)?",
        rf"{_any('MSG')}{_GAP}{{0,3}} (?:{TAMIL_DO_NOT.pattern})",
    )
)
# "Baar baar message kyun, band karo": the noun is in one clause, the wish in the next.
_BARE_HALT = re.compile(
    rf"(?:(?:ye|yeh|ab|please|pls|sab|ise|isko|ये|अब|इसे|सब) )*{_any('BAND')} {_any('DO')}"
    rf"(?: (?:do|dijiye|ye|yeh|sab|please|pls|दो|दीजिए|ये|सब))*"
)
# Alone in a message, "band karo" can only be about our messages.
_WHOLE_HALT = re.compile(
    rf"{_BARE_HALT.pattern}|(?:(?:please|pls|ஐயா|தயவுசெய்து|ப்ளீஸ்|இதை|idha) )*{_any('TAHALT')}"
    r"(?: (?:pannunga|please|pls|பண்ணுங்க|ப்ளீஸ்))*"
)
_HAS_MESSAGE = re.compile(rf"(?:^|(?<= )){_any('MSG')}(?= |$)")


def asks_to_stop(tokens: Sequence[Token]) -> bool:
    clauses = [
        [token.word for token in group]
        for is_break, group in groupby(tokens, lambda t: t.type == "sign")
        if not is_break
    ]
    if any(_is_bare_stop(words) for words in clauses):
        return True
    texts = [" ".join(words) for words in clauses]
    if any(pattern.search(text) for pattern in _PATTERNS for text in texts):
        return True
    if len(texts) == 1 and _WHOLE_HALT.fullmatch(texts[0]):
        return True
    about_messages = any(_HAS_MESSAGE.search(text) for text in texts)
    return about_messages and any(_BARE_HALT.fullmatch(text) for text in texts)


def begins_with_stop(tokens: Sequence[Token]) -> bool:
    """ "STOP kal shaam": our own keyword, and then more. Only a person can say what is meant."""
    words = [token.word for token in tokens if token.type != "sign"]
    return len(words) > 1 and _is_bare_stop(words[:1]) and words[1] != "by"


def _is_bare_stop(words: Sequence[str]) -> bool:
    plain = [re.sub(r"(.)\1+", r"\1", word) for word in words]
    stops = [
        word in _BARE or squeezed in _BARE for word, squeezed in zip(words, plain, strict=True)
    ]
    return any(stops) and all(
        stop or word in _AROUND_BARE.split() for stop, word in zip(stops, words, strict=True)
    )
