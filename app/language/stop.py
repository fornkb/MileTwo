"""Does the customer ask for no more messages? "Stop" has other uses, so context decides."""

import re
from collections.abc import Sequence
from itertools import groupby

from app.language.reader import Token

_BARE = {"stop", "st0p", "स्टॉप", "ஸ்டாப்", "unsubscribe", "optout", "stopall", "अनसब्सक्राइब", "🛑"}
_POLITE = "please pls plz kindly ok okay कृपया प्लीज தயவுசெய்து ப்ளீஸ்"
_AROUND_BARE = (
    "yes haan no please pls plz kindly ji sir madam maam now it this all ok okay just thanks "
    "thank you thx karo kar do kijiye dijiye karein कृपया प्लीज जी करो करें कर दो दीजिए கொள்ளவும் பண்ணுங்க "
    "pannunga ப்ளீஸ் bhai bhaiya yaar yar bro na ab abhi boss anna भाई यार अब अभी அண்ணா"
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
    "HALT": "roko rokiye rokiyega rokein rok रोको रोकिए रोकिये रोकिएगा रोकें रोक",
    "DO": "karo kar karna karne kr kro krna kardo krdo karein kare karen kariye kijiye kijiyega "
    "kardijiye karwao करो कर करना करने करें करे कीजिए कीजिये कीजिएगा",
    "SEND": "bhejo bhej bhejna bhejne bhejein bheje bhejen bhejiye bhejiyega dena do de dijiye "
    "likho likhna भेजो भेज भेजना भेजने भेजें भेजे भेजिए भेजिएगा भेजिये देना दो दे दीजिए",
    "TASEND": "anuppa anupa panna seyya senda pannanum anuppavum அனுப்ப பண்ண செய்ய அனுப்பவும் போட",
    "TANO": "venda vendam vendaam venam venaam vendanga kudathu koodathu koodadhu வேண்டாம் வேணாம் "
    "வேண்டாங்க வேணாங்க கூடாது அனுப்பக்கூடாது",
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
# "Call mat karo message karo": they ask for messages.
_NO_CALLS = r"(?<!call )(?<!calls )(?<!phone )(?<!कॉल )(?<!फोन )(?<!फ़ोन )"
_AND_NOT_SENT = rf"(?! (?:{_any('DO')}|{_any('SEND')}))"
_QUIT = "(?:stop|quit|cease|halt)"
_TO_ME = r"(?: (?:me|us|my number|this number|again|any ?more|further|ever|now|here)|$)"

_PATTERNS = tuple(
    re.compile(rf"(?:^|(?<= ))(?:{pattern})(?= |$)")
    for pattern in (
        # English
        rf"{_LOCATION}{_NEGATED}{_QUIT}(?: (?:sending|send|me|us|to|these|this|those|your|the|all|"
        rf"any|with|more|such|getting|writing|doing|unwanted|further|on|please|pls|of|spam))*"
        rf" (?:{_MESSAGES}|contacting|spamming|chatting|messagin)",
        rf"{_NEGATED}{_QUIT} (?:sending|writing|texting)(?: to)? (?:me|us)"
        r"(?: (?:these|this|those|such|stuff|things|all|spam|again|please|pls|now|anymore))*$",
        rf"(?:dont|do not|never)(?: (?:ever|please|pls|even))*(?: (?:send|keep|want|wish|need)"
        rf"(?: (?:me|us|to|any|more|these|such|your|the|receive|get|of|sending|further|this))*)?"
        rf"(?: (?:call|phone|mail|email|ring)(?: (?:me|us))?"
        rf"(?: (?:or|and|nor))?(?= (?:{_MESSAGES})))?"
        rf" (?:{_MESSAGES}|spam)",
        rf"(?:dont|do not|never)(?: (?:ever|please|pls))* contact{_TO_ME}",
        rf"^(?:(?:please|pls|ok|okay|sorry) )*no {_any('MSG')}"
        r"(?: (?:please|pls|again|now|thanks|thank you|from (?:you|now on)))*$",
        r"(?<!got )(?<!get )(?<!received )(?<!were )(?<!are )(?<!why )"
        r"no(?: (?:more|further|extra))+ "
        rf"{_any('MSG')}(?! (?:came|received|yet|since))",
        r"opt(?: me)? out|opting out",
        r"(?<!dont )(?<!not )leave me alone(?! (?:the |my |a )?(?:parcel|package|order|with))",
        r"(?:remove|delete|take)(?: (?:me|my|this|number|phone|name))+ (?:off|from)"
        r"(?: (?:your|the|this|all))* (?:list|lists|messages)",
        r"(?:remove|delete)(?: (?:my|this|the|phone|mobile))* (?:me|number)"
        r"(?: (?:please|pls|now|from (?:here|this)))*$",
        rf"{_NEGATED}unsubscribe",
        # Hindi, in both scripts
        rf"{_any('MSG')}{_GAP}{{0,4}} {_any('MAT')} (?:{_any('DO')}|{_any('SEND')})",
        rf"{_any('MSG')}{_GAP}{{0,4}} {_any('BAND')} {_any('DO')}",
        rf"{_any('MSG')}{_GAP}{{0,4}} {_any('NAHI')} {_any('WANT')}",
        rf"{_NO_CALLS}{_any('MAT')} (?:{_any('DO')}|{_any('SEND')}){_GAP}{{0,3}} {_any('MSG')}"
        rf"{_AND_NOT_SENT}",
        rf"{_NO_CALLS}{_any('BAND')} {_any('DO')}{_GAP}{{0,3}} {_any('MSG')}{_AND_NOT_SENT}",
        rf"{_any('MSG')}{_GAP}{{0,2}} {_any('HALT')}(?! (?:{_any('MAT')}|{_any('NAHI')}))",
        rf"^(?:(?:please|pls|ab|कृपया|अब) )*{_any('HALT')}{_GAP}{{0,2}} {_any('MSG')}"
        rf"{_AND_NOT_SENT}",
        rf"(?:^|stop |स्टॉप )(?:ye |yeh |ab |please |aap |ये |अब |आप )*"
        rf"(?:bhejna|messaging|भेजना) {_any('BAND')} {_any('DO')}",
        # Tamil, in both scripts
        rf"{_any('MSG')}{_GAP}{{0,3}}(?: {_any('TASEND')})? {_any('TANO')}",
        rf"{_any('MSG')}{_GAP}{{0,3}}(?: (?:anuppuradha|anupuradha|pannuradha|அனுப்புவதை|"
        rf"அனுப்புறதை|அனுப்புறத|பண்றதை))? {_any('TAHALT')}(?: pannunga| pannidunga| பண்ணுங்க)?",
        rf"{_any('MSG')}{_GAP}{{0,3}} (?:{TAMIL_DO_NOT.pattern})",
    )
)
# Words that make a refusal of messages doubtful: it may be about somebody else, another number
# or a time of day. A STOP cannot be undone, so a person looks at it.
_SOMEBODY = (
    "(?:guard|guards|security|watchman|courier|driver|rider|neighbour|neighbor|neighbours|wife|"
    "husband|mother|father|mom|mum|dad|mummy|papa|brother|sister|son|daughter|office|reception|"
    "him|her|them|गार्ड|सिक्योरिटी|चौकीदार|वॉचमैन|कूरियर|ड्राइवर|पड़ोसी|पत्नी|पति|मम्मी|पापा)"
)
_LIMITED = re.compile(
    r"(?:^|(?<= ))(?:"
    rf"(?:{_MESSAGES})(?: (?:to|the|my|our|your|that|this))* (?:{_SOMEBODY}|"
    r"(?:old|previous|other|wrong|another|earlier) )"
    rf"|{_SOMEBODY}(?: (?:wale|wala|boy|वाले|वाला))? (?:ko|se|को|से)"
    r"|(?:unko|usko|unhe|use|उनको|उसको|उन्हें|அவருக்கு|அவங்களுக்கு)(?= )"
    r"|(?:old|purane|purana|dusre|doosre|wrong|galat|पुराने|दूसरे|गलत) (?:number|no|नंबर)"
    rf"|(?:{_MESSAGES})(?: (?:me|us))? (?:before|after|until|till|when|while)"
    r"|at night|in the (?:morning|night|evening)|(?:raat|subah|रात|सुबह) (?:ko|me|mein|को|में)"
    r"|(?:iravu|இரவு|இரவில்)"
    r"|(?<!told )(?<!tell )(?<!asked )(?<!telling )(?:you|u|they)(?: (?:guys|people|all))? "
    r"(?:dont|do not|never)"
    r")"
)
# "You never message before coming" misses our messages.
_MISSES_THEM = re.compile(
    r"(?:^|(?<= ))(?:you|u|they)(?: (?:guys|people|all))? (?:dont|do not|never) .*(?:before|when)"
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
    """Beyond doubt. This is stored for good and cannot be taken back."""
    if any(_is_bare_stop(words) for words in _clauses(tokens)) or _is_spelled_out(tokens):
        return True
    texts = [" ".join(words) for words in _clauses(tokens)]
    if any(not _LIMITED.search(text) for text in _refusals(texts)):
        return True
    if len(texts) == 1 and _WHOLE_HALT.fullmatch(texts[0]):
        return True
    about_messages = any(_HAS_MESSAGE.search(text) for text in texts)
    return about_messages and any(_BARE_HALT.fullmatch(text) for text in texts)


def may_ask_to_stop(tokens: Sequence[Token]) -> bool:
    """ "STOP kal shaam" is our own keyword with more behind it, "guard ko message mat karna" may
    be about somebody else. Only a person can say what is meant."""
    words = [token.word for token in tokens if token.type != "sign"]
    while words and words[0] in _POLITE.split():
        del words[0]
    if len(words) > 1 and _is_bare_stop(words[:1]) and words[1] != "by":
        return True
    texts = [" ".join(clause) for clause in _clauses(tokens)]
    return any(not _MISSES_THEM.search(text) for text in _refusals(texts))


def _clauses(tokens: Sequence[Token]) -> list[list[str]]:
    return [
        [token.word for token in group]
        for is_break, group in groupby(tokens, lambda t: t.type == "sign" and t.word not in _BARE)
        if not is_break
    ]


def _refusals(texts: Sequence[str]) -> list[str]:
    """The clauses that speak against messages, whoever they mean."""
    return [text for text in texts if any(pattern.search(text) for pattern in _PATTERNS)]


def _is_spelled_out(tokens: Sequence[Token]) -> bool:
    """ "S.T.O.P", "s t o p" and "ST0P"."""
    return "".join(token.word for token in tokens if token.type != "sign") in _BARE


def _is_bare_stop(words: Sequence[str]) -> bool:
    plain = [re.sub(r"(.)\1+", r"\1", word) for word in words]
    stops = [
        word in _BARE or squeezed in _BARE for word, squeezed in zip(words, plain, strict=True)
    ]
    return any(stops) and all(
        stop or word in _AROUND_BARE.split() or squeezed in _AROUND_BARE.split()
        for stop, word, squeezed in zip(stops, words, plain, strict=True)
    )
