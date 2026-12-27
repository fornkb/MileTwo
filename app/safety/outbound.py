"""The only door to a model. It builds a masked copy of a message, or refuses to.

What gives a person away is hidden as a whole: numbers of three or more digits, contacts, codes,
names and places. Three things point at a name or a place:
- it equals or sounds like something that we know about this customer,
- a cue stands next to it ("near X", "X nagar", "mera naam X", "X ko de do", "- X"),
- it is a common Indian name or city, or a capitalised unknown word inside a sentence.

"Cannot be isolated" means: such a sign is there, but the text does not show where the name or
place ends. That is so for several unknown capitalised words in a row, for unknown words that
touch an address, for a second address elsewhere in the message, for a run of unknown words that
is too long to be one name, and for a script that these lists do not cover. Then nothing leaves.
An unknown word without any such sign is slang to us, and it stays.
"""

import re
import unicodedata
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from itertools import pairwise
from typing import Final, Literal

from app.language.lexicon import Kind
from app.language.normalize import normalize
from app.language.reader import LANGUAGES_OF_WORD, fold, read

MAX_CHARACTERS: Final = 400


@dataclass(frozen=True, slots=True)
class Known:
    """What we know about this customer. Used only to find it in the message and hide it."""

    name: str | None = field(default=None, repr=False)
    phone: str | None = field(default=None, repr=False)
    awb: str | None = field(default=None, repr=False)
    brand: str | None = field(default=None, repr=False)
    # line1, landmark, city, pincode: from the courier and from earlier messages.
    places: tuple[str, ...] = field(default=(), repr=False)


@dataclass(frozen=True, slots=True)
class Projection:
    """`text` is None when the message must stay here. `reason` is then a short code."""

    text: str | None
    reason: str = "ok"


type Label = Literal["PHONE", "EMAIL", "LINK", "PIN", "ADDRESS", "NAME", "ID"]


class _Refused(Exception):
    """`str()` is the reason code. It never holds a part of the message."""


def project(text: str, known: Known) -> Projection:
    try:
        clean = _clean(text[: 10 * MAX_CHARACTERS])
        if len(text) > 10 * MAX_CHARACTERS or len(clean) > MAX_CHARACTERS:
            raise _Refused("too_long")
        line = _Line(_mask_codes(_mask_known_codes(clean, known)))
        _mark_known(line, known)
        _mark_places(line)
        _mark_names(line)
        _settle(line)
        return Projection(line.text())
    except _Refused as refusal:
        return Projection(None, str(refusal))


def is_projection(text: str) -> bool:
    """Whether a text looks like our own output: masking it once more changes nothing."""
    return project(text, Known()).text == text


# --- Step 1: one spelling

_MARKS = "\u0900-\u0903\u093a-\u094f\u0951-\u0957\u0962\u0963\u0b82\u0bbe-\u0bcd\u0bd7"
_LETTER = rf"(?:[^\W\d_]|[{_MARKS}])"
_ALNUM = rf"(?:[^\W_]|[{_MARKS}])"
_NOT_BEFORE = rf"(?<![\w{_MARKS}])"
_NOT_AFTER = rf"(?![\w{_MARKS}])"
_READABLE = re.compile("[A-Za-z\u00aa-\u024f\u1e00-\u1eff\u0900-\u097f\u0b80-\u0bff]")
# Letters drawn as signs: circled and squared letters, or a word spelled with flag letters.
_DRAWN_LETTERS = re.compile("[\U0001f150-\U0001f16f]|[\U0001f1e6-\U0001f1ff]{3,}")


def _clean(text: str) -> str:
    """Plain digits and letters on one line per line. Refuses scripts that we have no cues for."""
    plain = []
    for char in unicodedata.normalize("NFKC", text):
        category = unicodedata.category(char)
        if (digit := unicodedata.digit(char, None)) is not None:
            plain.append(str(digit))
        elif category in ("Mn", "Me", "Mc") and not re.match(f"[{_MARKS}]", char):
            continue  # strokes, dots and keycaps laid over a character
        elif category[0] == "L" and not _READABLE.match(char):
            raise _Refused("unsupported_script")
        elif category not in ("Cs", "Co", "Cn"):
            plain.append(char)
    joined = "".join(plain)
    if _DRAWN_LETTERS.search(joined):
        raise _Refused("unsupported_script")
    lines = (normalize(line) for line in re.split(r"[\n\r\u2028\u2029]+", joined))
    return "\n".join(line for line in lines if line)


# --- Step 2: numbers, contacts and codes, by their form


def _words(text: str) -> frozenset[str]:
    """A word list, folded like the words of a message."""
    return frozenset(fold(word) for word in text.split())


_UNITS = _words(
    "am pm st nd rd th baje bje bajey oclock ish din dino days day hrs hr hours ghante ghanta min "
    "mins minute minutes week weeks tarikh tareek ko se tak ke ka ki me mein pe par wala bar baar "
    "times mani manikku naal naala feet ft बजे तारीख दिन को से तक घंटे மணி மணிக்கு நாள் தேதி"
)
_DIGIT_SLANG = _words("gr8 b4 l8 l8r m8 w8 h8 n8 2day 2moro 2mrw 2nite 4got 24x7 3g 4g 5g")
_AT = r"(?:@|\bat the rate(?: of)?\b|\bat\b)"
_MAIL_HOSTS = (
    "gmail|gmial|googlemail|yahoo|ymail|outlook|hotmail|rediff|rediffmail|icloud|protonmail|zoho"
)
_PAY_HOSTS = "ybl|ibl|axl|upi|apl|paytm|okaxis|oksbi|okhdfcbank|okicici|axisbank|icici|hdfcbank|sbi"
_AT_TIME = re.compile(r"@(?=\s?\d{1,2}(?:[:.]\d\d)?\s?(?:am|pm|baje|bje|oclock)\b)", re.IGNORECASE)
_WRITTEN_CONTACT = re.compile(
    r"[^\s,;]+@[^\s,;]+(?:\s?(?:\.|\bdot\b)\s?(?:com|in|net|org|co)\b)*", re.IGNORECASE
)
_SPOKEN_CONTACT = re.compile(
    rf"{_NOT_BEFORE}{_ALNUM}+(?:\s?(?:[.\-+_]|\bdot\b|\bunderscore\b)\s?{_ALNUM}+)*"
    rf"\s?{_AT}\s?(?:(?P<mail>{_MAIL_HOSTS})|{_PAY_HOSTS})\b(?:\s?(?:\.|\bdot\b)\s?[a-z]{{2,3}}\b)*",
    re.IGNORECASE,
)
_BRACKETED = re.compile(r"\s*[(\[{<]\s*(dot|at|slash|[.,/]|डॉट|டாட்)\s*[)\]}>]\s*", re.IGNORECASE)
_WEB = re.compile(r"h(?:tt|xx)ps?\s?:\s?/\s?/\s?\S+", re.IGNORECASE)
_LINKS = re.compile(
    r"www\s?\.\s?\S+(?:\s?\.\s?(?:com|in|net|org|co)\b)*|[\w\-.]+\.[a-z]{2,}/\S+", re.IGNORECASE
)
# Endings that mean only a link, and endings that are words too: "kal aana.In the evening".
_TOPS = "com|net|org|ly|gl|gd|xyz|io|biz|कॉम|காம்"
_WORD_TOPS = "in|co|app|link|shop|store|info|site|online|इन|இன்"
_PATH_TOPS = "me|to|be|us|live|page|club|pro|cc|tv"  # a link only if a path follows
_LABEL = rf"{_ALNUM}[\w\-{_MARKS}]*"
_DOT = r"(?:\s?\.\s?|\s(?:dot|डॉट|டாட்)\s)"
_SITE = re.compile(
    rf"{_NOT_BEFORE}(?P<labels>{_LABEL}(?:{_DOT}{_LABEL})*)(?P<dot>\s?,\s?|{_DOT}|\sdot)"
    rf"(?P<top>{_TOPS}|{_WORD_TOPS}|{_PATH_TOPS}){_NOT_AFTER}"
    r"(?P<path>(?:\s?/(?:\s?[^\s/]+)?|\s(?:slash|स्लैश|ஸ்லாஷ்)(?:\s[^\s/]+)?|[?#:][^\s/]+)*)",
    re.IGNORECASE,
)
# "canary @ mail . example", "canary at mail dot example": any host, however it is spaced.
_HOST = rf"{_LETTER}[\w\-{_MARKS}]*"
_SPACED_CONTACT = re.compile(
    rf"{_NOT_BEFORE}(?P<local>{_ALNUM}+(?:\s?(?:[.\-+_]|\bdot\b|\bunderscore\b)\s?{_ALNUM}+)*)"
    r"(?:\s?(?P<sign>@)\s?|\s(?:at the rate(?: of)?|at|एट|ऐट|अट|ஏட்|அட்)\s)"
    rf"(?P<host>{_HOST})(?:(?P<dot>{_DOT})(?P<top>{_HOST})(?:{_DOT}(?:com|in|net|org|co|uk)\b)*)?",
    re.IGNORECASE,
)
_FIRST_LABEL = re.compile(rf"({_LABEL})(?:\s\.\s?|\.\s)")
_GOES_ON = re.compile(  # after "in": an ordinary sentence, not a link
    r"\s(?:the|a|an|my|our|your|this|that|early|late|evening|morning|afternoon|night|noon|case|"
    r"front|some|any|\d+)\b",
    re.IGNORECASE,
)
_HANDLE = re.compile(rf"@_*{_LETTER}\S*")
_UNDERSCORED = re.compile(rf"{_NOT_BEFORE}_*{_ALNUM}+(?:[._\-]+{_ALNUM}+)+_*")
_PLUS_CODE = re.compile(r"\b[2-9CFGHJMPQRVWX]{4,8}\+[2-9CFGHJMPQRVWX]{2,3}\b", re.IGNORECASE)
_HOUSE = re.compile(
    rf"{_NOT_BEFORE}(?:[a-z][-/]?\d{{1,4}}[a-z]?|\d{{1,4}}[-/]?[a-jl-wyz]|[a-z]{{2}}[-/]?\d{{1,4}}[a-z]?)"
    rf"(?:[-/]\d{{1,4}}[a-z]?)*{_NOT_AFTER}",
    re.IGNORECASE,
)
_CODE = re.compile(rf"{_NOT_BEFORE}{_ALNUM}+(?:[-_/]{_ALNUM}+)+{_NOT_AFTER}")
_MIXED = re.compile(rf"(?={_LETTER}*\d)(?=\d*{_LETTER}){_ALNUM}+")

_RUN = re.compile(rf"\d+(?!{_LETTER})(?:[\W_]{{1,4}}\d+(?!{_LETTER}))*")
_DATE = (
    r"(?:0?[1-9]|[12]\d|3[01])"
    r"(?:[/.\-](?:0?[1-9]|1[0-2])(?:[/.\-](?:20)?\d\d)?| (?:0?[1-9]|1[0-2]) 20\d\d)"
)
_CLOCK = r"(?:[01]?\d|2[0-3])[:.][0-5]\d"
_WHEN = re.compile(rf"(?:{_DATE}|{_CLOCK})(?!\d)")
_TIMES = re.compile(rf"(?:(?:{_DATE}|{_CLOCK}|\d{{1,2}})(?:[\W_]{{1,4}}|$)){{1,3}}")
_YEAR = re.compile(r"20[2-3]\d")
_MONTH_BEFORE = re.compile(
    r"(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*[\W_]{0,3}$"
    r"|(?:जनवरी|फरवरी|दिसंबर|दिसम्बर|ஜனவரி|பிப்ரவரி|டிசம்பர்)[\W_]{0,3}$",
    re.IGNORECASE,
)
_PIN_DIGITS = 6
_PHONE_DIGITS = 10
_SAFE_DIGITS = 5  # "24 12 5" may be days and hours. More digits in a row are a number


def _mask_known_codes(text: str, known: Known) -> str:
    """The AWB and the phone, however they are spaced."""
    for value, label, last in ((known.awb, "ID", None), (known.phone, "PHONE", _PHONE_DIGITS)):
        plain = [char for char in unicodedata.normalize("NFKC", value or "") if char.isalnum()]
        if len(plain) >= 4:
            loose = r"[\W_]{0,3}".join(re.escape(char) for char in plain[-last if last else 0 :])
            text = re.sub(loose, f" [{label}] ", text, flags=re.IGNORECASE)
    return text


def _mask_codes(text: str) -> str:
    text = _BRACKETED.sub(r" \1 ", text)
    text = _WEB.sub(_tag("LINK"), text)  # first, because a link may hold commas and an "@"
    text = _AT_TIME.sub(" at ", text)
    text = _WRITTEN_CONTACT.sub(_written_contact, text)
    text = _SPOKEN_CONTACT.sub(_spoken_contact, text)
    text = _SPACED_CONTACT.sub(_spaced_contact, text)
    text = _HANDLE.sub(_tag("NAME"), text)
    text = _LINKS.sub(_tag("LINK"), text)
    text = _SITE.sub(_site, text)
    text = _PLUS_CODE.sub(_tag("ADDRESS"), text)
    text = _CODE.sub(_code, text)
    text = _UNDERSCORED.sub(_underscored, text)
    text = _HOUSE.sub(_house, text)
    text = _MIXED.sub(_mixed, text)
    text = _mask_said_numbers(text)
    return _RUN.sub(_number_run, text)


