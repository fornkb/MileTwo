"""Describe the shape of a TMS response without repeating its values."""

import re
from datetime import date, datetime
from typing import Any

# Only these fields may show their literal value, and only when it looks like an enum.
_ENUM_FIELDS = frozenset(
    {
        "code",
        "error",
        "event",
        "language",
        "mode",
        "payment_mode",
        "preferred_language",
        "reason_code",
        "slot",
        "status",
        "type",
    }
)
_ENUM_VALUE = re.compile(r"[A-Za-z][A-Za-z_.\- ]{0,39}")
_ISO_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")
_MESSAGE_FIELDS = frozenset({"detail", "error", "message"})


def _string_shape(field: str, value: str) -> str:
    if field in _ENUM_FIELDS and _ENUM_VALUE.fullmatch(value):
        return f"str = {value}"
    if field in _MESSAGE_FIELDS:
        return f"str = {scrub_message(value)}"
    if value.isdigit():
        return f"str({len(value)} digits)"
    try:
        if len(value) == 10:
            date.fromisoformat(value)
            return "str(date)"
        parsed = datetime.fromisoformat(value)
        return f"str(datetime, offset {parsed.strftime('%z') or 'missing'})"
    except ValueError:
        return "str(empty)" if value == "" else "str"


def _mask_token(match: re.Match[str]) -> str:
    token = match.group()
    if _ISO_DATE.fullmatch(token) or (token.isdigit() and len(token) < 4):
        return token
    return "<id>"


def scrub_message(text: str) -> str:
    """Error text we want to quote. Links go, and so does every word with a digit in it,
    except ISO dates and numbers below 1000."""
    without_links = re.sub(r"https?://\S+", "<url>", text)
    return re.sub(r"[\w-]*\d[\w-]*", _mask_token, without_links)[:160]


def _merge(shapes: list[Any]) -> Any:
    """Combine item shapes, so a page of rows reads as one row with its alternatives."""
    if not shapes:
        return "none"
    if all(isinstance(item, dict) for item in shapes):
        names = dict.fromkeys(name for item in shapes for name in item)
        return {name: _merge([item.get(name, "absent") for item in shapes]) for name in names}
    return " | ".join(sorted({str(item) for item in shapes}))


def shape(value: Any, field: str = "") -> Any:
    match value:
        case dict():
            return {str(key): shape(item, str(key)) for key, item in value.items()}
        case list():
            return {"list_length": len(value), "items": _merge([shape(v, field) for v in value])}
        case str():
            return _string_shape(field, value)
        case bool() | None:
            return repr(value)
        case _:
            return type(value).__name__
