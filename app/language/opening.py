"""The language of the first message, before the customer has written anything."""

from app.language.types import Language

_HINDI_CITIES = {"lucknow", "patna", "लखनऊ", "पटना"}
_TAMIL_CITIES = {"chennai", "coimbatore", "சென்னை", "கோயம்புத்தூர்"}


def opening_language(preferred: str | None, city: str | None) -> tuple[Language, Language | None]:
    """The main language, and the language of one short extra line when we are only guessing."""
    place = (city or "").strip().casefold()
    match (preferred or "").strip().casefold():
        case "ta":
            return Language.TAMIL, None
        case "en":
            return Language.ENGLISH, None
        case "hi":
            return (Language.HINDI if place in _HINDI_CITIES else Language.HINGLISH), None
    if place in _TAMIL_CITIES:
        return Language.TAMIL, Language.ENGLISH
    if place in _HINDI_CITIES:
        return Language.HINDI, Language.ENGLISH
    return Language.ENGLISH, Language.HINGLISH
