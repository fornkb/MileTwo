import json
import logging

import pytest

from app.logs import SafeJsonFormatter, log_event


def render(name: str, message: str, error: BaseException | None = None) -> dict[str, object]:
    info = (type(error), error, error.__traceback__) if error else None
    record = logging.LogRecord(name, logging.ERROR, __file__, 1, message, None, info)
    entry: dict[str, object] = json.loads(SafeJsonFormatter().format(record))
    return entry


def test_exception_messages_are_dropped() -> None:
    try:
        raise ValueError("SENTINEL 9876543210")
    except ValueError as exc:
        entry = render("app.example", "failed", exc)
    assert "SENTINEL" not in json.dumps(entry)
    exception = entry["exception"]
    assert isinstance(exception, dict)
    assert exception["type"] == "ValueError"
    assert exception["at"][0].startswith("test_logs.py:")


@pytest.mark.parametrize("name", ["asyncio", "httpx", "sqlalchemy.pool", "psycopg", "application"])
def test_library_messages_are_withheld(name: str) -> None:
    entry = render(name, "connecting to db.example.com with password SENTINEL")
    assert entry["event"] == "library_message_withheld"
    assert "SENTINEL" not in json.dumps(entry)


def test_only_allowlisted_fields_can_be_logged() -> None:
    with pytest.raises(ValueError, match="phone"):
        log_event(logging.getLogger("app.test"), logging.INFO, "event", phone="1")