def _tag(label: Label) -> str:
    return f" [{label}] "


def _written_contact(found: re.Match[str]) -> str:
    host = found[0].casefold().rsplit("@", 1)[-1]
    return _tag("EMAIL" if "." in host or re.match(_MAIL_HOSTS, host) else "ID")


def _spoken_contact(found: re.Match[str], label: Label | None = None) -> str:
    """ "rahul 99 at gmail dot com": an unknown word in front may still be a part of it."""
    before = found.string[: found.start()].split(" ")[-2:]
    word = before[0] if len(before) == 2 and not before[1] else ""
    if word and not word.endswith((":", "]")) and not _is_ordinary(word.strip(".,:;-!?\n")):
        raise _Refused("contact_unclear")
    return _tag(label or ("EMAIL" if found["mail"] else "ID"))


def _spaced_contact(found: re.Match[str]) -> str:
    """ "meet me @ gate . come fast" is no address. If it could be one, the message stays here."""
    host, top = _is_plain(found["host"]), found["top"]
    strange = not host and not _is_ordinary(found["local"])
    if top is None:
        if found["sign"] and strange:
            raise _Refused("contact_unclear")
        return found[0]
    ends = re.fullmatch(f"{_TOPS}|in|co", top, re.IGNORECASE) is not None
    if host and _is_plain(top) and not ends:
        return found[0]
    if found["dot"].strip() != "." or not _is_plain(top) or (ends and found["sign"]):
        return _spoken_contact(found, "EMAIL")
    if found["sign"] or strange:  # "@ mail . kal aana": where does it end?
        raise _Refused("contact_unclear")
    return found[0]


def _site(found: re.Match[str]) -> str:
    """ "track . example . in / x" is a link. "kal aana.In the evening" and "haan,kal" are not."""
    labels, dot, top, path = found["labels"], found["dot"], found["top"], found["path"]
    kept = 0
    # "kal aana . example . com": plain words before a dot with a space are a sentence.
    while (first := _FIRST_LABEL.match(labels, kept)) and _is_plain(first[1]):
        kept = first.end()
    plain = all(_is_plain(label) for label in re.split(r"[\s.]+", labels[kept:]))
    sure = re.fullmatch(_TOPS, top, re.IGNORECASE) is not None
    has_path = re.search(r"/\s?[^\s/]|\s\w", path) is not None
    if "," in dot:
        is_link = not plain and (sure or has_path)
    elif sure or has_path or dot.strip() != ".":
        is_link = True
    elif re.fullmatch(_PATH_TOPS, top, re.IGNORECASE):
        is_link = False
    else:
        loose = dot != "." or top[0].isupper()
        goes_on = _GOES_ON.match(found.string, found.end()) is not None
        is_word = plain and top.casefold() not in ("in", "co")  # "kal aana.shop band hai"
        is_link = not (is_word or (plain and (loose or goes_on)) or (loose and goes_on))
    if is_link:
        return labels[:kept] + _tag("LINK")
    return _SITE.sub(_site, labels) + found[0][len(labels) :]  # one may stand further left


def _is_plain(word: str) -> bool:
    return word.isdigit() or _is_ordinary(word)


def _underscored(found: re.Match[str]) -> str:
    """ "gurpreet_official" is an account. "98123_45678" is a number, for a later step."""
    is_name = "_" in found[0].strip("_") and re.search(_LETTER, found[0])
    return _tag("NAME") if is_name else found[0]


def _parts(token: str) -> tuple[str, str, str]:
    """Letters, digits, letters. For "dec24" and "24ko"."""
    found = re.fullmatch(rf"({_LETTER}*)(\d+)({_LETTER}*)", token)
    return (found[1], found[2], found[3]) if found else ("", "", "")


def _is_time_token(token: str) -> bool:
    before, digits, after = _parts(token)
    if token.casefold() in _DIGIT_SLANG:
        return True
    words = [word for word in (before, after) if word]
    return 0 < len(digits) <= 2 and all(
        fold(word) in _UNITS or (len(word) > 1 and _is_ordinary(word)) for word in words
    )


def _code(found: re.Match[str]) -> str:
    """ "OD-99812-77" is one code. "B-17/204" is a house, and "98123-45670" only a number."""
    token = found[0]
    is_code = len(re.findall(r"\d", token)) >= 3 and re.search(_LETTER, token)
    return _tag("ID") if is_code and not _HOUSE.fullmatch(token) else token


def _house(found: re.Match[str]) -> str:
    token = found[0]
    if _is_time_token(token):
        return token
    letters = re.match(r"[a-z]{2}(?=[-/])", token, re.IGNORECASE)
    if letters and _is_ordinary(letters[0]):  # "by-6", "ya-5"
        return token
    before, digits, _ = _parts(token)
    if len(before) > 1 and len(digits) > 2 and _is_ordinary(before):
        return token  # "to560" is for the next step
    return _tag("ADDRESS")


def _mixed(found: re.Match[str]) -> str:
    token = found[0]
    if _is_time_token(token):
        return token
    before, digits, after = _parts(token)
    if digits and all(
        not word or _is_ordinary(word) or fold(word) in _UNITS for word in (before, after)
    ):
        return f"{before} {digits} {after}".strip()  # "9812345678ko"
    return _tag("ID")


def _type_of(digits: int) -> Label:
    if digits == _PIN_DIGITS:
        return "PIN"
    return "PHONE" if 7 <= digits <= 12 else "ID"


def _number_run(found: re.Match[str]) -> str:
    """Numbers that stand together. Days, dates and hours stay, everything longer goes."""
    run = found[0]
    if _YEAR.fullmatch(run) and _MONTH_BEFORE.search(found.string, 0, found.start()):
        return run
    if _TIMES.fullmatch(run) and (_WHEN.search(run) or len(re.sub(r"\D", "", run)) <= _SAFE_DIGITS):
        singles = re.findall(r"(?<!\d)\d(?!\d)", run)
        if len(singles) < 3:
            return run
    groups = [(m.start(), m.end()) for m in re.finditer(r"\d+", run)]
    sizes = [end - start for start, end in groups]
    out, at, copied = "", 0, 0
    while at < len(groups):
        end, label = _number_at(run, groups, sizes, at)
        if label:
            out += run[copied : groups[at][0]] + _tag(label)
            copied = groups[end - 1][1]
        at = end
    return out + run[copied:]


def _number_at(
    run: str, groups: Sequence[tuple[int, int]], sizes: Sequence[int], at: int
) -> tuple[int, Label | None]:
    """Where the number that starts with this group ends, and what it is."""
    first = run[groups[at][0] : groups[at][1]]
    start = at + 1 if first in ("0", "91", "091", "0091") and at + 1 < len(sizes) else at
    if run[groups[start][0]] in "6789":
        total = 0
        for end in range(start, len(sizes)):
            total += sizes[end]
            if total == _PHONE_DIGITS:
                return end + 1, "PHONE"
            if total > _PHONE_DIGITS:
                break
    if sizes[at : at + 2] == [3, 3]:
        return at + 2, "PIN"
    if sizes[at] >= 3:
        return at + 1, _type_of(sizes[at])
    end = at
    while end < len(sizes) and sizes[end] < 3:
        end += 1
    together = sum(sizes[at:end])
    singles = sum(size == 1 for size in sizes[at:end])
    if together > _SAFE_DIGITS or singles >= 3:
        return end, _type_of(together)
    return end, None


# --- Step 3: words that sound alike in Latin, Hindi and Tamil letters


def _pairs(text: str) -> dict[str, str]:
    items = text.split()
    return dict(zip(items[::2], items[1::2], strict=True))


_CONSONANTS = _pairs(
    "क k ख kh ग g घ gh ङ n च ch छ chh ज j झ jh ञ n ट t ठ th ड d ढ dh ण n त t थ th द d ध dh न n "
    "प p फ ph ब b भ bh म m य y र r ल l व v श sh ष sh स s ह h ळ l "
    "க k ங n ச s ஞ n ட t ண n த t ந n ப p ம m ய y ர r ல l வ v ழ l ள l ற r ன n ஜ j ஷ sh ஸ s ஹ h ஶ sh"
)
_VOWEL_LETTERS = _pairs(
    "अ a आ aa इ i ई i उ u ऊ u ऋ ri ए e ऐ ai ऑ o ओ o औ au "
    "அ a ஆ aa இ i ஈ i உ u ஊ u எ e ஏ e ஐ ai ஒ o ஓ o ஔ au"
)
_VOWEL_SIGNS = _pairs(
    "\u093e aa \u093f i \u0940 i \u0941 u \u0942 u \u0943 ri \u0945 e \u0947 e \u0948 ai "
    "\u0949 o \u094b o \u094c au "
    "\u0bbe aa \u0bbf i \u0bc0 i \u0bc1 u \u0bc2 u \u0bc6 e \u0bc7 e \u0bc8 ai \u0bca o "
    "\u0bcb o \u0bcc au"
)
_VIRAMA = "\u094d\u0bcd"
_SOUNDS = tuple(
    (re.compile(pattern), sound)
    for pattern, sound in (
        ("x", "ks"),
        ("zh", "l"),
        ("chh|ch|sh|jh|[jz]|c(?=[eiy])", "s"),
        ("kh|gh|ck|[gqc]", "k"),
        ("th|dh|d", "t"),
        ("ph|bh|[fb]", "p"),
        ("w", "v"),
        ("(?<=[aeiou])h$", ""),
        ("h", "k"),
        ("aa", "a"),
        ("ee|ii|ea", "i"),
        ("oo|uu", "u"),
        ("[ae][iy]", "e"),
        ("[ao][uw]|oa", "o"),
        ("n(?=p)", "m"),
        ("y$", "i"),
        (r"(.)\1+", r"\1"),
    )
)


def _sound(word: str) -> str:
    """A rough common spelling. Tamil has one letter for k, g and h, so these are one sound."""
    latin, open_vowel = "", ""
    for char in fold(word):
        if char in _CONSONANTS:
            latin += open_vowel + _CONSONANTS[char]
            open_vowel = "a"
        elif char in _VOWEL_SIGNS or char in _VIRAMA:  # in place of the vowel "a"
            latin += _VOWEL_SIGNS.get(char, "")
            open_vowel = ""
        else:
            spoken = "n" if char in "\u0902\u0b82" else _VOWEL_LETTERS.get(char, char)
            latin += open_vowel + spoken
            open_vowel = ""
    if re.search("[\u0b80-\u0bff]", word):
        latin += open_vowel  # Hindi drops the last short vowel, Tamil does not
    latin = "".join(c for c in unicodedata.normalize("NFD", latin) if c.isascii() and c.isalpha())
    for pattern, sound in _SOUNDS:
        latin = pattern.sub(sound, latin)
    return latin


def _distance(a: str, b: str) -> int:
    """Typing errors between two words: a letter more, less, other, or two swapped."""
    before: list[int] = []
    row = list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        before, last, row = row, before, [i]
        for j, y in enumerate(b, 1):
            cost = min(before[j] + 1, row[j - 1] + 1, before[j - 1] + (x != y))
            if i > 1 and j > 1 and x == b[j - 2] and a[i - 2] == y:
                cost = min(cost, last[j - 2] + 1)
            row.append(cost)
    return row[-1]


@dataclass(frozen=True, slots=True)
class _Word:
    """One word with everything we compare. Built per message, never kept."""

    text: str = field(repr=False)
    folded: str = field(repr=False)
    sound: str = field(repr=False)
    ordinary: bool


def _word(text: str) -> _Word:
    return _Word(text, _folded(text), _sound(text), _is_ordinary(text))


def _folded(text: str) -> str:
    return fold(text) or text  # folding drops a dot, and a dot is a token too


def _same_word(said: _Word, secret: _Word) -> bool:
    """Whether a word of the message is this secret word, in any script, with an ending or typo."""
    a, b = said.folded, secret.folded
    if a == b:
        return True
    if said.ordinary:  # "shaam" is the evening, even for a customer called Shyam
        return False
    if len(b) >= 4 and b in a:
        return True
    if len(b) >= 5 and a[0] == b[0] and _distance(a, b) <= 1:
        return True
    heard, wanted = said.sound, secret.sound
    if len(wanted) < 2 or not heard:
        return False
    if heard == wanted or (len(wanted) >= 4 and heard.startswith(wanted)):
        return True
    if len(wanted) >= 5 and wanted in heard:
        return True
    bones = re.sub("[aeiou]", "", wanted)
    if len(bones) < 2 or len(wanted) < 4 or bones != re.sub("[aeiou]", "", heard):
        return False
    return _distance(heard, wanted) <= (1 if len(bones) < 4 else 2)


# --- Step 4: which words mean what

