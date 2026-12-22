"""Remove personal details from short courier remarks before they are stored in the open."""

import re

_LIMIT = 300
_CONTACT = re.compile(r"\S+@\S+|https?://\S+|\d(?:[\s\-]?\d){3,}")


def mask_remark(raw: str | None, *, known: list[str | None]) -> str | None:
    """`known` holds the customer's own name and address, so their words are hidden too."""
    if raw is None:
        return None
    text = _CONTACT.sub("[hidden]", raw)
    words = {word for value in known for word in re.findall(r"\w{3,}", value or "")}
    if words:
        pattern = "|".join(re.escape(word) for word in sorted(words, key=len, reverse=True))
        text = re.sub(rf"\b(?:{pattern})\b", "[hidden]", text, flags=re.IGNORECASE)
    return text[:_LIMIT]
