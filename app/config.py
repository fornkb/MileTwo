"""Typed environment configuration. The process refuses to start on unsafe values.

Error text names the variable and the problem, never the value.
"""

import base64
import binascii
import re
from datetime import date
from decimal import Decimal
from enum import StrEnum
from typing import Annotated, Literal, Self
from urllib.parse import urlsplit

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    SecretStr,
    ValidationError,
    field_validator,
    model_validator,
)
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict
from sqlalchemy.engine import URL

from app.db.url import parse_database_url
from app.tms.origin import SANDBOX_ORIGIN, resolve_tms_origin

_MIN_SECRET_LENGTH = 32
_MIN_DISTINCT_CHARACTERS = 10
_QUIET_HOURS = re.compile(r"off|([01]\d|2[0-3]):[0-5]\d-([01]\d|2[0-3]):[0-5]\d")
_STAFF_NAME = re.compile(r"[a-z][a-z0-9\-]{1,29}")
_MIN_STAFF_CODE_LENGTH = 24
_FALLBACK_HOST = "api.groq.com"  # a masked message may go to no other address
_REQUIRED_IN_PRODUCTION = (
    "app_encryption_key",
    "phone_hash_secret",
    "tenant_hash_secret",
    "demo_session_secret",
)


class AppEnv(StrEnum):
    DEVELOPMENT = "development"
    TEST = "test"
    PRODUCTION = "production"


class ConfigurationRefused(Exception):
    """Safe to print."""


_Rupees = Annotated[Decimal, Field(ge=0, le=100)]
_PerMillion = Annotated[Decimal, Field(ge=0, le=10_000)]
_Count = Annotated[int, Field(ge=0, le=10_000_000)]


class _Assumed(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True, hide_input_in_errors=True)


class ModelPrice(_Assumed):
    model: Annotated[str, Field(min_length=1, max_length=64)]
    input_per_million: _PerMillion
    output_per_million: _PerMillion


