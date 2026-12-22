import os
import subprocess
import sys
import time
from pathlib import Path

import sqlalchemy as sa
from alembic import command
from sqlalchemy.engine import URL
from sqlalchemy.pool import NullPool

from app.db.migrate import MIGRATION_LOCK_KEY, alembic_config, expected_head, upgrade_to_head

ROOT = Path(__file__).resolve().parent.parent


def scalar(url: URL, statement: str) -> object:
    engine = sa.create_engine(url, poolclass=NullPool)
    with engine.connect() as connection:
        return connection.scalar(sa.text(statement))


def test_competing_processes_migrate_an_empty_database_once(empty_database: URL) -> None:
    """Hold the lock until every process is queued behind it, so they truly compete."""
    environment = {
        **os.environ,
        "DATABASE_URL": empty_database.set(drivername="postgresql").render_as_string(
            hide_password=False
        ),
    }
    engine = sa.create_engine(empty_database, poolclass=NullPool)
    with engine.connect() as holder:
        holder.execute(sa.text("SELECT pg_advisory_lock(:key)"), {"key": MIGRATION_LOCK_KEY})
        starters = [
            subprocess.Popen(
                [sys.executable, "-m", "app.db.migrate"],
                cwd=ROOT,
                env=environment,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
            )
            for _ in range(3)
        ]
        waiting = sa.text(
            "SELECT count(*) FROM pg_locks WHERE locktype = 'advisory' AND NOT granted"
            " AND database = (SELECT oid FROM pg_database WHERE datname = current_database())"
        )
        deadline = time.monotonic() + 40
        while holder.scalar(waiting) != len(starters):
            assert time.monotonic() < deadline, "the processes never queued on the lock"
            time.sleep(0.05)
        holder.execute(sa.text("SELECT pg_advisory_unlock(:key)"), {"key": MIGRATION_LOCK_KEY})
    results = [(starter.communicate(timeout=30)[0], starter.returncode) for starter in starters]
    assert results == [(f"Schema is at {expected_head()}\n", 0)] * 3
    versions = scalar(empty_database, "SELECT count(*) FROM recovery.alembic_version")
    assert versions == 1


def test_models_and_migrations_agree(database: URL) -> None:
    command.check(alembic_config(database))


def test_downgrade_and_upgrade(database: URL) -> None:
    command.downgrade(alembic_config(database), "base")
    assert scalar(database, "SELECT to_regclass('recovery.worker_leases')") is None
    upgrade_to_head(database)
    assert scalar(database, "SELECT to_regclass('recovery.worker_leases')::text")


def test_nothing_is_created_in_the_public_schema(database: URL) -> None:
    tables = scalar(database, "SELECT count(*) FROM pg_tables WHERE schemaname = 'public'")
    assert tables == 0
