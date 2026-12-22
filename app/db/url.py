"""Turn a provider connection string into a SQLAlchemy URL without losing anything.

Supabase and others hand out postgres:// or postgresql:// strings with percent-encoded
passwords and TLS parameters. make_url keeps both. We only choose the driver and, for
production, insist on TLS and a session-capable port.
"""

from sqlalchemy.engine import URL, make_url
from sqlalchemy.exc import ArgumentError

_SCHEMES = frozenset({"postgres", "postgresql", "postgresql+psycopg"})
_TLS_MODES = frozenset({"require", "verify-ca", "verify-full"})
_LOCAL_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})
_TRANSACTION_POOLER_PORT = 6543


class DatabaseUrlRefused(ValueError):
    """Message is always safe to print. It never contains the URL."""


def parse_database_url(raw: str, *, production: bool) -> URL:
    scheme, separator, rest = raw.strip().partition("://")
    if not separator or scheme not in _SCHEMES:
        raise DatabaseUrlRefused("must start with postgresql:// or postgres://")
    try:
        url = make_url(f"postgresql+psycopg://{rest}")
    except (ArgumentError, ValueError):
        raise DatabaseUrlRefused("is not a valid connection string") from None
    if not url.host or not url.database:
        raise DatabaseUrlRefused("must include a host and a database name")
    return _require_production_safety(url) if production else url


def _require_production_safety(url: URL) -> URL:
    if (url.host or "").lower() in _LOCAL_HOSTS:
        raise DatabaseUrlRefused("must not point at localhost in production")
    if not url.username or not url.password:
        raise DatabaseUrlRefused("must include a username and password in production")
    if url.port == _TRANSACTION_POOLER_PORT:
        raise DatabaseUrlRefused(
            "uses port 6543 (transaction pooler). Use the session pooler on port 5432"
        )
    # A repeated parameter arrives as a tuple, which is ambiguous, so it is refused too.
    mode = url.query.get("sslmode")
    if mode is None:
        return url.update_query_dict({"sslmode": "require"})
    if mode not in _TLS_MODES:
        raise DatabaseUrlRefused("must use sslmode=require or stronger in production")
    return url
