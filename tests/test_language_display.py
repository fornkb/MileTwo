"""Staff lists show the wish and never who or where."""

import pytest

from app.language.display import safe_display


@pytest.mark.parametrize(
    ("text", "shown"),
    [
        ("kal shaam ko aana", "kal shaam ko aana"),
        ("haan ji, 5 baje shaam", "haan ji, 5 baje shaam"),
        ("कल शाम को आइए", "कल शाम को आइए"),
        ("நாளை மாலை வாங்க", "நாளை மாலை வாங்க"),
        ("kal shaam Sharma ji ke ghar, 9000000001", "kal shaam [hidden] ji ke ghar, [hidden]"),
        ("Ramesh Kumar Gupta", "[hidden]"),
        ("Mangal Pandey", "[hidden]"),
        ("mangal ko shaam", "mangal ko shaam"),
        ("write to a.b@example.com tomorrow", "[hidden] to [hidden] tomorrow"),
        ("https://example.com/kal/shaam", "[hidden]"),
        ("example.com", "[hidden]"),
        ("98 76 54 32 10", "[hidden]"),
        ("560001", "[hidden]"),
        ("९८७६५४३२१०", "[hidden]"),
        ("", ""),
    ],
)
def test_safe_display(text: str, shown: str) -> None:
    assert safe_display(text) == shown


def test_a_house_number_is_hidden() -> None:
    assert "12" not in safe_display("flat 12, Gandhi road, kal shaam")
    assert "7" not in safe_display("24/7 Gandhi road")


def test_length_is_limited() -> None:
    assert len(safe_display("kal shaam " * 100)) <= 300
