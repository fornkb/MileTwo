"""Behaviour of the pilot profiler on synthetic rows. Never reads the real private folder."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from tools import pilot_profile

PHONE = "9000000123"
NAME = "Sentinelname"
LINE1 = "Sentinel House 77"
LANDMARK = "Sentinel Temple"
PINCODE = "999777"
MESSAGE = "sentinel message text"
RARE_REMARK = "sentinel rare remark"
NDR_ID = "NDR-SENTINEL"
AWB = "AWB-SENTINEL"
SENTINELS = (PHONE, NAME, LINE1, LANDMARK, PINCODE, MESSAGE, RARE_REMARK, NDR_ID, AWB)


def event(index: int, **changes: Any) -> dict[str, Any]:
    row: dict[str, Any] = {
        "ndr_id": f"{NDR_ID}-{index}",
        "awb": f"{AWB}-{index}",
        "brand": "Brand A",
        "reason_code": "ADDRESS_ISSUE",
        "courier_remark": "common remark",
        "attempt_no": 1,
        "attempted_at": "2026-01-05T10:30:00+05:30",
        "payment_mode": "COD",
        "cod_amount": 100 + index,
        "customer": {
            "name": NAME,
            "phone": f"{PHONE}{index:02d}",
            "preferred_language": "hi",
        },
        "address": {"line1": LINE1, "city": "City A", "pincode": PINCODE},
        "items": [{"sku": "S1", "name": "Thing", "qty": 1}],
    }
    return row | changes


def conversation(index: int, **changes: Any) -> dict[str, Any]:
    row: dict[str, Any] = {
        "conversation_id": f"C-{index}",
        "reason_code": "ADDRESS_ISSUE",
        "language": "Hindi",
        "city": "City A",
        "brand": "Brand A",
        "customer_turns": [MESSAGE],
        "gold": {
            "action": "UPDATE",
            "line1": LINE1,
            "landmark": LANDMARK,
            "pincode": PINCODE,
            "must_reject_pincode": None,
        },
    }
    return row | changes


def write_rows(path: Path, rows: list[dict[str, Any] | str]) -> Path:
    lines = [row if isinstance(row, str) else json.dumps(row) for row in rows]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


@pytest.fixture
def pilot(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = tmp_path / "private"
    folder = root / "pilot"
    folder.mkdir(parents=True)
    monkeypatch.setattr(pilot_profile, "PRIVATE_ROOT", root)
    return folder


def write_pilot(
    folder: Path,
    events: list[dict[str, Any] | str],
    conversations: list[dict[str, Any] | str],
) -> None:
    write_rows(folder / "ndr_events.jsonl", events)
    write_rows(folder / "sample_conversations.jsonl", conversations)


def assert_no_leak(folder: Path, capsys: pytest.CaptureFixture[str]) -> str:
    captured = capsys.readouterr()
    everything = captured.out + captured.err + (folder / "profile.json").read_text("utf-8")
    for sentinel in SENTINELS:
        assert sentinel not in everything
    return captured.out


def published_events() -> list[dict[str, Any] | str]:
    """2,000 synthetic rows that match every published event count."""
    remarks = (
        [("CUSTOMER_NOT_REACHABLE", "r1")] * 757
        + [("ADDRESS_ISSUE", "a1")] * 176
        + [("ADDRESS_ISSUE", "a2")] * 151
        + [("ADDRESS_ISSUE", "a3")] * 135
        + [("FUTURE_DELIVERY_REQUESTED", "f1")] * 270
        + [("CUSTOMER_REFUSED", "c1")] * 136
        + [("CUSTOMER_REFUSED", "c2")] * 130
        + [("COD_NOT_READY", "n1")] * 245
    )
    languages = ["hi"] * 675 + [None] * 613 + ["English"] * 452 + ["TA"] * 260
    amounts = [199] + [899] * 1998 + [1649]
    return [
        event(
            index,
            reason_code=reason,
            courier_remark=remark,
            attempt_no=1 if index < 985 else 2,
            cod_amount=amounts[index],
            brand=f"Brand {index % 10}",
            customer={"name": NAME, "phone": PHONE, "preferred_language": languages[index]},
            address={"line1": LINE1, "city": f"City {index % 10}", "pincode": PINCODE},
        )
        for index, (reason, remark) in enumerate(remarks)
    ]


def test_event_aggregates(tmp_path: Path) -> None:
    same_phone = {"name": NAME, "phone": "9111111111"}
    rows: list[dict[str, Any] | str] = [
        event(0, customer=same_phone | {"preferred_language": "HI"}),
        event(1, customer=same_phone | {"preferred_language": "Hindi"}),
        event(2, customer=same_phone | {"preferred_language": ""}),
        event(3, customer=same_phone | {"preferred_language": None}),
        event(4, customer=same_phone),
        event(5, reason_code="COD_NOT_READY", attempt_no=2, attempted_at="2026-01-04T09:00:00"),
        event(6, attempted_at="yesterday"),
        "",
    ]
    result = pilot_profile.profile_events(write_rows(tmp_path / "e.jsonl", rows))
    assert (result["total_rows"], result["invalid_rows"]) == (7, 0)
    assert (result["unique_ndr_ids"], result["unique_awbs"]) == (7, 7)
    assert result["phones_shared_by_multiple_awbs"] == 1
    assert result["awbs_sharing_a_phone"] == 5
    assert result["reason_codes"] == {"ADDRESS_ISSUE": 6, "COD_NOT_READY": 1}
    assert result["languages"] == {"hindi": 4, "not_set": 3}
    assert result["language_by_reason"] == {
        "hindi": {"ADDRESS_ISSUE": 3, "COD_NOT_READY": 1},
        "not_set": {"ADDRESS_ISSUE": 3},
    }
    assert result["attempt_numbers"] == {"1": 6, "2": 1}
    assert result["payment_modes"] == {"COD": 7}
    assert result["cod_amount"] == {"min": 100, "median": 103, "max": 106}
    assert result["brands"] == {"Brand A": 7}
    assert result["cities"] == {"City A": 7}
    assert result["timestamps"] == {"with_offset": 5, "naive": 1, "unparsed": 1}
    assert result["attempts_by_weekday"] == {"mon": 5, "sun": 1}
    assert result["attempts_by_hour_as_written"] == {"09": 1, "10": 5}


def test_conversation_aggregates(tmp_path: Path) -> None:
    gold = conversation(0)["gold"] | {"must_reject_pincode": PINCODE}
    rows: list[dict[str, Any] | str] = [
        *(conversation(index) for index in range(5)),
        conversation(5, customer_turns=[], language="ta"),
        conversation(6, customer_turns=[MESSAGE] * 3, gold=gold),
    ]
    result = pilot_profile.profile_conversations(write_rows(tmp_path / "c.jsonl", rows))
    assert (result["total_rows"], result["invalid_rows"]) == (7, 0)
    assert result["languages"] == {"hindi": 6, "tamil": 1}
    assert result["reason_codes"] == {"ADDRESS_ISSUE": 7}
    assert result["gold_actions"] == {"UPDATE": 7}
    assert result["empty_customer_turns"] == 1
    assert result["turn_count_distribution"] == {"0": 1, "1": 5, "3": 1}
    assert result["must_reject_pincode"] == 1


def test_published_counts_pass_without_leaking(
    pilot: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    write_pilot(pilot, published_events(), [conversation(index) for index in range(300)])
    assert pilot_profile.main([]) == 0
    output = assert_no_leak(pilot, capsys)
    assert "FAIL" not in output
    assert "21/21 claims pass, 0 invalid rows" in output


def test_one_claim_mismatch_exits_1(pilot: Path, capsys: pytest.CaptureFixture[str]) -> None:
    write_pilot(pilot, published_events(), [conversation(index) for index in range(299)])
    assert pilot_profile.main([]) == 1
    output = assert_no_leak(pilot, capsys)
    assert "FAIL sample conversations: expected 300, observed 299" in output
    assert "20/21 claims pass" in output


def test_invalid_rows_fail_even_when_claims_pass(
    pilot: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    conversations: list[dict[str, Any] | str] = [conversation(i) for i in range(300)]
    conversations[7] = conversation(7, customer_turns=MESSAGE)
    write_pilot(pilot, published_events(), conversations)
    assert pilot_profile.main([]) == 1
    assert "21/21 claims pass, 1 invalid rows" in assert_no_leak(pilot, capsys)


def test_invalid_rows_are_located_but_not_quoted(
    pilot: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    missing = event(3)
    del missing["awb"]
    events: list[dict[str, Any] | str] = [
        event(0),
        event(1, attempt_no=PHONE),
        event(2, customer={"name": [NAME], "phone": int(PHONE), "preferred_language": 5}),
        missing,
        event(4, attempt_no=int(PHONE)),
        event(5, address=LINE1, items=[NAME]),
        f'{{"customer": "{NAME} {PHONE}", {MESSAGE}',
        f'["{LINE1}"]',
    ]
    bad_gold = {"action": None, "landmark": [LANDMARK]}
    write_pilot(pilot, events, [conversation(0, customer_turns=[{"t": MESSAGE}], gold=bad_gold)])
    assert pilot_profile.main([]) == 1
    assert_no_leak(pilot, capsys)
    report = json.loads((pilot / "profile.json").read_text("utf-8"))
    assert report["events"]["invalid_rows"] == 7
    found = {(f["line"], f["field"], f["kind"]) for f in report["events"]["failures"]}
    assert found == {
        (2, "attempt_no", "wrong_type"),
        (3, "customer.name", "wrong_type"),
        (3, "customer.phone", "wrong_type"),
        (3, "customer.preferred_language", "wrong_type"),
        (4, "awb", "missing"),
        (5, "attempt_no", "out_of_range"),
        (6, "address", "wrong_type"),
        (6, "items[0]", "wrong_type"),
        (7, "$", "malformed_json"),
        (8, "$", "not_an_object"),
    }
    conversation_failures = {(f["field"], f["kind"]) for f in report["conversations"]["failures"]}
    assert conversation_failures == {
        ("customer_turns[0]", "wrong_type"),
        ("gold.action", "null"),
        ("gold.landmark", "wrong_type"),
    }


def test_failures_are_capped(tmp_path: Path) -> None:
    result = pilot_profile.profile_events(write_rows(tmp_path / "e.jsonl", ["{"] * 25))
    assert result["invalid_rows"] == 25
    assert len(result["failures"]) == 10


def test_invalid_utf8_is_reported(tmp_path: Path) -> None:
    path = tmp_path / "e.jsonl"
    path.write_bytes(b'{"ndr_id": "\xff"}\n')
    result = pilot_profile.profile_events(path)
    assert result["failures"] == [{"line": 1, "field": "$", "kind": "invalid_utf8"}]


def test_rare_and_contact_like_labels_are_bucketed(
    pilot: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    events: list[dict[str, Any] | str] = [
        *(event(index) for index in range(5)),
        *(event(index, courier_remark=RARE_REMARK) for index in range(5, 9)),
        *(event(index, courier_remark=f"call {PHONE}") for index in range(9, 15)),
        event(15, reason_code=NAME, brand=NAME, payment_mode=NAME),
    ]
    write_pilot(pilot, events, [conversation(0)])
    assert pilot_profile.main([]) == 1
    output = assert_no_leak(pilot, capsys)
    assert NAME.upper() not in output
    profile = json.loads((pilot / "profile.json").read_text("utf-8"))["events"]
    assert profile["courier_remarks_by_reason"]["ADDRESS_ISSUE"] == {
        "common remark": 5,
        "other_rare": 4,
        "withheld_label": 6,
    }
    assert profile["reason_codes"] == {"ADDRESS_ISSUE": 15, "other_rare": 1}
    assert profile["brands"] == {"Brand A": 15, "other_rare": 1}


def test_unexpected_error_does_not_quote_data(
    pilot: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    def explode(path: Path) -> dict[str, Any]:
        raise RuntimeError(MESSAGE)

    write_pilot(pilot, [event(0)], [conversation(0)])
    monkeypatch.setattr(pilot_profile, "profile_events", explode)
    assert pilot_profile.main([]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err.strip() == "profiling failed: RuntimeError"


def test_missing_file_exits_2(pilot: Path, capsys: pytest.CaptureFixture[str]) -> None:
    write_rows(pilot / "ndr_events.jsonl", [event(0)])
    assert pilot_profile.main([]) == 2
    assert "pilot data unavailable, results pending" in capsys.readouterr().err
    assert not (pilot / "profile.json").exists()


@pytest.mark.parametrize(
    "relative", ["outside.json", "private/../outside.json", "private/pilot/ndr_events.jsonl"]
)
def test_unsafe_out_is_refused(
    pilot: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str], relative: str
) -> None:
    write_pilot(pilot, [event(0)], [conversation(0)])
    before = (pilot / "ndr_events.jsonl").read_bytes()
    assert pilot_profile.main(["--out", str(tmp_path / relative)]) == 3
    assert "refused" in capsys.readouterr().err
    assert not (tmp_path / "outside.json").exists()
    assert (pilot / "ndr_events.jsonl").read_bytes() == before
