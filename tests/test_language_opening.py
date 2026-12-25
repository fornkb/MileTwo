"""Which language the first message uses."""

import pytest

from app.language.opening import opening_language
from app.language.types import Language

EN, HI, HINGLISH, TA = Language.ENGLISH, Language.HINDI, Language.HINGLISH, Language.TAMIL


@pytest.mark.parametrize(
    ("preferred", "city", "expected"),
    [
        ("ta", "Mumbai", (TA, None)),
        ("en", "Chennai", (EN, None)),
        ("hi", "Lucknow", (HI, None)),
        ("hi", " PATNA ", (HI, None)),
        ("hi", "Mumbai", (HINGLISH, None)),
        ("hi", None, (HINGLISH, None)),
        (None, "Chennai", (TA, EN)),
        ("", "coimbatore", (TA, EN)),
        ("fr", "சென்னை", (TA, EN)),
        (None, "கோயம்புத்தூர்", (TA, EN)),
        (None, "लखनऊ", (HI, EN)),
        (None, "पटना", (HI, EN)),
        (None, "Delhi", (EN, HINGLISH)),
        (None, None, (EN, HINGLISH)),
    ],
)
def test_opening_language(
    preferred: str | None, city: str | None, expected: tuple[Language, Language | None]
) -> None:
    assert opening_language(preferred, city) == expected