# Everyday words that the lexicon does not need. They end a name or a place, and never are one.
_ORDINARY = _words(
    "a able above absolutely access account actual add advance ago aint air all allow almost alone "
    "along alright also always am amount an and angry annoying another answer any anyway app apply "
    "are arrange as asap ask asking at auto available away awesome awful baby back bad bag battery "
    "be because been behaviour being believe big bike bill birthday bit both box boys break broken "
    "brother bus busy but by bye can car careful cash catch change charge check children city "
    "class clear close closed cod collect college come common complain complaint complete "
    "completely condition confused consider contact cool cost country cover crazy cute daily "
    "damage damaged day deal dear decide definitely delay delayed detail details did dinner do "
    "does doing dont doorstep down driver drop during duty early easy eat email emergency empty "
    "end enjoy enough enter entire etc even ever every exactly exam exchange excuse experience "
    "explain extra extremely fact fake fail failed fair family far fast favour fed feel fever few "
    "file final finally find fine finish frustrated frustrating fed disappointed disappointing "
    "annoyed irritated irritating excited exhausted nervous swamped lit crap urgent first fix "
    "flight follow food for forget forgot form free friend friends from full fun function funeral "
    "game gate generally get gift girl give glad go going gone good got great grocery guard guest "
    "guests guys had half handle happen happened happy hard has hate have having he health heavy "
    "help her here him his hold holiday home hope horrible hospital hot hotel hour house how "
    "hungry hurry husband i idea if ill illness important in info information inside interested "
    "into invalid is issue it its job join joking journey just keep key kid kids kind know "
    "language large last late lately later laugh leave leaving left let letter lie life lift light "
    "like little live local lock locked log long look looking lost lot love low luck lunch mad "
    "made make mall many market marriage matter may maybe me mean medicine meet meeting member "
    "mention mind minor mistake money mood more most movie much must my name near need neighbour "
    "neighbours neighbor never new news next nice no nobody noise none normal not note nothing "
    "notice now number of off office often old on once one only open option or other otp our out "
    "outside over own paid pack packed packing party pathetic pay payment people permission person "
    "personal photo pick picture place plan please pm poem point police poor portal possible post "
    "power present price print problem process profile proof proper properly put quality question "
    "quick quickly quite rain raining rather read ready real really reason receive received "
    "reception receptionist record regular rejected remember remind repeat reply replace "
    "replacement request rest restaurant result ridiculous right ring risk room rude rule run rush "
    "sad safe said same say scam scene school score security see seem seen self seller sell send "
    "sense serious service set several shame she shift shirt shoes shop shopping short should show "
    "sick side sign signal silly simple since sit size sleep sleeping slow small so society some "
    "someone something soon sorry sort speak special spot staff stand start state station status "
    "stay still store story strange stuck stuff stupid such suddenly support sure swiggy switched "
    "system tell temple tension terrible test than that thats the their them then there these they "
    "thing things think this those though thought thrice through ticket tight till time times "
    "tired to together told too tough track traffic train travel travelling traveling trip trouble "
    "true trust try trying turn tv twice type under understand university unless until up upset "
    "urgent use used useful useless usual usually vacation valid verify very via video village "
    "visit voice wait waiting wake walk want warehouse was wasting watch watchman way wear weather "
    "wedding well went were what when where which while who whole why will wish with within "
    "without wonderful wont word work working worried worse worst worth would wow write wrong yard "
    "year yes yet you your "
    # Hinglish
    "aapas aaram abey abhi acchi accha achanak achhi adhoora afsos agla aise aisa aisi ajeeb akele "
    "alag almari ambar andar andaza apan apne aram arey arre arrey asli atak aur aurat awaaz aya "
    "bacha bacche bachche bachcha badhiya badi bada bade bahar bahut bahot baaki baki bakchodi "
    "bandh bara baraat baarish barish barso batao batana bataya batana behtar beech bech bechain "
    "bekar bemar bimar beemar bhaag bhaagna bhagwan bhai bhar bharosa bheed bhi bhool bhul bhulo "
    "bijli bilkul bina bol bolna bolta bolte bolti bolunga boss bukhar buri bura chakkar chal "
    "chalega chalegi chalo chalta chalti chalte chaku chala chale chali chalu chahta chahte chahti "
    "chhod chhodo chod chodo chhota chhoti choti chota chhutti chinta chuka chuke chuki chup dabba "
    "daal dekh dekha dekho dekhna dekhte dekhunga der dhang dhoka dhundh dhyan dhoop dikh dikha "
    "dikhao dimag dost dosto dua dukan dukaan dukh dur door dushman ekdum fata fatafat fayda fir "
    "faltu farak fark fas fasa fark galti gadi gaadi gaali gali ganda gandi garam garmi ghanta "
    "ghume ghumna ghusa ghumaya gussa hafta haal haath halat hansi haram hasi hath hoga hona hone "
    "hota hoti hote hogaya hogya hojayega huwa intezaar intezar idhar iska iske iski isme isse "
    "itni itna jaise jaisa jaisi jaan jaana jaane jaata jaate jaati jagah jald jaldi janab jante "
    "janta jata jati jate jawab jeb jhagda jhanjhat jhoot jhooth jhuth jitna jo jod jugaad jugad "
    "jyada zyada kaafi kafi kaam kaise kaisi kala kamaal kamal kamra kapda kapde karta karte karti "
    "karunga karungi karwana karwane kasam khaana khana khali khatam khatm khayal kharid kharida "
    "khol khola kholo khud khush khushi kidhar kismat kitni koshish kripya kuchh kursi lafda lag "
    "laga lagta lagti lagte lagega lagegi le lekin leni lete leta leti likha likho log logo logon "
    "lunga lungi maaf maaji maal maan maang maaro madad mahina mahine majak mazaak mazak majboor "
    "majboori mana manga mangta mangte mazaa maza mast matlab maut mehman mehmaan mehnat milo "
    "milta milte milti mil mila mooh muh mood mushkil naam naraaz naraz naukri naya nazar neend "
    "neeche niche nikal nikla nikle nikli nipta nuksan nuksaan paani pani padosi padosan pados "
    "pagal pahuch paisa pakad pakka pakki pareshan pareshaani pareshani parwah pata pehla pehli "
    "pehle peeche piche phatafat phata phenk phone phasa phansa phir pooch poocha pooche poora "
    "poori pura puri puch purani purana raasta rasta rakh rakha rakhna rakho rakhwa rakhwana rehta "
    "rehti rehte rahta rahti rahte rishta rishtedar roko rona roz rozana rukna saal saamaan saamne "
    "samne saara saari sara sari sare saare sabse sabka sabko sach sachi sachchi sahi sakta samajh "
    "samjha samjhe samjho sambhal samay sansad saste savaal sawaal sawal scene shaadi shadi shart "
    "sharam shor shuru sidha seedha sirf so soch socha socho soja sona suno suna sunta tabiyat "
    "tabiyet taiyaar taiyar taklif takleef tang tarah tareeka tarika tedha teeno theek tension "
    "tera tere teri tez thak thaka thand thandi thik thoda thodi thode thokar tujhe tum tumhe "
    "tumhari tumhare udhar ulta umeed upar uppar uski uske uska usse unki unke unka vaise waise "
    "waisa vapas wajah wala waqt warna wahi yaad yakeen yaar yahaan yani yeh zabardast zara zidd "
    "zindagi zor zaroori jaroori jaruri zaruri abe oye oi chacha chachi mama mami nana nani bhanja "
    "bhatija bhateeja padoswale chowkidar chaukidar guardji kaka kaki tauji tai didi jija sasu "
    "saasu mummy papa karwa karwao karva karvana karvao krwa mangwana mangwaya bhijwana bhijva "
    "lekar lekr aaoge aaunga aaungi jaunga jaungi jaayega jaayenge aajao aajana dilana dilao "
    "bhulna bhoolna update delete cancel same purane naye tight set fix "
    # Roman Tamil
    "aachu aagala aagum aagadhu aaga aagalam aana aanaa aama aana adhigam adhu adhe adha adipadi "
    "aiyo ayyo aiyyo amaithi anga ange anna annaikku annikku appadi appadiye appo appuram aprom "
    "avar avanga avasaram avlo ayyo azhaga bayam bayangara bore cinema cooli da dhaan dhan di edhu "
    "edhukku edho ellame ellarum enakku endha engaluku enga engalukku enge enn enna ennada ennai "
    "ennaku ennanga ennathukku eppadi eppo epovum etho evalavu evlo gethu iduppu illa illai "
    "illamal indha inga ingaye inge innum ippa ippadi ippo irukku iruku irundha irundhu ithellam "
    "ithu ivanga ivlo jolly kadupu kaduppu kandippa kandipa kanna kashtam kastam kaathu kaathutu "
    "kekkala kelunga ketta kettu kaasu kidaikkum kodu kodumai konja konjam kovam kozhappam kudukka "
    "kuduthu kuduthudunga kuzhappam late leave le ma machan machaan machi mama mapla mappilai "
    "marandhu marakkama maranthu mathiri maadhiri madhiri melum mokka mudhal mudhalla mudiyala "
    "mudiyum mukkiyam mulusa munnadi mundhi naala naan namma nambi nanba nandri nalla neenga "
    "neraya neram nerathu netru ninaikiren nijama nimmadhi onnum ootla oorla oorukku ooru paaru "
    "paarunga paathu paathutu pakkam pandra pandren panren pannren pannitu pannina panninga "
    "paravala paravalla parunga paathukalam patta pathil pesa pesalam pesinga pesunga pesuren "
    "pidikkala pidikkum pinnadi podhum podu poga pogala pogum poi poidunga poiten poiruken poitu "
    "pona ponga porom poren poruthu puriyala puriyudhu puriyala purinjidhu rendu romba sariya "
    "sapadu sapdu semma seri seriya seyyunga sollunga solla sollu solren sonna sonnen sonninga "
    "summa surukama supera thaane thalaivare thaan thala thalavali thambi thaanga theriyala "
    "theriyum theriyuma thevai thevaiya tholla thollai thungitu thoongitu unakku ungaluku unga "
    "unmai unmaiyave vaanga vandhurunga vandhu vangitu varamudiyuma varanga varen varenga varuven "
    "varuvanga vayasu veetla veliya velai velaila veliyoor vera veruppu viduga vidunga vittu yaaru "
    "yen yenna yean appove ipove ipavum "
    # Hindi
    "अगर अच्छा अच्छी अच्छे अजीब अभी अरे अलग असली आदमी आप आपका आपकी आपके आपको आराम आवाज आया आए आओ "
    "आना आने इंतजार इतना इतनी इधर इस इसका इसकी इसके इसमें इससे उधर उनका उनकी उनके उस उसका उसकी "
    "उसके उसको उससे ऊपर एक एकदम ऐसा ऐसे ऐसी और कब कभी कम करके करता करती करते करने करवा करूंगा "
    "करूंगी कल कहा कहां कहीं का काफी काम कि किया किसी की कुछ के कैसा कैसे कैसी को कोई कौन क्या "
    "क्यों क्योंकि खत्म खराब खाली खुद खुश गई गए गया गलत गलती गाड़ी गुस्सा घंटे चक्कर चल चला चलेगा "
    "चलो चाहता चाहती चाहिए चुका चुकी छुट्टी छोटा छोड़ छोड़ो जगह जब जरा जरूर जरूरत जरूरी जल्दी जवाब "
    "जहां जा जाए जाएगा जाता जाती जाते जाना जाने जैसा जैसे जो झंझट झूठ ज्यादा टेंशन ठंड ठीक तक "
    "तकलीफ तबियत तबीयत तब तरह तुम तुम्हारा तू तैयार तो थक था थी थे थोड़ा थोड़ी दफ्तर दम दिन दिक्कत "
    "दिमाग दूर दूसरा दूसरी देख देखा देखो देर दो दोस्त दोबारा धोखा ध्यान नया नहीं ना नाम नीचे नौकरी "
    "पता परेशान परेशानी पहले पहुंच पागल पानी पास पीछे पूछ पूरा पूरी पैसा पैसे फिर फालतू फायदा बंद "
    "बजे बच्चा बच्चे बड़ा बड़ी बता बताओ बताया बताना बस बहुत बात बाद बार बारिश बारे बाहर बिना "
    "बिल्कुल बीच बीमार बुखार बुरा बेकार बेटा बैठा बोल बोला बोलो बोलना भाई भी भूल भेज भेजो भरोसा "
    "मजबूरी मतलब मदद मना मस्त महीने मां मिल मिला मिली मिलेगा मुझे मुश्किल में मेहमान मेरा मेरी "
    "मेरे मैं मैंने मौसम यह यहां यहीं या याद यार यूं ये रख रखना रखो रहा रही रहे रहता रहती रहते "
    "रास्ता रुको रोज लग लगता लगा लगेगा लाओ लिए लिया ले लेकिन लेना लोग वक्त वजह वरना वह वहां वही "
    "वाला वाली वाले वापस वो शादी शायद शुरू सब सबको समझ समय समान सही सच साथ सामने सामान साल सिर्फ "
    "सुन सुनो से सो सोच हम हमारा हमारी हमारे हमें हर हां हाल ही हुआ हुई हुए हूं है हैं हो होगा "
    "होगी होता होती होते होना होने गार्ड पड़ोसी चौकीदार सिक्योरिटी मीटिंग ऑफिस "
    # Tamil
    "அங்க அங்கே அடுத்த அண்ணா அதனால் அது அந்த அப்படி அப்படியே அப்பா அப்புறம் அப்போ அம்மா அவங்க அவர் "
    "அவசரம் அவ்ளோ ஆகாது ஆகும் ஆச்சு ஆனா ஆனால் ஆமா இங்க இங்கே இது இதை இந்த இன்னும் இப்ப இப்படி "
    "இப்போ இருக்காங்க இருக்கு இருக்கும் இருக்கேன் இருந்தா இருந்தேன் இல்ல இல்லை இல்லாம இவ்ளோ உங்க "
    "உங்கள் உங்களுக்கு உடம்பு உடனே எங்க எங்கே எங்கள் எங்களுக்கு எடுத்து எது எதுக்கு எந்த எனக்கு "
    "என் என்ன என்னோட எப்ப எப்படி எப்போ எல்லாம் எல்லாரும் ஏன் ஐயோ ஒரு கஷ்டம் கண்டிப்பா காசு "
    "கிடைக்கும் கொஞ்சம் கொடு கொடுங்க குடுங்க குடுத்துடுங்க கொண்டு கோவம் சரி சரியா சார் சீக்கிரம் "
    "சும்மா செட் செம செய்யுங்க சொல்லுங்க சொன்னேன் சொன்னாங்க டென்ஷன் தப்பு தம்பி தான் திரும்ப "
    "தெரியல தெரியாது தெரியும் தேவை தொல்லை நடந்தது நல்ல நல்லா நம்ம நாங்க நாங்கள் நான் நினைக்கிறேன் "
    "நீங்க நீங்கள் நேத்து நேரம் பண்ண பண்ணுங்க பண்றேன் பண்ணிட்டு பத்தி பரவாயில்லை பாருங்க பார்க்க "
    "பார்த்து பிரச்சனை புரியல பெரிய பேசுங்க போங்க போச்சு போட்டு போதும் போய் போயிட்டு போல மட்டும் "
    "மறந்து மழை மாதிரி முடிஞ்சா முடியல முடியாது முடியும் முதல்ல முன்னாடி ரெடி ரொம்ப லேட் வந்தா "
    "வந்து வந்தாங்க வர வரல வராங்க வரேன் வருவேன் வருவாங்க வாங்க வாங்கிக்கோங்க விடுங்க விட்டு "
    "வீட்டுல வீட்டில் வெளிய வெளியூர் வெளியூர்ல வேணும் வேண்டும் வேற வேலை வேலைல ஆபீஸ் ஆபிஸ்ல ஊர்ல "
    "ஊரில் ஊருக்கு செக்யூரிட்டி"
)

