"""Is it clear which address the customer means?

"14 Lotus Enclave is my old address" and "not Flat 12 but Flat 14" hold an address that must not
be used. Such sentences have endless forms, so we do not try to sort them out. We take nothing
and ask for the new address. One more question is cheap, a parcel at the old door is not.

Simple corrections ("411045 nahi 411046", "Old address: ... New address: ...") are read by
`address` itself.

Every pattern describes only a short phrase. Whether a number stands before or after it is
compared by position, so the time grows with the length of the message and not faster.
"""

import re
from dataclasses import dataclass

_OLD = (
    r"(?:old|previous|earlier|former|wrong|incorrect|purana|purani|purane|galat|pazhaya|palaya|"
    r"thappana|पुराना|पुराने|पुरानी|गलत|ग़लत|பழைய|தவறான|தப்பான)"
)
_NEW = re.compile(
    r"(?<!\w)(?:new|current|correct|right|now|naya|nayi|naye|sahi|ab|pudhu|pudhiya|ippo|"
    r"नया|नए|नयी|सही|अब|புதிய|புது|சரியான|இப்போ|இப்போது)(?!\w)"
)
_PLACE = (
    r"(?:address|adress|addres|place|location|house|home|one|pincode|pin|pata|ghar|jagah|"
    r"पता|पते|घर|जगह|पिनकोड|முகவரி|இடம்|வீடு|பின்கோடு)"
)
_NUMBER = r"[^\s\d]{0,20}\d"  # every address that matters here has one
_NEAR = r"(?:[^\s.,;!?\-–]{1,20} ){0,3}"  # a few words, but no new sentence
_IT = r"(?: (?:it|this|the|parcel|order|courier)){0,2}"


@dataclass(frozen=True, slots=True)
class _Doubt:
    """A phrase, and where a number has to stand for it to speak of an address."""

    phrase: re.Pattern[str]
    before: bool = False
    after: bool = False
    last: bool = False  # no number may follow, because that would be the new address
    unless_new: bool = False  # "Old address: ... New address: ..." is clear


def _doubt(phrase: str, **where: bool) -> _Doubt:
    return _Doubt(re.compile(rf"(?<!\w)(?:{phrase})"), **where)


