"""The contract between our rules and a model. A model may only fill in this one closed form.

It never sees a raw message, a name, an address or an order, and it never writes a reply.
Whatever it answers is checked again here, and nothing it says can confirm or book anything.
"""

from dataclasses import dataclass
from enum import StrEnum
from typing import Literal, Protocol

from pydantic import BaseModel, ConfigDict


class Intent(StrEnum):
    RESCHEDULE = "reschedule"
    FIX_ADDRESS = "fix_address"
    PAY_ONLINE = "pay_online"
    RETURN_ORDER = "return_order"
    NOT_ORDERED = "not_ordered"
    ASK_DISCOUNT_OR_REFUND = "ask_discount_or_refund"
    ABUSE = "abuse"
    OFF_TOPIC = "off_topic"
    YES = "yes"
    NO = "no"
    OPT_OUT = "opt_out"
    WANT_HUMAN = "want_human"
    UNCLEAR = "unclear"


Day = Literal[
    "none",
    "today",
    "tomorrow",
    "day_after_tomorrow",
    "in_3_days",
    "mon",
    "tue",
    "wed",
    "thu",
    "fri",
    "sat",
    "sun",
    "later",
    "relative_to_proposal",
]


class Classified(BaseModel):
    """Every field is required and nothing else is accepted, so a half answer is no answer."""

    model_config = ConfigDict(extra="forbid", frozen=True, strict=True, hide_input_in_errors=True)

    intent: Intent
    day: Day
    slot: Literal["none", "morning", "afternoon", "evening"]
    talks_about_past: bool
    says_courier_never_came: bool
    courier_note: Literal["none", "call_before", "hand_to_family", "leave_with_security"]
    language: Literal["en", "hinglish", "hi", "ta"]


@dataclass(frozen=True, slots=True)
class SafeInput:
    """The whole outbound message. Only app/safety/outbound.py may build `customer_message`."""

    bot_last_question: str  # a template key of ours, or "none"
    state: str
    customer_message: str


@dataclass(frozen=True, slots=True)
class Call:
    """One request to one provider. Safe to store and to log."""

    provider: str  # "gemini" or "groq"
    model: str
    outcome: str  # "ok" or a short reason code, never a provider's own error text
    latency_ms: int
    input_tokens: int | None = None
    output_tokens: int | None = None


@dataclass(frozen=True, slots=True)
class Answer:
    """`result` is None when no model could or should answer. `reason` then says why."""

    result: Classified | None
    reason: str = "ok"
    calls: tuple[Call, ...] = ()


class Classifier(Protocol):
    """Injected, so tests can use a stub. Must never raise and never outlive `deadline`."""

    async def classify(self, safe: SafeInput, deadline: float) -> Answer:
        """`deadline` is a value of Clock.monotonic()."""
        ...