# Words that name a kind of place. "Gandhi road" is a place, "road pe hu" is not.
_PLACE_NOUNS = _words(
    "road rd street str nagar nagara colony gali galli marg lane layout society apartment "
    "apartments apartmentla apts apt tower towers heights residency enclave vihar chowk chawk "
    "circle bazar bazaar market mandir temple masjid mosque church gurudwara gurdwara dargah "
    "school college university hospital clinic nursing park garden gardens station stand mall "
    "store stores shop dukan dukaan hotel hostel restaurant dhaba bakery medical medicals pharmacy "
    "bank atm pump village gaon mohalla taluk taluka tehsil district dist villa villas plaza "
    "complex bhavan bhawan bhavanam building bldg extension extn junction jn bridge flyover metro "
    "niwas nivas sadan kunj kothi bungalow maidan ground stadium theatre theater cinema factory "
    "godown depot st avenue cross feet ft floor manzil maadi block sector phase kovil koil theru "
    "salai saalai sandhu kadai palli kalyana mandapam mantapa thottam रोड सड़क नगर कॉलोनी कालोनी "
    "गली मार्ग लेन सोसाइटी सोसायटी अपार्टमेंट टावर विहार चौक बाजार मार्केट मंदिर मस्जिद गुरुद्वारा "
    "चर्च स्कूल कॉलेज अस्पताल हॉस्पिटल पार्क स्टेशन बैंक गांव मोहल्ला बिल्डिंग दुकान मंजिल फ्लोर "
    "सेक्टर ब्लॉक தெரு சாலை நகர் நகரில் ரோடு ரோட் காலனி கோவில் கோயில் பள்ளி ஸ்கூல் காலேஜ் "
    "மருத்துவமனை ஆஸ்பத்திரி நிலையம் ஸ்டாண்ட் ஸ்டேஷன் அபார்ட்மெண்ட் சந்து பார்க் மார்க்கெட் கடை "
    "மாடி பேங்க் சர்ச் மசூதி மண்டபம் தோட்டம்"
)
# With these a number alone is a place: "2nd floor", "sector 5".
_NUMBERED = _words(
    "floor manzil maadi cross block sector phase feet ft gali galli street मंजिल फ्लोर गली सेक्टर "
    "ब्लॉक மாடி"
)
_GLUED_PLACE = re.compile(
    r"[a-z]{3,}(?:nagar|nagara|puram|pura|pur|abad|palli|pally|palya|palayam|halli|ganj|gunj|patnam|"
    r"pattinam|kuppam|pakkam|vihar|wadi|colony|kunj|marg)"
    r"|[\u0900-\u097f]{3,}(?:नगर|पुरम|पुर|विहार|गंज)|[\u0b80-\u0bff]{3,}(?:நகர்|புரம்|பாக்கம்|பேட்டை|பாளையம்|குப்பம்)"
)
# They belong to a place next to them, but say nothing alone: "petrol pump", "purana mandir".
_PLACE_ADJECTIVES = _words(
    "big new old city post petrol police railway bus metro lal purana purane purani naya naye nayi "
    "bada bade badi govt government state central grand royal national public private office "
    "पुराना पुराने पुरानी नया नई बड़ा बड़े बड़ी पोस्ट पुलिस पेट्रोल बस ऑफिस "
    "பழைய புதிய பெரிய போலீஸ் பஸ் அரசு போஸ்ட் ஆபீஸ்"
)
_NUMBERED_THINGS = _words(
    "gate house flat plot door shop room ward gali lane street tower villa makan makaan exit "
    "platform block sector h d मकान फ्लैट प्लॉट गली हाउस गेट வீட்டு கதவு பிளாட்"
)
_ORDINALS = _words(
    "first second third fourth fifth sixth seventh eighth ninth tenth ground top pehli pehla "
    "doosri dusri teesri tisri chauthi पहली दूसरी तीसरी चौथी முதல் இரண்டாவது ரெண்டாவது மூன்றாவது"
)
_OWNERS = _words(
    "the a an my our your this that mera mere meri hamara hamare hamari apna apne apni is us ye "
    "yeh wo woh uske iske en enga unga indha intha andha antha मेरा मेरे मेरी हमारे हमारी अपने इस "
    "उस என் எங்க இந்த அந்த"
)
# These never stand alone, so an ordinary word before them is a name: "anna nagar".
_NEED_A_NAME = _words(
    "nagar nagara salai saalai theru marg vihar enclave नगर मार्ग विहार நகர் நகரில் சாலை தெரு"
)
_TITLES = _words("mr mrs ms miss dr shri shree smt sri kumari श्री श्रीमती திரு திருமதி")
# Small words that may stand between two parts of one address.
_GLUE = _words(
    "me mein m ke ka ki k pe par of the and aur in at on hai h se is no में के का की पर और है से "
    "தான் மற்றும்"
)
_TIME_AFTER = _words(
    "am pm baje bje bajey oclock ish din dino days day hrs hr hours hour ghante ghanta min mins "
    "minute minutes week weeks tarikh tareek tarik ko se tak ke ya or to jan feb mar apr may jun "
    "jul aug sep oct nov dec january february march april june july august september october "
    "november december th mani manikku naal baar times बजे तारीख दिन को से तक घंटे के मिनट மணி "
    "மணிக்கு நாள் தேதி"
)
_TIME_BEFORE = _words("after before by around till until within date baad बाद")
# Nothing is left to classify when only these stay beside the placeholders.
_HOLLOW = _words(
    "mera meri mere my name naam is hai h this i am im main mai hu hoon hun no num number phone "
    "mobile contact call email mail id pata address pincode pin code landmark near house ka ki ke "
    "ko se me mein pe par aur and the a an of at on in to it ji sir madam maam please pls hi hello "
    "hey from en peyar peru per naan nan na enoda ennoda regards thanks मेरा मेरी नाम है मैं हूं "
    "नंबर पता फोन जी और का की के को से में पर என் பெயர் பேர் பேரு நான் எண் நம்பர் போன் முகவரி "
    "என்னோட"
)

_NAMES = _words(
    "rahul rohit rohan raj raju rajesh rajiv rajeev ramesh suresh mahesh mukesh dinesh ganesh "
    "naresh nilesh yogesh umesh lokesh amit ankit sumit anil sunil vinod manoj sanjay ajay vijay "
    "vikas vikram vivek rakesh deepak pankaj ashok arun varun tarun karthik kartik senthil murugan "
    "muthu selvam selvi kumar kumari saravanan prakash praveen naveen pradeep sandeep kuldeep "
    "gaurav saurabh sachin nitin nikhil abhishek aditya ashish harish satish girish sohan krishna "
    "gopal govind imran salman irfan farhan mohammed mohammad muhammad ahmed abdul priya pooja "
    "neha sneha anita sunita kavita kavitha savita meena reena lakshmi divya kavya ramya sowmya "
    "swathi shweta nisha rekha radha sarita mamta shilpa anjali preeti fatima ayesha sharma verma "
    "gupta singh kaur reddy naidu iyer iyengar nair menon pillai patel shah mehta joshi mishra "
    "tiwari pandey dubey chauhan yadav rathore banerjee mukherjee chatterjee ghosh bose desai "
    "kulkarni deshmukh patil jadhav pawar shinde chopra kapoor khanna malhotra agarwal aggarwal "
    "bansal goyal jain saxena srivastava trivedi chaturvedi hegde gowda shetty khan qureshi ansari "
    "sheikh siddiqui fernandes thomas mathew george"
)
_CITIES = _words(
    "delhi dilli mumbai bombay bangalore bengaluru chennai madras kolkata calcutta hyderabad pune "
    "ahmedabad jaipur lucknow kanpur nagpur indore bhopal patna vadodara ludhiana agra nashik "
    "faridabad meerut rajkot varanasi banaras srinagar amritsar allahabad prayagraj ranchi howrah "
    "coimbatore jabalpur gwalior vijayawada jodhpur madurai raipur guwahati chandigarh mysore "
    "mysuru trichy tiruchirappalli salem tirunelveli tirupur vellore erode thanjavur gurgaon "
    "gurugram noida ghaziabad dehradun kochi ernakulam trivandrum visakhapatnam vizag koramangala "
    "whitefield velachery tambaram adyar andheri bandra borivali dadar dwarka rohini"
)


def _is_ordinary(word: str) -> bool:
    for form in (word, re.sub(r"(.)\1{2,}", r"\1\1", word), re.sub(r"(.)\1{2,}", r"\1", word)):
        if fold(form) in LANGUAGES_OF_WORD or fold(form) in _ORDINARY:
            return True
    return False


# --- Step 4b: numbers that are written as words
#
# One word says little ("do" is "two" and "give"), so single words and "do teen" stay. A row of
# them is a phone number, a pincode or a code, and it is hidden as a whole.