_DOUBTS = (
    # Called old or wrong: before the address, or after it
    _doubt(rf"{_OLD} {_PLACE}(?:\s?:\s?| ){_NEAR}{_NUMBER}", unless_new=True),
    _doubt(rf"{_OLD}(?:\s?:\s?{_NEAR}| ){_NUMBER}", unless_new=True),
    _doubt(rf"{_OLD} {_PLACE}(?!\w)", before=True, last=True),
    _doubt(r"(?:not|no longer) (?:my|our|the|correct|right)(?!\w)", before=True),
    # They do not live there any more
    _doubt(
        r"(?:dont|don't|do not|not|no longer) (?:live|stay|living|staying)(?!\w)",
        before=True,
        last=True,
    ),
    _doubt(r"(?:dont|don't|do not|not|no longer) (?:live|stay|living|staying)(?!\w)", after=True),
    _doubt(r"(?:nahi|nahin|nai|नहीं) (?:reh|rah|रह)", before=True),
    _doubt(r"used to (?:live|stay|be)(?!\w)", before=True),
    _doubt(r"used to (?:live|stay|be)(?!\w)", after=True),
    _doubt(rf"(?:moved|shifted|relocated) from {_NEAR}{_NUMBER}"),
    # Nobody should go there, or somebody did by mistake
    _doubt(r"(?:pe|par|pr|me|mein|ko|ku|पर|पे|में|को) (?:mat|nahi|na|मत|नहीं|न) \w", before=True),
    _doubt(r"(?:anuppa|anupa|vara) ?(?:dh|vend)|அனுப்பாத|அனுப்ப வேண்டாம்", before=True),
    _doubt(
        rf"(?:dont|don't|do not|never) (?:go|come|send|deliver|bring){_IT} (?:to|at) "
        rf"{_NEAR}{_NUMBER}"
    ),
    _doubt(rf"(?:went|gone|came) (?:to|at) {_NEAR}{_NUMBER}"),
    # Two of them, and a word that tells one from the other
    _doubt(rf"(?:not|instead of|rather than) {_NEAR}{_NUMBER}", before=True),
    _doubt(rf"(?:or|ya|या|allathu|அல்லது) (?:{_NEAR})\d{{6}}(?!\d)", before=True),
)
_DIGIT = re.compile(r"\d")
_LONE_PIN = re.compile(
    r"(?P<cue>(?:pin|pincode|code|zip|पिन|पिनकोड|பின்கோடு)\S? )?\d{6} "
    rf"{_OLD}(?: (?:hai|h|hain|है))?(?!\w)"
)
_UNIT = r"(flat|house|plot|door|shop|room|makan|फ्लैट|मकान|प्लॉट|வீடு|கதவு)"
_LABEL = r"(?: (?:no|number|nambar|नंबर|எண்))?\.? ?"
_UNITS = re.compile(rf"(?<!\w){_UNIT}{_LABEL}([^\W\d]?\d[\d\w/\-]{{0,8}})")
# Inside a house line these stand between two addresses.
_JOINS = re.compile(
    r"(?<!\w)(?:(?:tha|thi|ab|now|was|not|instead|था|थी|अब|ippo|இப்போ|இப்போது)(?!\w)"
    rf"|(?:se|से) {_NUMBER})"
)
_ANY_NUMBER = re.compile(r"\d+")
_NUMBERED_PART = re.compile(rf"(?:^|, ?){_NUMBER}")


def which_is_unclear(text: str, house: str | None, *, pincodes: int, cities: int) -> bool:
    """`text` as it was written, because "Wrong address! Flat 12" gives the new one.

    `pincodes` and `cities` count the different ones in the message, refused or not.
    """
    line = " ".join((house or "").casefold().split())
    parts = len(_NUMBERED_PART.findall(line))
    if parts > 1 and (pincodes > 1 or cities > 1):
        return True
    if len(_ANY_NUMBER.findall(line)) > 1 and _has_house_between_pincodes(text):
        return True  # "office 22 Rose Villa 411045 me hai lekin 14 Lotus Enclave 400001"
    if _JOINS.search(line) or _holds_two_units(line):
        return True
    lines = text.casefold().replace("’", "'").splitlines()
    folded = " ".join(", ".join(lines).split())
    digits = [found.start() for found in _DIGIT.finditer(folded)]
    if not digits:
        return False
    first, last = digits[0], digits[-1]
    if house and (pin := _LONE_PIN.search(folded)) and not pin["cue"] and last < pin.end():
        return True  # "Flat 12, Pune 411045 galat hai": the pincode, or all of it?
    return any(_speaks(doubt, folded, first, last) for doubt in _DOUBTS)


def _has_house_between_pincodes(text: str) -> bool:
    numbers = _ANY_NUMBER.findall(text)
    pins = [at for at, number in enumerate(numbers) if len(number) == 6]
    return len(pins) > 1 and pins[-1] - pins[0] >= len(pins)


def _speaks(doubt: _Doubt, text: str, first: int, last: int) -> bool:
    for found in doubt.phrase.finditer(text):
        if doubt.before and first >= found.start():
            continue
        if doubt.after and last < found.end():
            continue
        if doubt.last and last >= found.end():
            continue
        if doubt.unless_new and _NEW.search(text):
            continue
        return True
    return False


def _holds_two_units(line: str) -> bool:
    """ "Flat 12, Flat 14". But "Flat 302, House 7" is one address."""
    numbers: dict[str, str] = {}
    return any(numbers.setdefault(unit, number) != number for unit, number in _UNITS.findall(line))
