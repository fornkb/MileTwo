"""Run Alembic from code, so the app, tests and task runner share one path."""

import sys
import threading
from functools import lru_cache
from pathlib import Path

from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy.engine import URL
from sqlalchemy.exc import SQLAlchemyError

_LOCATION = Path(__file__).parent / "migrations"
# Serializes migrations across processes. Any constant works if nothing else uses it.
MIGRATION_LOCK_KEY = 7_310_264_001
# Alembic keeps its context in module globals, so one process runs one migration at a time.
_one_at_a_time = threading.Lock()


def alembic_config(url: URL | None = None) -> Config:
    config = Config()
    config.set_main_option("script_location", str(_LOCATION).replace("%", "%%"))
    # Passed as an object. The ini format would mangle percent-encoded passwords.
    config.attributes["url"] = url
    return config


@lru_cache(maxsize=1)
def expected_head() -> str:
    head = ScriptDirectory.from_config(alembic_config()).get_current_head()
    if head is None:
        raise RuntimeError("no migrations found")
    return head


def upgrade_to_head(url: URL) -> None:
    with _one_at_a_time:
        command.upgrade(alembic_config(url), "head")


def main() -> int:
    from app.config import ConfigurationRefused, load_settings

    try:
        url = load_settings().sqlalchemy_url
    except ConfigurationRefused as exc:
        print(exc, file=sys.stderr)  # noqa: T201
        return 2
    if url is None:
        print("DATABASE_URL is not set", file=sys.stderr)  # noqa: T201
        return 2
    try:
        upgrade_to_head(url)
    except SQLAlchemyError as exc:
        # The driver message can include the host and user, so only the type is shown.
        print(f"Migration failed: {type(exc).__name__}", file=sys.stderr)  # noqa: T201
        return 1
    print(f"Schema is at {expected_head()}")  # noqa: T201
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