# From 0 up, one entry per number, with its other spellings after a "/". A spelling that only
# sounds the same ("gyaarah", "bayees") needs no entry.
_COUNTED: Final = (
    # English
    "zero/ziro one two three four five six seven eight nine ten eleven twelve thirteen fourteen "
    "fifteen sixteen seventeen eighteen/eighten nineteen",
    # Hinglish
    "shunya/sunya/jeero ek/aik do teen/tin/theen char/chaar paanch/panch chhe/che/cheh/chah/chhah/"
    "chha/chhai saat/sat aath/ath/aat nau/nao das/dus/dass gyarah/gyara/igyarah barah/bara/baara/"
    "baarah terah/tera chaudah/chauda/chodah pandrah/pandra/pandhrah/pandarah solah/sola/saulah "
    "satrah/satra/satarah/sattarah atharah/athara/athra unnis/unees/unnees "
    "bees/bis/bish ikkis/ikkees/ikees/ekkis bais/baees/baais/bayis teis/teyis/tevis/tehis "
    "chaubis/chobis/chaubees pachchis/pachis/pachees/pachhis chhabbis/chabbis/chabis "
    "sattais/satais/sattayis/sattaees atthais/athais/atthaees untis/unatis/untees "
    "tis/tees/teess ikattis/iktis/ektis/ikatis battis/batis/battees taintis/tetis/tentis/teintis "
    "chauntis/chautis/chontis paintis/paitis/pentis/peintis/pantis chhattis/chattis/chatis "
    "saintis/saitis/sentis/seintis adtis/artis/adatis/arhtis/athtis untalis/unchalis/unatalis "
    "chalis/chaalis/chalees iktalis/ikatalis/ektalis bayalis/byalis/biyalis "
    "taintalis/tetalis/tentalis/tirtalis/teintalis chauvalis/chavalis/chawalis/chowalis/chauwalis "
    "paintalis/pentalis/paitalis/peintalis chhiyalis/chiyalis/chhialis "
    "saintalis/sentalis/saitalis/seintalis adtalis/artalis/adatalis/arhtalis "
    "unchas/unachas/unanchas pachas/pachaas ikyavan/ikavan/ikkavan/ekyavan/ikyaban/ekavan "
    "bavan/bawan/baavan tirpan/tirepan/trepan/tripan chauvan/chavan/chawan/chowan/chauwan "
    "pachpan/pachapan chhappan/chappan/chapan sattavan/satavan/satawan/santavan "
    "atthavan/athavan/athawan unsath/unasath/unsat "
    "saath/sath iksath/ikasath/eksath/iksat basath/baasath/basat tirsath/tiresath/tresath/tirsat "
    "chaunsath/chausath/chonsath/chausat painsath/paisath/pensath/peinsath "
    "chhiyasath/chiyasath/chhasath/chiyasat sadsath/sarsath/sarhsath/satsath adsath/arsath/arhsath "
    "unhattar/unahattar/unattar "
    "sattar/satar ikhattar/ikahattar/ekhattar/ikattar bahattar/behattar/bahtar tihattar/tehattar "
    "chauhattar/chohattar pachhattar/pachahattar/pichattar/pachettar "
    "chhihattar/chihattar/chhiyattar/chiyattar satattar/satahattar/sathattar "
    "athattar/athahattar/athhattar unasi/unyasi/unnasi "
    "assi/asi/assee ikyasi/ikasi/ikkasi/ekyasi bayasi/byasi/biyasi tirasi/terasi chaurasi/chorasi "
    "pachasi/pichasi chhiyasi/chiyasi/chhiasi sattasi/satasi atthasi/athasi navasi/nawasi/nauasi "
    "nabbe/nabe/navve/nubbe ikyanve/ikyanave/ikyanbe/ikanve/ekyanve banve/banave/banbe/bayanve/"
    "banwe tiranve/tiranave/tiranbe/teranve chauranve/chauranave/chauranbe/choranve "
    "pachanve/pachanave/pachanbe/pichanve/pichanbe/panchanve/panchanbe "
    "chhiyanve/chhiyanave/chhiyanbe/chhianve/chianve sattanve/sattanave/sattanbe/santanve "
    "atthanve/atthanave/atthanbe/anthanve ninyanve/ninyanave/ninyanbe/ninanve/ninnanve/nineanve",
    # Hindi
    "शून्य/जीरो एक दो तीन चार पांच/पाच छह/छः/छ/छे/छै सात आठ नौ दस ग्यारह/ग्यारा/इग्यारह बारह/बारा "
    "तेरह/तेरा चौदह/चौदा पंद्रह/पन्द्रह/पंद्रा/पन्द्रा/पंदरह सोलह/सोला सत्रह/सतरह/सत्तरह/सत्रा "
    "अठारह/अट्ठारह/अठारा उन्नीस/उनीस/उन्निस "
    "बीस इक्कीस/इकीस/इक्किस बाईस/बाइस तेईस/तेइस चौबीस/चौबिस पच्चीस/पचीस/पच्चिस "
    "छब्बीस/छबीस/छब्बिस सत्ताईस/सत्ताइस/सताईस/सताइस अट्ठाईस/अट्ठाइस/अठ्ठाईस/अठाईस/अठाइस "
    "उनतीस/उन्तीस/उनत्तीस "
    "तीस इकतीस/इकत्तीस/इक्तीस बत्तीस/बतीस तैंतीस/तेंतीस/तैतीस/तेतीस चौंतीस/चौतीस पैंतीस/पैतीस "
    "छत्तीस/छतीस सैंतीस/सैतीस अड़तीस उनतालीस/उन्तालीस/उनचालीस "
    "चालीस/चालिस इकतालीस/इकतालिस बयालीस/ब्यालीस/बियालीस/बयालिस "
    "तैंतालीस/तेंतालीस/तैतालीस/तेतालीस/तिरतालीस चौवालीस/चवालीस/चौंवालीस/चव्वालीस "
    "पैंतालीस/पैतालीस/पैंतालिस छियालीस/छयालीस/छ्यालीस/छियालिस सैंतालीस/सैतालीस/सैंतालिस "
    "अड़तालीस/अड़तालिस उनचास/उन्चास/उनंचास "
    "पचास इक्यावन/इकावन/इक्यावान बावन तिरपन/तिरेपन/त्रेपन चौवन/चव्वन/चौअन पचपन छप्पन "
    "सत्तावन/सतावन अट्ठावन/अठ्ठावन/अठावन उनसठ/उन्सठ "
    "साठ इकसठ बासठ तिरसठ/तिरेसठ/त्रेसठ चौंसठ/चौसठ पैंसठ/पैसठ छियासठ/छयासठ/छाछठ सड़सठ/सरसठ "
    "अड़सठ उनहत्तर/उन्हत्तर/उनहतर "
    "सत्तर/सतर इकहत्तर/इकहतर/इखत्तर बहत्तर/बहतर तिहत्तर/तिहतर चौहत्तर/चौहतर "
    "पचहत्तर/पिचहत्तर/पिछत्तर/पछत्तर/पचहतर छिहत्तर/छियत्तर/छिहतर सतहत्तर/सतत्तर/सतहतर "
    "अठहत्तर/अट्ठहत्तर/अठत्तर/अठहतर उनासी/उन्यासी/उन्नासी/उनयासी "
    "अस्सी/असी इक्यासी/इकासी बयासी/ब्यासी/बियासी तिरासी/तेरासी चौरासी पचासी/पिचासी/पच्चासी "
    "छियासी/छयासी सत्तासी/सतासी अट्ठासी/अठ्ठासी/अठासी नवासी/नौवासी "
    "नब्बे/नब्बै/नव्वे इक्यानवे/इक्यानबे/इकानवे बानवे/बानबे/बयानवे तिरानवे/तिरानबे "
    "चौरानवे/चौरानबे पचानवे/पचानबे/पंचानवे/पंचानबे/पिचानवे/पिच्यानवे छियानवे/छियानबे/छयानवे "
    "सत्तानवे/सत्तानबे/सतानवे/संतानवे अट्ठानवे/अट्ठानबे/अठ्ठानवे/अठानवे/अठानबे/अंठानवे "
    "निन्यानवे/निन्यानबे/निन्नानवे/निनानवे",
    # Tamil
    "பூஜ்யம்/பூஜ்ஜியம்/பூஜியம்/ஜீரோ/சுழியம் ஒன்று/ஒன்னு/ஒண்ணு இரண்டு/ரெண்டு மூன்று/மூணு "
    "நான்கு/நாலு ஐந்து/அஞ்சு ஆறு ஏழு எட்டு ஒன்பது/ஒம்பது பத்து பதினொன்று/பதினொன்னு/பதினொண்ணு "
    "பன்னிரண்டு/பன்னெண்டு/பன்னிரெண்டு பதிமூன்று/பதிமூணு பதினான்கு/பதினாலு பதினைந்து/பதினஞ்சு "
    "பதினாறு பதினேழு பதினெட்டு பத்தொன்பது/பத்தொம்பது",
    # Tamil in Latin letters
    "poojyam/pujyam onnu/onu/ondru/onru rendu/irandu/randu moonu/munu/moondru/moonru "
    "naalu/nalu/naangu/nangu/naanku anju/anchu/ainthu/aindhu aaru/aru ezhu/elu/yezhu/yelu "
    "ettu/yettu ombathu/onbathu/onbadhu/ombadhu/onpathu pathu/paththu/patthu/pathhu "
    "pathinonnu/padhinonnu/pathinonu pannendu/panendu/pannirendu/pannirandu "
    "pathimoonu/padhimoonu/pathimunu pathinaalu/padhinaalu/pathinalu "
    "pathinanju/padhinanju/pathinainthu pathinaaru/padhinaaru/pathinaru pathinezhu/padhinezhu/"
    "pathinelu pathinettu/padhinettu pathombathu/pathonbathu/pathombadhu/paththombathu",
    # English in Hindi and in Tamil letters
    "जीरो वन टू थ्री/थ्रि फोर फाइव/फाईव सिक्स सेवन/सेवेन एट/ऐट नाइन/नाईन टेन इलेवन ट्वेल्व थर्टीन "
    "फोर्टीन फिफ्टीन सिक्सटीन सेवेंटीन एटीन नाइनटीन",
    "ஜீரோ ஒன் டூ/டு த்ரீ/திரீ ஃபோர்/போர் ஃபைவ்/பைவ் சிக்ஸ் செவன் எயிட்/எய்ட் நைன் டென் லெவன் "
    "ட்வெல்வ் தேர்ட்டீன் ஃபோர்ட்டீன் ஃபிஃப்டீன் சிக்ஸ்டீன் செவன்டீன் எயிட்டீன் நைன்டீன்",
)
_TENS: Final = (  # 20, 30 ... 90
    "twenty/twenti thirty/thirti forty/fourty fifty sixty seventy eighty ninety/ninty",
    "ट्वेंटी थर्टी फोर्टी/फॉर्टी फिफ्टी सिक्सटी सेवेंटी एटी नाइंटी/नाइनटी",
)


def _values(tables: Iterable[str], step: int = 1, first: int = 0) -> dict[str, int]:
    return {
        fold(spelling): first + step * at
        for table in tables
        for at, entry in enumerate(table.split())
        for spelling in entry.split("/")
    }


# "nine oh one ate": they count only between other numbers, see _WEAK.
_MISHEARD = {"oh": 0, "o": 0, "won": 1, "tree": 3, "ate": 8}
_VALUES = _values(_COUNTED) | _values(_TENS, step=10, first=20) | _MISHEARD
# Short words sound like too many others.
_HEARD = {sound: value for word, value in _VALUES.items() if len(sound := _sound(word)) >= 4}
_TAMIL_TENS = re.compile(  # with the unit joined on: "தொண்ணூத்தெட்டு", "irubathirendu"
    r"(?:இரு[பவ]|முப்ப|நா[ற்ப]{2}ப|[ஐஅ]ம்ப|அறு[பவ]|எழு[பவ]|எ[ண்ம]{2}ப)(?:து|த்).*|தொ[ண்ன]{2}[ணன]ூ.+"
    r"|(?:iru[bpv]|mup+|naa?[rlp]*p|naa?rb|a[iy]?[mn]b|aru[bpv]|y?e(?:zh|l)u[bpv]|e[nm]+b)a(?:th|dh).+"
    r"|thon+(?:oo|u)(?:r|t).+"
)
_BIG = _words(
    "hundred hundered sau so thousand hazar hazaar hajar hajaar lakh lac crore karod"
) | _words("nooru nuru aayiram ayiram सौ हजार लाख करोड़ हंड्रेड நூறு நூற்று நூத்தி ஆயிரம் ஆயிரத்து லட்சம்")
_REPEATS = dict.fromkeys(_words("double dabal dubble डबल டபுள் டபிள்"), 1) | dict.fromkeys(
    _words("triple tripal tripple ट्रिपल ட்ரிபிள் டிரிபிள்"), 2
)
# The longest first, so that "ninetyone" is not read as "nine" and a rest.
_ENGLISH = _values(_COUNTED[:1]) | _values(_TENS[:1])
_ENGLISH_PIECE = re.compile("|".join(sorted(_ENGLISH, key=len, reverse=True)))
_HINDI_PIECE = re.compile("zero|ek|do|teen|chaar|char|paanch|panch|chhe|che|saat|sat|aath|ath|nau")


def _glued(word: str) -> int:
    """How many digits "nineeight" or "nauaathek" has. No choice between two readings, so fast."""
    for piece, fewest in ((_ENGLISH_PIECE, 2), (_HINDI_PIECE, 3)):
        at, pieces = 0, 0
        while found := piece.match(word, at):
            at, pieces = found.end(), pieces + 1
        if at == len(word) and pieces >= fewest:
            return pieces
    return 0


def _said_value(word: str) -> int | None:
    """The number that a word says, 99 for a two-digit one that is not worth more work."""
    folded = fold(word)
    if folded in _VALUES:
        return _VALUES[folded]
    if _TAMIL_TENS.fullmatch(folded) or _glued(folded) == 2:
        return 99
    return None if _is_ordinary(word) else _HEARD.get(_sound(word))


# Small words between two numbers. "to" and "for" are also how "two" and "four" get written.
_CHOICES = _words("or and to ya aur n या और அல்லது மற்றும்")
_LINKS_OF_ROW = _CHOICES | _words("then for too next phir fir comma dash फिर பிறகு அப்புறம்")
_LINK_LIMIT = 2
# Common words that are numbers only between two other numbers: "sat" is Saturday, "tera" is yours.
_WEAK = _words("so sat saath sath tera तेरा bara che") | _MISHEARD.keys()
# "kar do", "bhej do": here "do" is "please". And "no one", "this one".
_BEFORE_GIVE = _words(
    "kar kr krr kara karwa karva bhej bhejwa bhijwa de dila rakh rakhwa bata batla chhod chod bol "
    "keh la laga lagwa badal hata nipta dikha pahucha pahuncha dal daal ho jane jaane aane hone "
    "rehne ko mat cancel confirm change कर करवा भेज भिजवा दे दिला रख बता छोड़ बोल ला लगा बदल हटा "
    "पहुंचा डाल हो जाने आने होने रहने को"
)
_BEFORE_ONE = _words("no any this that which some every the only other")
_CLOCK_AFTER = _words(
    "am pm baje bje bajey oclock din dino day days hrs hr hours hour ghante ghanta min mins minute "
    "minutes week weeks hafte tarikh tareek times baar bar mani manikku naal naala jan feb "
    "mar apr may jun jul aug sep oct nov dec january february march april june july august "
    "september october november december बजे दिन घंटे तारीख बार मिनट हफ्ते மணி மணிக்கு நாள் தடவை"
)
_NUMBER_CUES = _words(
    "number nambar numbar num nmbr no phone fone mobile mob whatsapp contact landline pin pincode "
    "code otp passcode password नंबर नम्बर फोन मोबाइल व्हाट्सएप पिन पिनकोड कोड ओटीपी எண் நம்பர் போன் "
    "மொபைல் பின் பின்கோடு பின்கோட் ஓடிபி"
)
_CUE_LINKS = _words("is are was hai h it its ye yeh ka ki mera meri my new है का की यह मेरा")
_CUE_REACH = 4
_BETWEEN_WORDS = re.compile(r"[^\w\[\]]{0,5}|_")


