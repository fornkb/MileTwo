import base64
import os
import secrets
import subprocess
import sys
from collections.abc import Callable
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from app.config import ConfigurationRefused, CostAssumptions, Settings, load_settings
from app.db.url import DatabaseUrlRefused, parse_database_url
from app.tms.origin import SANDBOX_ORIGIN, OriginRefused, resolve_tms_origin

MakeSettings = Callable[..., Settings]
CLOUD = "postgresql://postgres.ref:p%40ss%2Fword%25@pooler.example.com:5432/postgres"


def production(**overrides: Any) -> dict[str, Any]:
    return {
        "app_env": "production",
        "public_url": "https://recovery.example.com",
        "database_url": CLOUD,
        "app_encryption_key": base64.urlsafe_b64encode(secrets.token_bytes(32)).decode(),
        "phone_hash_secret": secrets.token_urlsafe(48),
        "tenant_hash_secret": secrets.token_urlsafe(48),
        "demo_session_secret": secrets.token_urlsafe(48),
        **overrides,
    }


def test_defaults_are_safe(make_settings: MakeSettings) -> None:
    settings = make_settings()
    assert settings.eval_hooks_enabled is False
    assert settings.free_tier_only is True
    assert settings.tms_base_url == SANDBOX_ORIGIN
    assert settings.sqlalchemy_url is None


