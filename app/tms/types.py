"""What the TMS accepts and returns, as observed in docs/tms-findings.md.

Rows hold customer data, so these models never print their contents.
"""

from dataclasses import dataclass, field
from datetime import date, datetime
from enum import IntEnum, StrEnum
from typing import Annotated, Any
from uuid import UUID

from pydantic import (
    AliasChoices,
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    SecretStr,
    ValidationError,
    ValidatorFunctionWrapHandler,
    WrapValidator,
    field_validator,
)


class Lane(IntEnum):
    """Who goes first when a key's call budget is short. Lower wins."""

    OPT_OUT = 0
    INTERACTIVE = 1
    START = 2
    RECONCILE = 3
    POLL = 4


class Action(StrEnum):
    REATTEMPT = "reattempt"
    ADDRESS = "address"
    PAYMENT_MODE = "payment_mode"
    RTO = "rto"
    OPT_OUT = "opt_out"

    @property
    def path(self) -> str:
        return self.value.replace("_", "-")


@dataclass(frozen=True, slots=True)
class Credential:
    """A TMS key and the identity its call budget follows."""

    id: UUID
    key: SecretStr = field(repr=False)


# --- Wire models


class Wire(BaseModel):
    model_config = ConfigDict(extra="ignore", frozen=True, hide_input_in_errors=True)

    @field_validator("*", mode="before")
    @classmethod
    def _without_nul(cls, value: Any) -> Any:
        """Valid in JSON, but Postgres cannot store it."""
        return value.replace("\x00", "") if isinstance(value, str) else value

    def __repr__(self) -> str:
        return f"<{type(self).__name__}>"

    __str__ = __repr__


class Customer(Wire):
    name: str | None = None
    phone: str | None = None
    preferred_language: str | None = None
    # Never seen on the sandbox (E16). Read it if the TMS starts sending one.
    customer_id: str | None = Field(None, validation_alias=AliasChoices("customer_id", "id"))


class Address(Wire):
    line1: str | None = None
    landmark: str | None = None
    city: str | None = None
    pincode: str | None = None


class NdrRow(Wire):
    ndr_id: str = Field(min_length=1, max_length=64)
    awb: str = Field(min_length=1, max_length=64)
    brand: str = Field(max_length=120)
    reason_code: str = Field(max_length=64)
    courier_remark: str | None = None
    attempt_no: int = Field(ge=0, le=10_000)
    attempted_at: AwareDatetime
    payment_mode: str = Field(max_length=32)
    cod_amount: float | None = Field(None, ge=0, le=9_999_999_999.99, allow_inf_nan=False)
    customer: Customer
    address: Address
    items: list[dict[str, Any]] = []
    status: str | None = None

    @field_validator("attempted_at")
    @classmethod
    def _real_time(cls, value: datetime) -> datetime:
        """0001-01-01 is how some systems write "no time". It would count as a huge delay."""
        if not 2000 <= value.year < 2100:
            raise ValueError("not a real time")
        return value


def _row_or_none(raw: Any, parse: ValidatorFunctionWrapHandler) -> NdrRow | None:
    try:
        row: NdrRow = parse(raw)
    except ValidationError:
        return None
    return row


class NdrPage(Wire):
    """One row that we cannot read must not hide the other parcels on its page."""

    rows: list[Annotated[NdrRow | None, WrapValidator(_row_or_none)]] = Field(
        validation_alias="data"
    )
    page: int
    per_page: int
    total: int
    next_page: int | None

    @property
    def data(self) -> list[NdrRow]:
        return [row for row in self.rows if row is not None]

    @property
    def unreadable(self) -> int:
        return self.rows.count(None)


class NextAttempt(Wire):
    date: date
    slot: str


class TimelineEvent(Wire):
    at: AwareDatetime
    event: str
    detail: str | None = None


class ShipmentState(Wire):
    """The fields that every write returns and every shipment read repeats."""

    awb: str
    status: str
    payment_mode: str
    next_attempt: NextAttempt | None
    address: Address
    opted_out: bool


class ShipmentView(ShipmentState):
    brand: str | None = None
    timeline: list[TimelineEvent]


class PincodeView(Wire):
    valid: bool
    serviceable: bool


# --- Results


class Failure(StrEnum):
    """Why a call gave no usable answer. Safe to log and store."""

    NOT_SENT = "not_sent"  # the connection never opened
    BUDGET = "budget"  # our own call budget or deadline, so nothing was sent
    THROTTLED = "throttled"  # 429
    TIMEOUT = "timeout"
    DISCONNECTED = "disconnected"
    SERVER_ERROR = "server_error"  # 5xx
    MALFORMED = "malformed"  # a reply we cannot trust, including a redirect
    REJECTED = "rejected"  # a definite 4xx with an error code
    UNAUTHORIZED = "unauthorized"  # 401 or 403


# After these the TMS may have saved the write.
AMBIGUOUS = frozenset(
    {Failure.TIMEOUT, Failure.DISCONNECTED, Failure.SERVER_ERROR, Failure.MALFORMED}
)


class TmsReadFailed(Exception):
    def __init__(
        self,
        failure: Failure,
        *,
        status: int | None = None,
        code: str | None = None,
        retry_after: float | None = None,
    ) -> None:
        super().__init__(failure.value)
        self.failure = failure
        self.status = status
        self.code = code
        self.retry_after = retry_after


@dataclass(frozen=True, slots=True)
class WriteResult:
    """One attempt at a write. `accepted` is a claim to check, not yet proof."""

    accepted: ShipmentState | None = None
    failure: Failure | None = None
    status: int | None = None
    code: str | None = None
    retry_after: float | None = None

    @property
    def ambiguous(self) -> bool:
        return self.failure in AMBIGUOUS