@dataclass(frozen=True, slots=True)
class _Said:
    """A word of the message, read as a part of a number."""

    word: str = field(repr=False)
    start: int
    end: int
    digits: int = 0  # how many digits it says, 0 for any other word
    value: int | None = field(default=None, repr=False)  # of a number up to 99
    in_words: bool = True  # else it is written with digits
    big: bool = False  # "hundred", "double": only together with a number


def _said(found: re.Match[str]) -> _Said:
    text, start, end = found[0], found.start(), found.end()
    word = fold(text)
    if text.isdigit():
        return _Said(word, start, end, len(text), int(text), in_words=False)
    if word in _REPEATS or word in _BIG:
        return _Said(word, start, end, _REPEATS.get(word, 2), big=True)
    value = _said_value(text)
    if value is not None:
        return _Said(word, start, end, 1 if value < 10 else 2, value)
    return _Said(word, start, end, _glued(word))


def _mask_said_numbers(text: str) -> str:
    words = [_said(found) for found in re.finditer(rf"{_ALNUM}+", text)]
    joined = [
        _BETWEEN_WORDS.fullmatch(text, one.end, other.start) is not None
        for one, other in pairwise(words)
    ]
    rows = [
        row
        for row in _rows(words, joined)
        if any(words[at].digits and words[at].in_words for at in row)
    ]
    _refuse_unclear_rows(words, joined, rows)
    out, copied = "", 0
    for row in rows:
        if _is_secret_row(words, joined, row):
            digits = sum(words[at].digits for at in row)
            out += text[copied : words[row[0]].start] + _tag(_type_of(digits))
            copied = words[row[-1]].end
    return out + text[copied:]


def _rows(words: Sequence[_Said], joined: Sequence[bool]) -> list[range]:
    """Numbers that follow each other, with at most two small words between them."""
    rows: list[range] = []
    first = last = -1
    for at, word in enumerate(words):
        if not word.digits:
            continue
        near = first >= 0 and at - last <= _LINK_LIMIT + 1 and all(joined[last:at])
        if not (near and all(words[i].word in _LINKS_OF_ROW for i in range(last + 1, at))):
            if first >= 0:
                rows.append(range(first, last + 1))
            first = at
        last = at
    return [*rows, range(first, last + 1)] if first >= 0 else rows


def _counted(words: Sequence[_Said], row: range) -> list[int]:
    """The numbers of a row, without common words at its two ends."""
    numbers = [at for at in row if words[at].digits]

    def weak(at: int) -> bool:
        before = words[at - 1].word if at else ""
        said = words[at].word
        return (
            said in _WEAK
            or (said in ("do", "दो") and before in _BEFORE_GIVE)
            or (said == "one" and before in _BEFORE_ONE)
        )

    while numbers and weak(numbers[0]):
        numbers.pop(0)
    while numbers and weak(numbers[-1]):
        numbers.pop()
    return numbers


def _is_secret_row(words: Sequence[_Said], joined: Sequence[bool], row: range) -> bool:
    numbers = _counted(words, row)
    spoken = [words[at] for at in numbers if words[at].in_words]
    if any(word.value is None and not word.big for word in spoken):  # "nineeightoneone"
        return True
    if spoken and len(numbers) >= 2 and _has_cue(words, joined, row[0]):
        return len(numbers) > 2 or not _is_time_next(words, row)
    if _are_two_times(words, range(numbers[0], numbers[-1] + 1) if numbers else row):
        return False
    large = any(word.big for word in spoken) and sum(words[at].digits for at in numbers) >= 3
    return (
        len(spoken) >= 3
        or (bool(spoken) and len(numbers) >= 4)
        or (large and len(numbers) >= 2)  # "nau sau", "triple zero"
    )


def _has_cue(words: Sequence[_Said], joined: Sequence[bool], first: int) -> bool:
    """ "pin code four eleven", "mera number hai nau aath"."""
    for at in range(first - 1, max(first - 1 - _CUE_REACH, -1), -1):
        if not joined[at]:
            return False
        if words[at].word in _NUMBER_CUES:
            # "no" alone is a refusal: "no, five thirty is better".
            return words[at].word != "no" or (at > 0 and words[at - 1].word in _BEFORE_NO)
        if words[at].word not in _CUE_LINKS:
            return False
    return False


_BEFORE_NO = _NUMBER_CUES | _words("my mera meri mere our hamara")


def _is_time_next(words: Sequence[_Said], row: range) -> bool:
    return row[-1] + 1 < len(words) and words[row[-1] + 1].word in _CLOCK_AFTER


def _are_two_times(words: Sequence[_Said], row: range) -> bool:
    """ "ten thirty to eleven thirty" and "do teen ya chaar" are times or days, no secret."""
    links = [at for at in row if not words[at].digits]
    if len(links) != 1 or words[links[0]].word not in _CHOICES:
        return False
    sides = (range(row[0], links[0]), range(links[0] + 1, row[-1] + 1))
    return all(_is_time_said([words[at].value for at in side]) for side in sides)


def _is_time_said(values: Sequence[int | None]) -> bool:
    match values:
        case [int(one)]:
            return 1 <= one <= 31
        case [int(one), int(two)]:
            is_day = one in (20, 30) and 1 <= two <= 9 and one + two <= 31
            is_hour = 1 <= one <= 12 and two in (15, 30, 45)
            return is_day or is_hour or (1 <= one <= 12 and two == one + 1)
        case [int(one), 40, 5]:
            return 1 <= one <= 12
    return False


def _refuse_unclear_rows(
    words: Sequence[_Said], joined: Sequence[bool], rows: Sequence[range]
) -> None:
    """A long number with a riddle inside, or one that is spread over the whole message."""
    for one, other in pairwise(rows):
        middle = one[-1] + 1
        alone = other[0] - middle == 1 and all(joined[one[-1] : other[0]])
        digits = sum(words[at].digits for at in (*one, *other))
        if alone and digits > _SAFE_DIGITS and not _is_ordinary(words[middle].word):
            raise _Refused("number_unclear")
    secret = [row for row in rows if _is_secret_row(words, joined, row)]
    left = [
        row
        for row in rows
        if row not in secret and not _is_time_next(words, row) and not _are_two_times(words, row)
    ]
    # "ek" and "do" have too many other uses to count here.
    loose = [words[at] for row in left for at in row if (words[at].value or 0) > 2]
    limit = _SAFE_DIGITS + 1 if len(secret) == 0 else 3  # with a secret row it may be its rest
    if sum(word.digits for word in loose if word.in_words) > limit:
        raise _Refused("number_unclear")


class _Common:
    """Common names or cities, found in any script, with an ending or with one typing error."""

    def __init__(self, names: frozenset[str]) -> None:
        self._names = names
        sounds = {_sound(name) for name in names}
        self._sounds = {sound for sound in sounds if len(sound) >= 4}
        self._beginnings = tuple(sound for sound in sounds if len(sound) >= 5)
        self._long = [name for name in names if len(name) >= 7]

    def __contains__(self, word: _Word) -> bool:
        return (
            word.folded in self._names
            or word.sound in self._sounds
            or word.sound.startswith(self._beginnings)
            or any(
                word.folded[0] == name[0]
                and abs(len(word.folded) - len(name)) <= 1
                and _distance(word.folded, name) <= 1
                for name in self._long
            )
        )


_COMMON_NAMES = _Common(_NAMES)
_COMMON_CITIES = _Common(_CITIES)


def _cue(phrases: str) -> re.Pattern[str]:
    """Whole phrases, separated by commas, for a line of folded words."""
    folded = {" ".join(_folded(word) for word in phrase.split()) for phrase in phrases.split(",")}
    longest_first = sorted(folded, key=len, reverse=True)
    return re.compile(rf"(?:^|(?<= ))(?:{'|'.join(map(re.escape, longest_first))})(?= |$)")


# A cue and the words after it. The cue itself belongs to the place.
_HOUSE_CUE = _cue(
    "house no, house number, house, h no, hno, h . no, h . no ., flat no, flat number, flat, flat "
    "no ., house no ., plot no ., plot no, plot, door no, d no, shop no, room no, ward no, ward, "
    "block, sector, phase, wing, tower no, tower, gali no, gali number, lane no, street no, cross, "
    "gate no, gate number, exit no, platform no, makan no, makan number, makaan no, makaan number, "
    "makan, makaan, villa no, floor, मकान नंबर, मकान नं, मकान, फ्लैट नंबर, फ्लैट, प्लॉट नंबर, "
    "प्लॉट, सेक्टर, ब्लॉक, गली नंबर, हाउस नंबर, वार्ड, வீட்டு எண், கதவு எண், கதவு நம்பர், பிளாட் "
    "நம்பர், பிளாட், ஃப்ளாட், பிளாக், செக்டர், வார்டு"
)
# After these a number is a number, also in "gate no 3 ke samne".
_NUMBERED_CUE = re.compile(
    r"(?:^|(?<= ))(?:\S+ )?(?:no|number|नंबर|नं|எண்|நம்பர்)(?: \.)?(?= \d+(?: |$))"
)
_NEAR_CUE = _cue(
    "near, near by, nearby, near to, opp, opp ., opposite, opposite to, behind, beside, next to, "
    "in front of, adjacent to, close to, across from, नियर, நியர்"
)
# A cue and the words after it. The cue stays, because it says what the customer wants.
_ADDRESS_CUE = _cue(
    "address, adress, addres, addr, new address, address is, location, location is, landmark, "
    "landmark is, pata, live in, live at, living in, living at, stay in, stay at, staying in, "
    "staying at, shifted to, moved to, located at, located in, come to, deliver to, send to, bring "
    "to, reach at, पता, एड्रेस, लैंडमार्क, முகவரி, அட்ரஸ், லேண்ட்மார்க், mugavari, mukavari, "
    "vilasam"
)
# The words before these: "mandir ke paas", "suresh nagar me rehta hu", "salem la irukken".
_BESIDE_CUE = _cue(
    "ke paas, ke pas, k paas, k pas, ke samne, ke saamne, ke piche, ke peeche, ke pichhe, ke "
    "bagal, ke side, ke upar, ke neeche, ke niche, ke nazdeek, ke pass, के पास, के सामने, के पीछे, "
    "के बगल, के ऊपर, के नीचे, के नजदीक, அருகில், அருகே, பக்கத்தில், பக்கத்துல, எதிரில், எதிரே, "
    "எதிர்ல, பின்னால், பின்புறம், pakkathula, pakathula, pakkathil, pakkathla, arugil, arugula, "
    "ethirla, edhirla, ethire, edhire"
)
_LIVES_CUE = re.compile(
    r"(?:^|(?<= ))(?:shift ho|"
    r"(?:wala|wale|wali|वाला|वाले|वाली) (?:ghar|address|flat|office|jagah|घर|पते|जगह)|"
    r"(?:me|mein|main|m|par|pe|में|मे|पर) (?:hi )?(?:rehta|rehti|rehte|rahta|rahti|rahte|"
    r"shift|hu|hoon|hun|रहता|रहती|रहते|शिफ्ट|हूं)|la iruken|la irukken|la irukkom)(?= |$)"
)
_TAMIL_LIVES = re.compile(r"iruk+(?:en|om|iren)|இருக்கேன்|இருக்கிறேன்|இருக்கோம்|இருக்கிறோம்")
_TAMIL_IN = re.compile(r"(\w{3,})la|([\u0b80-\u0bff]{3,}?)(?:ல|ல்|லே)")

