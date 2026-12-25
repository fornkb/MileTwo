"""One spelling for equal-looking text, so that the word lists need only one entry."""

import re
import unicodedata

# Cf holds zero-width joiners, bidi marks and the BOM, Cc holds NUL and other controls.
_INVISIBLE = {"Cf", "Cc"}
_VARIATION_SELECTORS = re.compile("[\ufe00-\ufe0f\U000e0100-\U000e01ef]")
_ZEROS = (0x0966, 0x0BE6)  # Devanagari and Tamil digit zero
_DIGITS = {zero + value: str(value) for zero in _ZEROS for value in range(10)}
# "ＳＴＯＰ": full-width forms of plain characters
_WIDE = {code: chr(code - 0xFEE0) for code in range(0xFF01, 0xFF5F)}


def normalize(text: str) -> str:
    spaced = re.sub(r"\s", " ", text)
    visible = "".join(c for c in spaced if unicodedata.category(c) not in _INVISIBLE)
    plain = _VARIATION_SELECTORS.sub("", visible).translate(_DIGITS | _WIDE)
    return " ".join(unicodedata.normalize("NFC", plain).split())