class CostAssumptions(_Assumed):
    """What the operator says that things cost. A field that is missing is unknown, not zero."""

    source: Annotated[str, Field(min_length=3, max_length=200, pattern=r"^[^\r\n]*\S$")] | None = (
        None
    )
    as_of: Annotated[date, Field(ge=date(2020, 1, 1))] | None = None

    # WhatsApp, in ₹ for each message.
    inr_per_opener: _Rupees | None = None
    inr_per_reminder: _Rupees | None = None
    inr_per_reply: _Rupees | None = None
    # What is still free on the account, in ₹ for all messages together. 0: nothing.
    allowance_left_inr: Annotated[Decimal, Field(ge=0, le=10_000_000)] | None = None
    # Used in place of the counted messages.
    openers: _Count | None = None
    reminders: _Count | None = None
    replies: _Count | None = None

    # The models. `currency` is the one of the prices, `inr_per_unit` its rate.
    model_prices: Annotated[tuple[ModelPrice, ...], Field(max_length=20, strict=False)] = ()
    currency: Annotated[str, Field(pattern=r"^[A-Z]{3}$")] | None = None
    inr_per_unit: Annotated[Decimal, Field(gt=0, le=10_000)] | None = None
    # For a call that ended without telling us its tokens, for example after a timeout.
    input_tokens_if_not_reported: Annotated[int, Field(ge=0, le=1_000_000)] | None = None
    output_tokens_if_not_reported: Annotated[int, Field(ge=0, le=1_000_000)] | None = None

    # People.
    staff_minutes_per_chat: Annotated[Decimal, Field(ge=0, le=480)] | None = None
    staff_inr_per_minute: Annotated[Decimal, Field(ge=0, le=1_000)] | None = None

    @model_validator(mode="after")
    def _says_where_it_comes_from(self) -> Self:
        if self.model_fields_set - {"source", "as_of"} and not (self.source and self.as_of):
            raise ValueError("source and as_of are needed beside any other value")
        if self.model_prices and self.currency is None:
            raise ValueError("model_prices needs a currency")
        if len({price.model for price in self.model_prices}) < len(self.model_prices):
            raise ValueError("a model appears twice in model_prices")
        return self


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_ignore_empty=True,
        extra="ignore",
        hide_input_in_errors=True,
        frozen=True,
    )

    # Runtime. The Docker image sets APP_ENV=production, so a forgotten value fails closed.
    app_env: AppEnv = AppEnv.DEVELOPMENT
    host: str = "127.0.0.1"
    port: Annotated[int, Field(ge=1, le=65535)] = 8000
    display_name: Annotated[str, Field(min_length=1, max_length=60)] = "Failed-delivery recovery"
    public_url: str | None = None
    app_revision: str = "unknown"
    render_git_commit: str | None = None
    migrate_on_start: bool = False

    # Storage and secrets.
    database_url: SecretStr | None = None
    app_encryption_key: SecretStr | None = None
    phone_hash_secret: SecretStr | None = None
    tenant_hash_secret: SecretStr | None = None
    demo_session_secret: SecretStr | None = None
    webhook_secret: SecretStr | None = None

    # TMS and judge hooks.
    tms_base_url: str = SANDBOX_ORIGIN
    tms_api_key: SecretStr | None = None
    # A second sandbox key, only for the public demo. Without it there is no demo.
    demo_tms_api_key: SecretStr | None = None
    # The header in which the host itself writes the visitor's address, for a limit of new demos
    # per address. Empty: no such limit. Never name a header that a visitor can write.
    client_ip_header: str | None = None
    # Who may sign in to the desk: name:code,name:code. Empty means nobody.
    staff_access: SecretStr | None = None
    eval_hooks_enabled: bool = False
    write_budget_seconds: Annotated[float, Field(gt=0, le=60)] = 15
    tms_full_sweep_minutes: Annotated[int, Field(ge=1)] = 60
    reminder_after_minutes: Annotated[int, Field(ge=1)] = 60
    handover_after_minutes: Annotated[int, Field(ge=1)] = 60
    # The quiet window, for example 21:00-09:00. Only our own openers and reminders wait for it.
    quiet_hours: str = "off"
    # Write first to customers of our own TMS key. Off until the owner wants real openers.
    openers_enabled: bool = False
    ops_contact: str | None = None
    # One JSON object with the prices behind "Cost for each rescue". Empty: the cost is unknown.
    cost_assumptions: Annotated[CostAssumptions | None, NoDecode] = None

    # AI. A missing key skips that provider. Nothing here can enable a paid one.
    ai_enabled: bool = True
    free_tier_only: bool = True
    ai_provider: Literal["gemini"] = "gemini"
    ai_fallback: Literal["groq"] = "groq"
    gemini_api_key: SecretStr | None = None
    gemini_model: str = "gemini-3.5-flash-lite"
    groq_api_key: SecretStr | None = None
    openai_compat_base_url: str = "https://api.groq.com/openai/v1"
    groq_model: str = "openai/gpt-oss-20b"
    # One limit for both providers together. Our own caps stay below the free allowances.
    ai_timeout_seconds: Annotated[float, Field(gt=0, le=6)] = 6
    ai_max_concurrent: Annotated[int, Field(ge=1, le=10)] = 2
    gemini_max_per_minute: Annotated[int, Field(ge=1)] = 8
    gemini_max_per_day: Annotated[int, Field(ge=1)] = 450
    groq_max_per_minute: Annotated[int, Field(ge=1)] = 5
    groq_max_per_day: Annotated[int, Field(ge=1)] = 90

    @property
    def is_production(self) -> bool:
        return self.app_env is AppEnv.PRODUCTION

    @property
    def revision(self) -> str:
        return self.render_git_commit or self.app_revision

    @property
    def staff_codes(self) -> dict[str, SecretStr]:
        if self.staff_access is None:
            return {}
        pairs = (entry.partition(":") for entry in self.staff_access.get_secret_value().split(","))
        return {name.strip(): SecretStr(code.strip()) for name, _, code in pairs}

    @property
    def sqlalchemy_url(self) -> URL | None:
        if self.database_url is None:
            return None
        return parse_database_url(
            self.database_url.get_secret_value(), production=self.is_production
        )

    @field_validator("app_encryption_key")
    @classmethod
    def _encryption_key_is_32_bytes(cls, value: SecretStr | None) -> SecretStr | None:
        if value is None:
            return None
        try:
            decoded = base64.b64decode(value.get_secret_value(), altchars=b"-_", validate=True)
        except (binascii.Error, ValueError):
            decoded = b""
        if len(decoded) != 32:
            raise ValueError("must be 32 random bytes in URL-safe base64")
        return value

    @field_validator(
        "phone_hash_secret", "tenant_hash_secret", "demo_session_secret", "webhook_secret"
    )
    @classmethod
    def _secret_is_strong(cls, value: SecretStr | None) -> SecretStr | None:
        if value is None:
            return None
        text = value.get_secret_value()
        if len(text) < _MIN_SECRET_LENGTH or len(set(text)) < _MIN_DISTINCT_CHARACTERS:
            raise ValueError("must be a random value of at least 32 characters")
        return value

    @field_validator("staff_access")
    @classmethod
    def _staff_list(cls, value: SecretStr | None) -> SecretStr | None:
        if value is None:
            return None
        pairs = [entry.partition(":") for entry in value.get_secret_value().split(",")]
        names, codes = [name.strip() for name, _, _ in pairs], [code.strip() for *_, code in pairs]
        if not all(_STAFF_NAME.fullmatch(name) for name in names) or len(set(names)) < len(names):
            raise ValueError("must be name:code,name:code with different lower-case names")
        strong = (
            len(c) >= _MIN_STAFF_CODE_LENGTH and len(set(c)) >= _MIN_DISTINCT_CHARACTERS
            for c in codes
        )
        if not all(strong) or len(set(codes)) < len(codes):
            raise ValueError("every code must be different, random and at least 24 characters")
        return value

    @field_validator("cost_assumptions", mode="before")
    @classmethod
    def _cost_json(cls, value: object) -> object:
        """Read as JSON here, so that a mistake is named without repeating the text."""
        if not isinstance(value, str):
            return value
        try:
            return CostAssumptions.model_validate_json(value)
        except ValidationError as exc:
            problems = (
                f"{'.'.join(str(part) for part in error['loc'])} "
                f"{error['msg'].removeprefix('Value error, ')}".strip()
                for error in exc.errors(
                    include_input=False, include_context=False, include_url=False
                )
            )
            raise ValueError("; ".join(problems)) from None

    @field_validator("quiet_hours")
    @classmethod
    def _quiet_hours_format(cls, value: str) -> str:
        if not _QUIET_HOURS.fullmatch(value):
            raise ValueError("must be off or HH:MM-HH:MM in IST")
        return value

    @field_validator("openai_compat_base_url")
    @classmethod
    def _known_free_host(cls, value: str) -> str:
        parts = urlsplit(value)
        if parts.scheme != "https" or parts.netloc != _FALLBACK_HOST:
            raise ValueError(f"must be an https URL on {_FALLBACK_HOST}")
        return value.rstrip("/")

    @field_validator("free_tier_only")
    @classmethod
    def _free_only(cls, value: bool) -> bool:
        if not value:
            raise ValueError("must stay true. Paid providers are not supported")
        return value

    @model_validator(mode="after")
    def _origins_and_production_rules(self) -> Self:
        resolve_tms_origin(self.tms_base_url, allow_loopback=not self.is_production)
        try:
            _ = self.sqlalchemy_url
        except ValueError as exc:
            raise ValueError(f"DATABASE_URL {exc}") from None
        if self.demo_tms_api_key is not None and self.demo_tms_api_key == self.tms_api_key:
            raise ValueError("DEMO_TMS_API_KEY must not be the key in TMS_API_KEY")
        if self.is_production:
            self._check_production_secrets()
            self._check_public_url()
        return self

    def _check_production_secrets(self) -> None:
        values: list[str] = []
        for name in _REQUIRED_IN_PRODUCTION:
            secret: SecretStr | None = getattr(self, name)
            if secret is None:
                raise ValueError(f"{name.upper()} is required in production")
            values.append(secret.get_secret_value())
        if len(set(values)) != len(values):
            raise ValueError("production secrets must all be different from each other")

    def _check_public_url(self) -> None:
        parts = urlsplit(self.public_url or "")
        if parts.scheme != "https" or not parts.hostname or parts.username:
            raise ValueError("PUBLIC_URL must be the public https address in production")


def load_settings() -> Settings:
    try:
        return Settings()
    except ValidationError as exc:
        problems = [
            f"  {'.'.join(str(part) for part in error['loc']).upper() or 'CONFIG'}: "
            f"{error['msg'].removeprefix('Value error, ')}"
            for error in exc.errors(include_input=False, include_context=False, include_url=False)
        ]
        raise ConfigurationRefused("Configuration refused:\n" + "\n".join(problems)) from None