def test_blank_values_mean_unset(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATABASE_URL", "")
    monkeypatch.setenv("TMS_API_KEY", "")
    settings = Settings(_env_file=None)
    assert settings.database_url is None
    assert settings.tms_api_key is None


def test_production_accepts_a_complete_configuration(make_settings: MakeSettings) -> None:
    url = make_settings(**production()).sqlalchemy_url
    assert url is not None
    assert url.password == "p@ss/word%"
    assert url.query["sslmode"] == "require"


def test_production_boots_without_a_database(make_settings: MakeSettings) -> None:
    assert make_settings(**production(database_url=None)).sqlalchemy_url is None


@pytest.mark.parametrize(
    "change",
    [
        {"app_encryption_key": None},
        {"app_encryption_key": "c2hvcnQ="},
        {"phone_hash_secret": None},
        {"tenant_hash_secret": None},
        {"demo_session_secret": None},
        {"demo_session_secret": "short"},
        {"demo_session_secret": "a" * 64},
        {"public_url": None},
        {"public_url": "http://recovery.example.com"},
        {"free_tier_only": False},
        {"tms_base_url": "https://example.com"},
        {"tms_base_url": "http://127.0.0.1:9000"},
        {"quiet_hours": "late"},
        {"port": 0},
    ],
)
def test_production_refuses_unsafe_values(
    make_settings: MakeSettings, change: dict[str, Any]
) -> None:
    with pytest.raises(ValidationError):
        make_settings(**production(**change))


def test_production_refuses_a_reused_secret(make_settings: MakeSettings) -> None:
    same = secrets.token_urlsafe(48)
    with pytest.raises(ValidationError, match="different"):
        make_settings(**production(phone_hash_secret=same, tenant_hash_secret=same))


@pytest.mark.parametrize(
    "url",
    [
        "mysql://u:p@db.example.com/x",
        "not a url",
        "postgresql://u:p@localhost:5432/x",
        "postgresql://db.example.com/x",
        "postgresql://u:p@db.example.com:6543/x",
        "postgresql://u:p@db.example.com/x?sslmode=disable",
        "postgresql://u:p@db.example.com/x?sslmode=prefer",
        "postgresql://u:p@db.example.com/x?sslmode=require&sslmode=disable",
        "postgresql://u:p@db.example.com",
    ],
)
def test_production_refuses_unsafe_database_urls(url: str) -> None:
    with pytest.raises(DatabaseUrlRefused):
        parse_database_url(url, production=True)


@pytest.mark.parametrize("scheme", ["postgres", "postgresql", "postgresql+psycopg"])
def test_database_url_keeps_credentials_and_tls_parameters(scheme: str) -> None:
    raw = (
        f"{scheme}://user:a%3Ab%40c@db.example.com:5432/app?sslmode=verify-full&sslrootcert=system"
    )
    url = parse_database_url(raw, production=True)
    assert url.drivername == "postgresql+psycopg"
    assert url.password == "a:b@c"
    assert dict(url.query) == {"sslmode": "verify-full", "sslrootcert": "system"}


def test_refusal_names_the_variable_but_not_the_value(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("DATABASE_URL", "postgresql://u:SENTINEL_PASSWORD@localhost/x")
    monkeypatch.setenv("PHONE_HASH_SECRET", "SENTINEL_SHORT")
    with pytest.raises(ConfigurationRefused) as caught:
        load_settings()
    assert "PHONE_HASH_SECRET" in str(caught.value)
    assert "SENTINEL" not in str(caught.value)


def test_process_exits_on_unsafe_production_settings(tmp_path: Path) -> None:
    root = str(Path(__file__).resolve().parent.parent)
    environment = {
        **os.environ,
        "PYTHONPATH": root,
        "APP_ENV": "production",
        "DATABASE_URL": "postgresql://u:SENTINEL_PASSWORD@localhost/x",
    }
    result = subprocess.run(
        [sys.executable, "-m", "app"],
        cwd=tmp_path,
        env=environment,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert result.returncode == 2
    assert "Configuration refused" in result.stderr
    assert "SENTINEL" not in result.stdout + result.stderr


@pytest.mark.parametrize(
    "url",
    [
        "http://d2fx6o52qv8n2b.cloudfront.net",
        "https://d2fx6o52qv8n2b.cloudfront.net.evil.test",
        "https://user:pass@d2fx6o52qv8n2b.cloudfront.net",
        "https://d2fx6o52qv8n2b.cloudfront.net@evil.test",
        "https://d2fx6o52qv8n2b.cloudfront.net:8443",
        "https://d2fx6o52qv8n2b.cloudfront.net/v1",
        "https://d2fx6o52qv8n2b.cloudfront.net?next=x",
        "http://127.0.0.1",
        "https://127.0.0.1:9000",
        "http://192.168.0.4:9000",
        "http://[::1",
        "",
    ],
)
def test_tms_keys_only_go_to_permitted_origins(url: str) -> None:
    with pytest.raises(OriginRefused):
        resolve_tms_origin(url, allow_loopback=True)


def test_loopback_tms_is_for_local_use_only() -> None:
    fake = "http://127.0.0.1:9000/"
    assert resolve_tms_origin(fake, allow_loopback=True) == "http://127.0.0.1:9000"
    with pytest.raises(OriginRefused):
        resolve_tms_origin(fake, allow_loopback=False)


# --- Cost assumptions

PRICES = '"source": "made up", "as_of": "2026-12-01"'


def test_no_cost_is_assumed_by_us(monkeypatch: pytest.MonkeyPatch) -> None:
    assert Settings(_env_file=None).cost_assumptions is None
    monkeypatch.setenv("COST_ASSUMPTIONS", "")
    assert Settings(_env_file=None).cost_assumptions is None
    given = CostAssumptions()
    assert not any(value for _, value in given), "no field has a default of its own"


def test_cost_assumptions_are_read_from_one_json_object(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("COST_ASSUMPTIONS", f'{{{PRICES}, "inr_per_reply": 0.115}}')
    given = Settings(_env_file=None).cost_assumptions
    assert given is not None
    assert given.inr_per_reply == Decimal("0.115")
    assert given.inr_per_opener is None


@pytest.mark.parametrize(
    ("value", "named"),
    [
        ("SENTINEL", "JSON"),
        ("[]", "object"),
        ('{"inr_per_reply": 1}', "source and as_of"),
        ('{"openers": 5, "source": "made up"}', "source and as_of"),
        (f'{{{PRICES}, "inr_per_reply": -1}}', "inr_per_reply"),
        (f'{{{PRICES}, "inr_per_reply": 101}}', "inr_per_reply"),
        (f'{{{PRICES}, "inr_per_reply": "NaN"}}', "inr_per_reply"),
        (f'{{{PRICES}, "openers": 1.5}}', "openers"),
        (f'{{{PRICES}, "inr_per_unit": 0}}', "inr_per_unit"),
        (f'{{{PRICES}, "SENTINEL_FIELD": 1}}', "Extra inputs"),
        (
            f'{{{PRICES}, "model_prices": [{{"model": "m", "input_per_million": 1,'
            ' "output_per_million": 1}]}',
            "currency",
        ),
    ],
)
def test_bad_cost_assumptions_stop_the_start(
    monkeypatch: pytest.MonkeyPatch, value: str, named: str
) -> None:
    monkeypatch.setenv("COST_ASSUMPTIONS", value)
    with pytest.raises(ConfigurationRefused) as caught:
        load_settings()
    assert "COST_ASSUMPTIONS" in str(caught.value)
    assert named in str(caught.value)
