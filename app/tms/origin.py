"""The only places a TMS key may be sent.

The origin is compared exactly, so a changed host, port, scheme or embedded credential
is refused before any request carries an Authorization header.
"""

from urllib.parse import urlsplit

SANDBOX_ORIGIN = "https://d2fx6o52qv8n2b.cloudfront.net"
_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})


class OriginRefused(ValueError):
    pass


def resolve_tms_origin(raw: str, *, allow_loopback: bool) -> str:
    """Return the canonical origin or raise. Loopback exists only for the local fake TMS."""
    try:
        parts = urlsplit(raw.strip())
        port = parts.port
    except ValueError:
        raise OriginRefused("TMS base URL is malformed") from None
    if parts.username is not None or parts.password is not None:
        raise OriginRefused("TMS base URL must not contain credentials")
    if parts.path not in ("", "/") or parts.query or parts.fragment:
        raise OriginRefused("TMS base URL must be an origin without a path or query")

    host = (parts.hostname or "").lower()
    if parts.scheme == "https" and port in (None, 443) and f"https://{host}" == SANDBOX_ORIGIN:
        return SANDBOX_ORIGIN
    if allow_loopback and parts.scheme == "http" and host in _LOOPBACK_HOSTS and port:
        bracketed = f"[{host}]" if ":" in host else host
        return f"http://{bracketed}:{port}"
    raise OriginRefused("TMS base URL is not on the permitted origin list")
