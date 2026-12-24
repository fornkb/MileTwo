"""The remark of the courier is shown to staff, so no contact detail may stay in it."""

import time

import pytest

from app.safety.masking import mask_remark


@pytest.mark.parametrize(
    "phone",
    [
        "9876543210",
        "98765 43210",
        "9876.543.210",
        "9.8.7.6.5.4.3.2.1.0",
        "987/654/3210",
        "987_654_3210",
        "98765,43210",
        "98765 / 43210",
        "98765...43210",
        "98765 \u2013 43210",
        "(987) 654-3210",
        "+91.98765.43210",
        "+91 (98765) 43210",
        "९८७६.५४३.२१०",
    ],
)
def test_no_digit_of_a_phone_stays(phone: str) -> None:
    assert mask_remark(f"call {phone} before 6", known=[]) == "call [hidden] before 6"


@pytest.mark.parametrize("mail", ["zubin@qmail.example", "zubin @ qmail . example", "zubin@upi"])
def test_no_part_of_an_address_stays(mail: str) -> None:
    assert mask_remark(f"mail {mail}", known=[]) == "mail [hidden]"


@pytest.mark.parametrize(
    "remark",
    [
        "came at 10.30",
        "asked for 24/12",
        "24.12.2026 evening",
        "between 10:30 and 12:00",
        "10.30 - 12.30",
        "3 calls, 2 visits",
        "flat 12, 4th floor",
        "reach @ 5pm",
    ],
)
def test_days_and_hours_stay(remark: str) -> None:
    assert mask_remark(remark, known=[]) == remark


def test_what_we_know_about_the_customer_is_hidden_too() -> None:
    masked = mask_remark("zubin not at home, Kettle Road", known=["Zubin", "12 Kettle Road"])
    assert masked == "[hidden] not at home, [hidden] [hidden]"
    assert mask_remark(None, known=["Zubin"]) is None


@pytest.mark.parametrize("piece", ["a", "1", "1.", "a@", "@", "a @ b . ", "1 / ", "(", "a "])
def test_a_long_remark_takes_linear_time(piece: str) -> None:
    started = time.perf_counter()
    mask_remark((piece * 20_000)[:20_000], known=[])
    assert time.perf_counter() - started < 2
