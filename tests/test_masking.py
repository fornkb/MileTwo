import json

from tools.masking import scrub_message, shape


def test_scrubbed_messages_keep_words_and_dates_only() -> None:
    assert (
        scrub_message("AWB DLVS12345E9A and AB-12-X at 9876543210") == "AWB <id> and <id> at <id>"
    )
    assert scrub_message("see https://pay.example/X1?p=2 now") == "see <url> now"
    kept = "between 2026-12-22 and 2026-12-25, max 160 characters"
    assert scrub_message(kept) == kept


def test_shape_reveals_structure_but_no_values() -> None:
    row = {
        "awb": "SENTINEL1",
        "status": "NDR",
        "reason_code": "SENTINEL 1 street",
        "customer": {"name": "SENTINEL", "phone": "9876543210", "preferred_language": None},
        "attempted_at": "2026-12-22T10:00:00+00:00",
        "opted_out": False,
    }
    described = shape({"data": [row, {**row, "status": "RTO_CONFIRMED", "extra": 5}]})
    text = json.dumps(described)
    assert "SENTINEL" not in text
    assert "9876543210" not in text
    item = described["data"]["items"]
    assert item["status"] == "str = NDR | str = RTO_CONFIRMED"
    assert item["customer"]["phone"] == "str(10 digits)"
    assert item["attempted_at"] == "str(datetime, offset +0000)"
    assert item["extra"] == "absent | int"
