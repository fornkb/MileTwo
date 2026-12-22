"""Alembic environment. Concurrent starters queue on an advisory lock."""

from alembic import context
from sqlalchemy import create_engine, text
from sqlalchemy.engine import URL
from sqlalchemy.pool import NullPool

from app.db.engine import CONNECT_TIMEOUT_SECONDS
from app.db.migrate import MIGRATION_LOCK_KEY
from app.db.models import SCHEMA, Base


def _include_name(name: str | None, type_: str, _parents: object) -> bool:
    return name == SCHEMA if type_ == "schema" else True


def run() -> None:
    url = context.config.attributes.get("url")
    if not isinstance(url, URL):
        raise RuntimeError("run migrations through app.db.migrate")
    engine = create_engine(
        url,
        poolclass=NullPool,
        hide_parameters=True,
        connect_args={"connect_timeout": CONNECT_TIMEOUT_SECONDS},
    )
    try:
        with engine.connect() as connection:
            context.configure(
                connection=connection,
                target_metadata=Base.metadata,
                version_table_schema=SCHEMA,
                include_schemas=True,
                include_name=_include_name,
            )
            with context.begin_transaction():
                # Transaction-scoped, so a crash or a pooler cannot leave the lock behind.
                connection.execute(text("SELECT set_config('lock_timeout', '20000', true)"))
                connection.execute(
                    text("SELECT pg_advisory_xact_lock(:key)"), {"key": MIGRATION_LOCK_KEY}
                )
                connection.execute(text(f"CREATE SCHEMA IF NOT EXISTS {SCHEMA}"))
                context.run_migrations()
    finally:
        engine.dispose()


run()
