"""Remove personal details from short courier remarks before they are stored in the open."""

import re

_LIMIT = 300
# From the start of a word only. Every start in a long word would take too long.
_EMAIL = r"(?<!\S)[^\s@]+(?:@\S+(?:\s?\.\s?[a-z]{2,}\b)?|\s?@\s?[^\W\d][^\s.]*\s?\.\s?\w+)|@\S+"
_LINK = r"https?://\S+"
# "9876.543.210", "(987) 654/3210", "+91_98765,43210": up to three signs between two digits.
_DIGITS = r"[+(\[]{0,2}\d(?:[\s().,/\\_\[\]|*·•\-‐‑‒–—]{0,3}\d){3,}"
_CONTACT = re.compile(rf"{_EMAIL}|{_LINK}|(?P<digits>{_DIGITS})", re.IGNORECASE)
# "24/12", "24.12.2026", "10.30" and "10.30 - 12.30" are no numbers of a person.
_DAY = r"(?:0?[1-9]|[12]\d|3[01])[/.](?:0?[1-9]|1[0-2])(?:[/.](?:20)?\d\d)?"
_CLOCK = r"(?:[01]?\d|2[0-3])\.[0-5]\d"
_WHEN = re.compile(rf"(?:{_DAY}|{_CLOCK})(?:[\s\-–—]{{1,3}}(?:{_DAY}|{_CLOCK}))?")


def mask_remark(raw: str | None, *, known: list[str | None]) -> str | None:
    """`known` holds the customer's own name and address, so their words are hidden too."""
    if raw is None:
        return None
    text = _CONTACT.sub(_hide, raw)
    words = {word for value in known for word in re.findall(r"\w{3,}", value or "")}
    if words:
        pattern = "|".join(re.escape(word) for word in sorted(words, key=len, reverse=True))
        text = re.sub(rf"\b(?:{pattern})\b", "[hidden]", text, flags=re.IGNORECASE)
    return text[:_LIMIT]


def _hide(found: re.Match[str]) -> str:
    is_time = found["digits"] is not None and _WHEN.fullmatch(found[0]) is not None
    return found[0] if is_time else "[hidden]"