# "peepal ka ped", "gupta ki dukan"
_OWNED_CUE = re.compile(
    r"(?:^|(?<= ))(?:ka|ki|ke|का|की|के) (?:ghar|ped|makan|makaan|dukan|dukaan|shop|mandir|masjid|"
    r"school|hotel|dhaba|khet|clinic|office|घर|पेड़|मकान|दुकान|मंदिर|मस्जिद|स्कूल|होटल)(?= |$)"
)
_ITS_CUE = _cue("its, it is, it s, thats")
_ORDER_CUE = _cue(
    "awb, awb no, awb number, order id, order no, order number, tracking id, tracking no, "
    "tracking number, docket no, invoice no, ref no, reference no, otp, otp is, password, token"
)
_CALLED_CUE = _cue(
    "my name, my name is, name, name is, name's, mera naam, mera name, naam, myself, i am, im, "
    "this is, this's, receiver's, "
    "regards, warm regards, yours, ask for, contact person, receiver name, receiver, c / o, s / o, "
    "d / o, w / o, care of, mr, mrs, ms, miss, dr, shri, shree, smt, mr ., mrs ., ms ., dr ., मेरा "
    "नाम, नाम, श्री, श्रीमती, डॉ, என் பெயர், என் பேர், என் பேரு, என்னோட பெயர், என்னோட பேர், பெயர், "
    "பேர், திரு, திருமதி, en peyar, en peyer, en peru, en per, en paeru, ennoda peru, ennoda "
    "peyar, peyar, insta, insta id, instagram, instagram id, telegram, telegram id, facebook, "
    "facebook id, twitter, twitter id, snapchat, snapchat id"
)
# "Zubin mera naam hai", "Zubin is my name": the name can stand in front as well.
_OWN_NAME_CUE = _cue(
    "my name, the name, mera naam, mera name, मेरा नाम, मेरा नेम, என் பெயர், என் பேர், என் பேரு, "
    "என்னோட பெயர், என்னோட பேர், என்னோட பேரு, en peyar, en peyer, en peru, en per, en paeru, "
    "ennoda peru, ennoda peyar, ennoda per"
)
_GIVE_TO_CUE = _cue(
    "give to, give it to, hand to, hand over to, hand it to, handover to, hand it over to, "
    "leave with, leave it with, talk to, speak to, contact, ask, tell, inform"
)
_WITH_KIN_CUE = re.compile(
    r"(?:^|(?<= ))(?:mera|meri|mere|my|hamare|hamara|hamari|en|enga|मेरा|मेरी|मेरे|हमारे|என்|எங்க) "
    r"(?:bhai|bhaiya|behen|behan|beta|beti|pati|patni|wife|husband|brother|sister|son|daughter|"
    r"mother|father|uncle|aunty|aunt|dost|friend|padosi|neighbour|neighbor|cousin|roommate|"
    r"thambi|anna|akka|thangachi|manaivi|kanavar|payyan|ponnu|भाई|भैया|बहन|बेटा|बेटी|पति|पत्नी|दोस्त|"
    r"पड़ोसी|தம்பி|அண்ணன்|அண்ணா|அக்கா|தங்கச்சி|மனைவி|கணவர்|மகன்|மகள்|நண்பர்)(?= |$)"
)
_AFTER_KIN = _words("ko lega legi le lenge ka ke ki se hai will is ko, को लेगा लेगी ले है से வாங்கிப்பாங்க")
_NAME_END_CUE = re.compile(
    r"(?:^|(?<= ))(?:naam (?:hai|se|pe|par)|name (?:hai|se|pe|par)|नाम (?:है|से)|speaking|"
    r"bol ?(?:raha|rahi|rha|rhi)|baat kar (?:raha|rahi)|बोल (?:रहा|रही)|பேசுறேன்|பேசுகிறேன்|"
    r"pesuren|pesaren|pesren|"
    # Alone, "bhai" and "sir" only address us. With a small word after them they follow a name.
    r"(?:ji|bhai|bhaiya|bhaiyya|bhayya|uncle|aunty|anna|akka|sir|saab|sahab|saheb) "
    r"(?:ko|se|ka|ke|ki|ne|hai|ghar|lega|legi|kitta)|"
    r"(?:जी|भाई|भैया|साहब) (?:को|से|का|के|की|ने|है|लेगा|लेगी)|(?:அண்ணா|சார்)(?:கிட்ட|கிட்டே)|"
    r"se (?:puch|pucho|pooch|poocho|baat|mil|milo|milna)|से (?:पूछ|पूछो|बात|मिल)|"
    r"(?:nu|னு) (?:oruthar|oruthan|oruvar|peru|per|ஒருத்தர்|ஒருவர்|பேர்)|"
    r"ko (?:de|dena|dedo|dede|dedena|do|dijiye|call|phone|bol|bolo|bata|batao|pakda)|"
    r"को (?:दे|देना|दो|दीजिए|दीजिये|बोल|बता|फोन|कॉल)|"
    r"ke haath|के हाथ|kitta|kitte|கிட்ட|கிட்டே|"
    r"lega|legi|lenge|lelega|lelegi|le lega|le legi|receive kar\w*|collect kar\w*|"
    r"लेगा|लेगी|ले लेगा|ले लेगी|"
    r"will (?:collect|receive|take|pick)|vaangi\w+|வாங்கி\S+)(?= |$)"
)
_I_AM = re.compile(r"(?:^|(?<= ))(?:main|mai|mein|naan|nan|मैं|நான்)(?= )")
_I_AM_END = _words("hu hoon hun hun bol baat speaking here हूं बोल than thaan dhaan தான்")
_HERE_CUE = _cue("here, this side, hoon, hu, hun, हूं")
_WITH_ENDING = re.compile(
    r"(\w{3,})kitt?[ae]|([\u0b80-\u0bff]{2,})(?:கிட்ட|கிட்டே|யிடம்|ிடம்)|(\w{3,}[^i\W])ji"
)
_WHEN_KINDS = frozenset({Kind.DAY, Kind.SLOT, Kind.YES, Kind.NO, Kind.NAHI, Kind.NOT, Kind.MOVE})
_LINKERS = _words("is hai h hain : - = , @ ka है தான் ku")
_BEFORE_NAME_CUE = _LINKERS | _words("to toh hi thaan than dhaan தான் ही तो")
_DASHES = frozenset("-~–—")
_WIDTH = re.compile(r"\d+(?:ft|feet|foot)")  # "50ft road"
_NAME_LIMIT = 3
_PLACE_LIMIT = 4


# --- Step 5: the message as a row of words, each with or without a label


@dataclass(frozen=True, slots=True)
class _Token:
    said: _Word
    start: int
    end: int
    kind: str
    starts: bool  # a sentence starts here

    @property
    def text(self) -> str:
        return self.said.text

    @property
    def word(self) -> str:
        return self.said.folded


_TOKEN = re.compile(
    rf"""
    (?P<mask>\[(?:PHONE|EMAIL|LINK|PIN|ADDRESS|NAME|ID)\])
    |(?P<when>(?<!\d){_WHEN.pattern}|{_ALNUM}*\d{_LETTER}+|{_LETTER}+\d{_ALNUM}*)
    |(?P<number>\d+)
    |(?P<initial>(?<!\w)[A-Z]\.(?=\s?[A-Z]))
    |(?P<word>{_LETTER}+(?:['’]{_LETTER}+)*)
    |(?P<comma>,)
    |(?P<newline>\n)
    |(?P<break>[.!?;।]+)
    |(?P<sign>\S)
    """,
    re.VERBOSE,
)


class _Line:
    def __init__(self, text: str) -> None:
        self._text = text
        self.tokens: list[_Token] = []
        starts = True
        for found in _TOKEN.finditer(text):
            kind = found.lastgroup or "sign"
            self.tokens.append(_Token(_word(found[0]), found.start(), found.end(), kind, starts))
            starts = kind in ("break", "newline") or (starts and kind == "sign")
        self.labels: list[Label | None] = [
            _label_of(token.text) if token.kind == "mask" else None for token in self.tokens
        ]
        self._joined, self._starts = "", []
        for token in self.tokens:
            self._starts.append(len(self._joined))
            self._joined += ("¶" if token.kind == "newline" else token.word.replace(" ", "")) + " "
        self._joined = self._joined.rstrip()
        # Without a single small letter, a capital says nothing.
        self._capitals_count = any(char.islower() for char in text)
        inside = [t for i, t in enumerate(self.tokens) if self.is_known(i) and not t.starts]
        large = sum(token.text[0].isupper() for token in inside)
        self._every_word_is_large = large > len(inside) / 2

    # What a word is

    def is_known(self, at: int) -> bool:
        return self.tokens[at].kind == "word" and self.tokens[at].said.ordinary

    def is_place(self, at: int) -> bool:
        return self.tokens[at].word in _PLACE_NOUNS

    def is_free(self, at: int) -> bool:
        """An unknown word without a label: slang, a name or a place."""
        token = self.tokens[at]
        return (
            token.kind == "word"
            and self.labels[at] is None
            and not token.said.ordinary
            and token.word not in _PLACE_NOUNS
            and not (self.word(at + 1) in _CLOCK_AFTER and _said_value(token.text) is not None)
        )

    def is_large(self, at: int) -> bool:
        """Written with a capital that means something."""
        token = self.tokens[at]
        return self._capitals_count and token.kind == "word" and token.text[0].isupper()

    def is_odd_large(self, at: int) -> bool:
        """A known word with a capital inside a sentence, as in "New Market"."""
        return (
            self.labels[at] is None
            and self.is_large(at)
            and not self._every_word_is_large
            and not self.tokens[at].starts
            and len(self.tokens[at].text) > 1
            and not re.fullmatch("[A-Z]+", self.tokens[at].text)
            and self.tokens[at].word not in _TIME_AFTER
        )

    def is_time(self, at: int) -> bool:
        """Whether a number is a day or an hour. "12" before "gandhi road" is not."""
        token = self.tokens[at]
        if _WIDTH.fullmatch(token.word):
            return False
        if token.kind == "when" and (":" in token.text or re.search(_LETTER, token.text)):
            return True
        after = self.tokens[at + 1].word if at + 1 < len(self.tokens) else ""
        before = self.tokens[at - 1].word if at else ""
        return after in _TIME_AFTER or before in _TIME_BEFORE or before in _TIME_AFTER - _GLUE

    def is_house_number(self, at: int) -> bool:
        kind = self.tokens[at].kind
        return self.labels[at] is None and kind in ("number", "when") and not self.is_time(at)

    # Finding and marking

    def find(self, cue: re.Pattern[str]) -> Iterable[tuple[int, int]]:
        """The first token of each match, and the first token after it."""
        for found in cue.finditer(self._joined):
            first = self._starts.index(found.start())
            yield first, first + found[0].count(" ") + 1

    def mark(self, places: Iterable[int], label: Label) -> None:
        for at in places:
            self.labels[at] = label

    def take(self, at: int, step: int, wanted: Callable[[int], bool], limit: int) -> list[int]:
        """The wanted tokens in one direction. More unknown words than the limit: we are lost."""
        taken: list[int] = []
        while 0 <= at < len(self.tokens) and (wanted(at) or self.tokens[at].text in "-/#&"):
            taken.append(at)
            at += step
        while taken and self.tokens[taken[-1]].kind == "sign":
            taken.pop()
        if sum(self.is_free(each) for each in taken) > limit:
            raise _Refused("name_unclear" if limit == _NAME_LIMIT else "address_unclear")
        return taken

    def word(self, at: int) -> str:
        return self.tokens[at].word if 0 <= at < len(self.tokens) else ""

    def after_linkers(self, at: int) -> int:
        while at < len(self.tokens) and self.tokens[at].word in _LINKERS:
            at += 1
        return at

    def text(self) -> str:
        """The message with one placeholder for each labelled stretch."""
        out, copied, at = "", 0, 0
        while at < len(self.tokens):
            label = self.labels[at]
            if label is None:
                at += 1
                continue
            last = at
            for after in range(at + 1, len(self.tokens)):
                if self.labels[after] == label:
                    last = after
                elif self.labels[after] or self.tokens[after].kind in ("word", "number", "when"):
                    break
            out += f"{self._text[copied : self.tokens[at].start]} [{label}] "
            copied, at = self.tokens[last].end, last + 1
        joined = " ".join((out + self._text[copied:]).split())
        return re.sub(r"\] (?=[,.!?;:।])", "]", joined)


def _label_of(mask: str) -> Label:
    for label in ("PHONE", "EMAIL", "LINK", "PIN", "ADDRESS", "NAME", "ID"):
        if mask == f"[{label}]":
            return label
    raise AssertionError("the token pattern knows no other mask")


# --- Step 6: what we know about this customer


def _secret_words(text: str) -> list[_Word]:
    plain = normalize(unicodedata.normalize("NFKC", text))
    return [_word(found) for found in re.findall(rf"{_ALNUM}+", plain)]


def _mark_known(line: _Line, known: Known) -> None:
    name = _secret_words(known.name or "")
    _mark_each(line, [w for w in name if len(w.text) > 1 and w.folded not in _TITLES], "NAME")
    _mark_details(line, known.brand or "", "ID")
    for place in known.places:
        _mark_details(line, place, "ADDRESS")


def _mark_details(line: _Line, secret: str, label: Label) -> None:
    words = _secret_words(secret)
    _mark_phrase(line, words, label)
    own = [w for w in words if len(w.text) > 2 and not w.ordinary and not _is_generic(w.text)]
    _mark_each(line, own, label)
    numbers = {w.text for w in words if w.text.isdigit() and len(w.text) < 3}
    for at, token in enumerate(line.tokens):
        if token.text in numbers and line.is_house_number(at):
            line.labels[at] = label


def _is_generic(word: str) -> bool:
    return fold(word) in _PLACE_NOUNS or not re.search(_LETTER, word)


def _mark_each(line: _Line, secrets: Sequence[_Word], label: Label) -> None:
    for at, token in enumerate(line.tokens):
        if token.kind == "word" and any(_same_word(token.said, secret) for secret in secrets):
            line.labels[at] = label
    for secret in secrets:
        if len(secret.text) >= 4:
            _mark_spelled(line, secret.folded, label)


def _mark_spelled(line: _Line, secret: str, label: Label) -> None:
    """ "r a h u l" and "rah-ul": pieces that together are exactly the secret word."""
    for first, token in enumerate(line.tokens):
        if token.kind not in ("word", "initial"):
            continue
        pieces, at = "", first
        while at < len(line.tokens) and line.tokens[at].kind in (
            "word",
            "initial",
            "sign",
            "break",
        ):
            if line.tokens[at].kind in ("word", "initial"):
                pieces += line.tokens[at].word.strip(".")
            if not secret.startswith(pieces):
                break
            if pieces == secret:
                line.mark(range(first, at + 1), label)
                break
            at += 1


def _mark_phrase(line: _Line, words: Sequence[_Word], label: Label) -> None:
    """Two or more words in the order of a known place, or all of it, even if each is ordinary."""
    spoken = [at for at, t in enumerate(line.tokens) if t.kind in ("word", "number", "when")]
    needed = min(2, len(words))
    for first in range(len(spoken)):
        for start in range(len(words)):
            size = 0
            while (
                first + size < len(spoken)
                and start + size < len(words)
                and _same_word(line.tokens[spoken[first + size]].said, words[start + size])
            ):
                size += 1
            found = spoken[first : first + size]
            telling = [at for at in found if line.tokens[at].word not in _GLUE | _TIME_AFTER]
            if size >= needed and telling and (size > 1 or line.is_place(found[0])):
                line.mark(range(found[0], found[-1] + 1), label)


