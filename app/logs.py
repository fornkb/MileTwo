"""Structured logs that cannot carry customer data by accident.

Our own code logs a constant event name plus allowlisted fields. Exceptions are reduced to
their type and code location, because driver and HTTP messages can quote SQL values, hosts
or URLs. Messages from third-party libraries are dropped for the same reason.
"""

import json
import logging
import sys
import traceback
from datetime import UTC, datetime
from typing import Final

_ALLOWED_FIELDS: Final = frozenset(
    {
        "attempt",
        "check",
        "count",
        "duration_ms",
        "error_type",
        "fence",
        "method",
        "request_id",
        "revision",
        "route",
        "status",
    }
)
_SERVER_LOGGERS: Final = frozenset({"uvicorn", "uvicorn.error"})
_FIELDS_ATTRIBUTE: Final = "safe_fields"


def log_event(
    logger: logging.Logger, level: int, event: str, **fields: str | int | float | None
) -> None:
    """Log a constant event name. Unknown field names are a programming error."""
    unknown = fields.keys() - _ALLOWED_FIELDS
    if unknown:
        raise ValueError(f"log fields not on the allowlist: {sorted(unknown)}")
    logger.log(level, event, extra={_FIELDS_ATTRIBUTE: fields})


def describe_exception(exc: BaseException) -> dict[str, object]:
    frames = traceback.extract_tb(exc.__traceback__)[-6:]
    return {
        "type": type(exc).__name__,
        "at": [
            f"{frame.filename.replace(chr(92), '/').split('/')[-1]}:{frame.lineno}"
            for frame in frames
        ],
    }


class SafeJsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        entry: dict[str, object] = {
            "at": datetime.fromtimestamp(record.created, UTC).isoformat(timespec="milliseconds"),
            "level": record.levelname.lower(),
            "logger": record.name,
        }
        exc = record.exc_info[1] if record.exc_info else None
        ours = record.name == "app" or record.name.startswith("app.")
        if ours or (record.name in _SERVER_LOGGERS and exc is None):
            entry["event"] = record.getMessage()
        else:
            entry["event"] = "library_message_withheld"
            entry["source"] = f"{record.module}:{record.lineno}"
        if ours:
            entry.update(getattr(record, _FIELDS_ATTRIBUTE, {}))
        if exc is not None:
            entry["exception"] = describe_exception(exc)
        return json.dumps(entry, ensure_ascii=False)


def configure_logging(level: int = logging.INFO) -> None:
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(SafeJsonFormatter())
    root = logging.getLogger()
    root.handlers[:] = [handler]
    root.setLevel(logging.WARNING)
    logging.getLogger("app").setLevel(level)
    for name in ("uvicorn", "uvicorn.error"):
        server_logger = logging.getLogger(name)
        server_logger.handlers.clear()
        server_logger.propagate = True
        server_logger.setLevel(level)
    # The access log prints raw paths and query strings. Our middleware replaces it.
    access = logging.getLogger("uvicorn.access")
    access.handlers.clear()
    access.propagate = False