# --- Step 7: places


def _mark_places(line: _Line) -> None:
    for at, token in enumerate(line.tokens):
        if line.is_free(at) and (
            _GLUED_PLACE.fullmatch(token.word) or token.said in _COMMON_CITIES
        ):
            line.labels[at] = "ADDRESS"
        alone = len(token.text) == 1 and token.text.isupper() and token.text != "I"
        if alone and at + 1 < len(line.tokens) and line.is_house_number(at + 1):
            line.mark((at, at + 1), "ADDRESS")  # "B 17"

    def part(at: int) -> bool:
        return (
            line.labels[at] in ("ADDRESS", "PIN", "ID")
            or line.tokens[at].kind == "initial"
            or line.is_free(at)
            or (line.labels[at] is None and line.is_place(at))
            or line.is_odd_large(at)
            or line.is_house_number(at)
            or (line.labels[at] is None and line.tokens[at].word in _PLACE_ADJECTIVES)
        )

    def part_in_words(at: int) -> bool:
        word = line.tokens[at].word
        counts = _said_value(word) is not None and word not in _WEAK
        said = counts or word in _ORDINALS
        ordinal = re.fullmatch(r"\d+(?:st|nd|rd|th)", word)
        return part(at) or said or bool(ordinal)

    def part_or_letter(at: int) -> bool:  # "m g road"
        return part(at) or bool(re.fullmatch("[a-z]", line.tokens[at].word))

    def names_it(at: int) -> bool:
        """More than a kind of place or a number: "market" names nothing, and "1 st" is a day."""
        generic = line.is_place(at) or line.tokens[at].word in _PLACE_ADJECTIVES
        number = line.tokens[at].kind in ("number", "sign", "when")
        plain = generic or (number and not _WIDTH.fullmatch(line.tokens[at].word))
        return line.is_odd_large(at) or not plain

    for at, token in enumerate(line.tokens[:-1]):
        if token.text == "#" and line.tokens[at + 1].kind in ("number", "when"):
            line.mark((at, at + 1), "ADDRESS")
    for first, after in line.find(_NUMBERED_CUE):
        named = line.tokens[first].word in _NUMBERED_THINGS
        if named or line.is_house_number(after):
            line.mark(range(first, after + 1), "ADDRESS")
    for cue in (_HOUSE_CUE, _NEAR_CUE):
        for first, after in line.find(cue):
            while cue is _NEAR_CUE and line.word(after) in _OWNERS:  # "behind the old temple"
                after += 1
            if taken := line.take(after, 1, part_in_words, _PLACE_LIMIT):
                line.mark([*range(first, after), *taken], "ADDRESS")
    for _, after in line.find(_ADDRESS_CUE):
        line.mark(line.take(line.after_linkers(after), 1, part, _PLACE_LIMIT), "ADDRESS")
    for at, token in enumerate(line.tokens):
        if token.kind == "word" and line.is_place(at):
            numbered = token.word in _NUMBERED
            wanted = part_in_words if numbered else part_or_letter
            taken = line.take(at - 1, -1, wanted, _PLACE_LIMIT)
            if not taken and at and token.word in _NEED_A_NAME and _may_be_a_name(line, at - 1):
                taken = [at - 1, *line.take(at - 2, -1, part, _PLACE_LIMIT)]
                line.mark([at, *taken], "ADDRESS")
            if (numbered and taken) or any(map(names_it, taken)):
                line.mark([at, *taken], "ADDRESS")
    for cue in (_BESIDE_CUE, _OWNED_CUE, _LIVES_CUE):
        for first, after in line.find(cue):
            taken = line.take(first - 1, -1, part, _PLACE_LIMIT)
            if (cue is _BESIDE_CUE and taken) or (cue is _OWNED_CUE and any(map(names_it, taken))):
                line.mark([*range(first, after), *taken], "ADDRESS")
            elif any(map(names_it, taken)):  # "market me hu" names no market
                line.mark(taken, "ADDRESS")
    for at in range(1, len(line.tokens)):
        home = _TAMIL_IN.fullmatch(line.tokens[at - 1].word)
        lives = _TAMIL_LIVES.fullmatch(line.tokens[at].word)
        if home and lives and line.is_free(at - 1) and not _is_ordinary(home[1] or home[2]):
            line.labels[at - 1] = "ADDRESS"
    _grow_places(line, part)


def _may_be_a_name(line: _Line, at: int) -> bool:
    """An ordinary word that can also be a street's name. A day or a "my" cannot."""
    word = line.tokens[at].word
    says_when = any(mark.kind in _WHEN_KINDS for mark in read(word).marks)
    return line.is_known(at) and word not in _OWNERS | _GLUE and not says_when


def _grow_places(line: _Line, part: Callable[[int], bool]) -> None:
    """Add what touches an address. An unknown small word there could be either, so refuse."""
    waiting = [at for at, label in enumerate(line.labels) if label == "ADDRESS"]
    while waiting:
        here = waiting.pop()
        for step in (-1, 1):
            at = here + step
            while 0 <= at < len(line.tokens) and line.tokens[at].text in "-/#&":
                at += step
            if not 0 <= at < len(line.tokens) or line.labels[at] == "ADDRESS":
                continue
            if line.tokens[at].kind in ("comma", "newline"):
                clause = _clause(line, at + step, step)
                if clause and all(part(each) for each in clause):
                    waiting += [each for each in clause if line.labels[each] != "ADDRESS"]
                    line.mark(clause, "ADDRESS")
                elif clause and line.is_free(clause[0]):
                    raise _Refused("address_unclear")
            elif line.is_free(at) and not line.is_large(at):
                raise _Refused("address_unclear")
            elif part(at):
                line.labels[at] = "ADDRESS"
                waiting.append(at)


def _clause(line: _Line, at: int, step: int) -> list[int]:
    clause: list[int] = []
    while 0 <= at < len(line.tokens) and line.tokens[at].kind not in ("comma", "newline", "break"):
        clause.append(at)
        at += step
    return clause


# --- Step 8: names


def _mark_names(line: _Line) -> None:
    def part(at: int) -> bool:
        return line.labels[at] == "NAME" or line.tokens[at].kind == "initial" or line.is_free(at)

    def after(at: int, limit: int = _NAME_LIMIT) -> list[int]:
        """The name after a cue. If it has capitals, it ends where they end."""
        taken = line.take(at, 1, part, limit)
        if taken and line.is_large(taken[0]):
            small = [i for i in taken if line.is_free(i) and not line.is_large(i)]
            taken = [i for i in taken if not small or i < small[0]]
        return taken

    def before(at: int) -> list[int]:
        return line.take(at, -1, part, _NAME_LIMIT)

    for _, end in line.find(_ORDER_CUE):
        at = line.after_linkers(end)
        if at < len(line.tokens) and line.is_free(at):
            line.labels[at] = "ID"
    for cue in (_CALLED_CUE, _GIVE_TO_CUE):
        for _, end in line.find(cue):
            line.mark(after(line.after_linkers(end)), "NAME")
    for first, end in line.find(_OWN_NAME_CUE):
        if not after(line.after_linkers(end)):
            at = first - 1
            while line.word(at) in _BEFORE_NAME_CUE:
                at -= 1
            line.mark(before(at), "NAME")
    for _, end in line.find(_WITH_KIN_CUE):
        taken = after(end)
        beyond = taken[-1] + 1 if taken else end
        if beyond >= len(line.tokens) or line.tokens[beyond].word in _AFTER_KIN:
            line.mark(taken, "NAME")
    for _, end in line.find(_I_AM):
        taken = line.take(end, 1, part, len(line.tokens))
        beyond = taken[-1] + 1 if taken else end
        ends = beyond < len(line.tokens) and line.tokens[beyond].word in _I_AM_END
        if ends and len(taken) <= _NAME_LIMIT:
            line.mark(taken, "NAME")
    for _, end in line.find(_ITS_CUE):
        taken = after(end)
        beyond = taken[-1] + 1 if taken else end
        ends = beyond >= len(line.tokens) or line.tokens[beyond].word in _I_AM_END
        if ends or line.tokens[beyond].kind in ("comma", "break", "newline"):
            line.mark(taken, "NAME")
    for first, _ in line.find(_NAME_END_CUE):
        line.mark(before(first - 1), "NAME")
    for first, _ in line.find(_HERE_CUE):
        taken = before(first - 1)
        if taken and line.tokens[taken[-1]].starts:
            line.mark(taken, "NAME")
    for at, token in enumerate(line.tokens):
        ending = _WITH_ENDING.fullmatch(token.word)
        stem = next(filter(None, ending.groups()), "") if ending else ""
        if line.is_free(at) and ((stem and not _is_ordinary(stem)) or token.said in _COMMON_NAMES):
            line.labels[at] = "NAME"
            _add_family_name(line, at)
        if token.kind == "word" and len(_squeezed(token.word)) >= 20:
            line.labels[at] = "ID"  # a key or a token without digits
    _mark_signatures(line, part)
    _mark_capitals(line)


def _squeezed(word: str) -> str:
    return re.sub(r"(.)\1+", r"\1", word)


def _add_family_name(line: _Line, at: int) -> None:
    """ "rahul bhattarai aayega": one unknown word right after a lone first name is hidden too."""
    alone = at == 0 or line.labels[at - 1] != "NAME"
    if alone and at + 1 < len(line.tokens) and line.is_free(at + 1):
        line.labels[at + 1] = "NAME"


def _mark_signatures(line: _Line, part: Callable[[int], bool]) -> None:
    """ "- Rahul" at the end, a line of its own, or a last sentence that is only a name."""
    rows = [at for at, token in enumerate(line.tokens) if token.kind == "newline"]
    edges = [-1, *rows, len(line.tokens)]
    for start, end in pairwise(edges):
        first = start + 1
        dashes = [at for at in range(first, end) if line.tokens[at].text in _DASHES]
        spaced = [at for at in dashes if at == first or _gap_before(line, at)]
        breaks = [at for at in range(first, end - 1) if line.tokens[at].kind == "break"]
        if spaced and _is_name_like(line, range(spaced[-1] + 1, end), part):
            line.mark(range(spaced[-1] + 1, end), "NAME")
        elif rows and _is_name_like(line, range(first, end), part):
            line.mark(range(first, end), "NAME")
        elif breaks and end == len(line.tokens):
            tail = [at for at in range(breaks[-1] + 1, end) if line.tokens[at].kind != "break"]
            if _is_name_like(line, tail, part) and all(line.is_large(at) for at in tail):
                line.mark(tail, "NAME")


def _gap_before(line: _Line, at: int) -> bool:
    return line.tokens[at - 1].end < line.tokens[at].start


def _is_name_like(line: _Line, places: Sequence[int], part: Callable[[int], bool]) -> bool:
    return 0 < len(places) <= _NAME_LIMIT and all(part(at) for at in places)


def _mark_capitals(line: _Line) -> None:
    """One unknown word with a capital inside a sentence may be a name. Several are a riddle."""
    at = 0
    while at < len(line.tokens):
        if not (line.is_free(at) and line.is_large(at)):
            at += 1
            continue
        run = line.take(at, 1, lambda i: line.is_free(i) and line.is_large(i), len(line.tokens))
        last = run[-1]
        beyond = line.tokens[last + 1].text if last + 1 < len(line.tokens) else ""
        beside = {line.labels[i] for i in (at - 1, last + 1) if 0 <= i < len(line.tokens)}
        if "NAME" in beside or beyond == ":":
            line.mark(run, "NAME")
        elif len(run) > 1:
            raise _Refused("name_unclear")
        elif not line.tokens[at].starts and len(line.tokens[at].text) > 1:
            line.mark(run, "NAME")
        at = last + 1
    for at in reversed(range(len(line.tokens) - 1)):
        if line.tokens[at].kind == "initial" and line.labels[at + 1] is not None:
            line.labels[at] = line.labels[at + 1]


# --- Step 9: is the rest safe, and does it still say something?


def _settle(line: _Line) -> None:
    _join_places(line)
    loose = sum(
        len(token.text)
        for token, label in zip(line.tokens, line.labels, strict=True)
        if label is None and token.kind == "number"
    )
    if loose > _SAFE_DIGITS + 1:  # a phone number spread over the sentence
        raise _Refused("number_unclear")
    masked = any(line.labels)
    telling = [
        token
        for token, label in zip(line.tokens, line.labels, strict=True)
        if label is None
        and (token.kind == "when" or (token.kind == "word" and token.word not in _HOLLOW))
    ]
    if not telling and (masked or not any(t.kind in ("word", "number") for t in line.tokens)):
        raise _Refused("nothing_left")


def _join_places(line: _Line) -> None:
    """Parts with only small words between them are one address. Two addresses are too much."""
    places = [at for at, label in enumerate(line.labels) if label == "ADDRESS"]
    for one, other in pairwise(places):
        between = range(one + 1, other)
        small = all(
            line.labels[at] is None
            and (line.tokens[at].word in _GLUE or line.tokens[at].kind in ("sign", "comma"))
            for at in between
        )
        if not small:
            raise _Refused("address_unclear")
        line.mark(between, "ADDRESS")
