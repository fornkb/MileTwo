"""What a person does in a chat: take over, answer, offer, confirm, give back.

Every request names the version of the chat on that person's screen. If the chat moved on, the
answer is 409 and nothing happens, so nobody acts on something they have not read.
"""

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import date, datetime
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Request
from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from app.agent.desk import MAX_TEXT, DeskRefused, Standing
from app.agent.policy import RETURN_WISHES
from app.api.deps import (
    RECIPIENT_CHANGED_TEXT,
    Changer,
    database_trouble,
    demo_used_up,
    services_of,
    too_many,
    unavailable,
)
from app.api.errors import ApiError
from app.core.rules import AddressChange, Payload, PaymentChange, Reattempt, Return, Slot
from app.language.types import Want
from app.outbox.recheck import Finding
from app.safety.promises import PromiseBlocked, promised_words
from app.tms.types import Lane

router = APIRouter(prefix="/api/desk/chats/{conversation_id}")
writes = APIRouter(prefix="/api/desk/writes/{write_id}")
_CHECK_SECONDS = 12.0

# 409: the screen is out of date, or somebody else is responsible. Reload the case.
_CONFLICTS = {
    "already_taken": "Somebody else has taken this chat over.",
    "changed_meanwhile": "The chat changed. Please look at it again.",
    "state_changed": "The chat changed. Please look at it again.",
    "message_id_reused": "This client_id already belongs to another message. Use a new one.",
    "not_pending": "This offer is no longer open.",
    "not_owner": "Take the chat over first.",
    "not_agreed": "The customer has not said yes to this offer.",
    "suppressed": "The customer wants no more messages.",
    "chat_is_over": "This chat has ended. A newer one replaced it.",
    "write_running": "A change of this parcel is still running. Please wait for its result.",
    "conflicting_write": "Another change of this parcel stands in the way.",
    "already_done": "This delivery is already settled.",
    "case_not_active": "This failed delivery is no longer open.",
    "tenant_expired": "This demo has ended.",
    "recipient_changed": RECIPIENT_CHANGED_TEXT,
}
# 422: the request itself cannot be done.
_INVALID = {
    "empty": "Please write a message.",
    "too_long": "The message is too long.",
    "action_not_allowed": "The brand does not allow this.",
    "already_prepaid": "This order is already paid or marked as prepaid.",
    "not_paid": "Only a paid parcel may be left with security.",
    "date_past": "This day is over.",
    "slot_over": "This time is over.",
    "date_too_far": "This day is too far ahead.",
    "sunday": "There is no delivery on Sundays.",
    "pincode_unserved": "The courier does not deliver to this pincode.",
}

ClientId = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9\-]{8,50}$")]
Line = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    version: Annotated[int, Field(ge=1)]


class Move(_Body):
    pass


class Say(_Body):
    text: Annotated[str, StringConstraints(max_length=MAX_TEXT)]
    client_id: ClientId


class NewTime(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action: Literal["reattempt"]
    date: date
    slot: Slot
    note: Literal["", "CALL BEFORE ARRIVAL", "HAND TO FAMILY AT HOME", "LEAVE WITH SECURITY"] = ""


class NewAddress(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    action: Literal["address"]
    line1: Line
    landmark: Line
    city: Line
    pincode: Annotated[str, StringConstraints(pattern=r"^[1-9][0-9]{5}$")]


class PayOnline(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action: Literal["payment_mode"]


class SendBack(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action: Literal["rto"]
    reason: Literal["requested", "not_ordered"]


class Offer(_Body):
    change: Annotated[NewTime | NewAddress | PayOnline | SendBack, Field(discriminator="action")]
    client_id: ClientId


class Confirm(_Body):
    offer_id: UUID


class ChatNow(BaseModel):
    version: int
    state: str
    owner: Literal["ai", "human"]
    operator: str | None


class Execution(ChatNow):
    # "running": the truth is not known yet. The result appears in the case by itself.
    result: Literal["done", "not_done", "needs_review", "running"]


class Verification(BaseModel):
    """What one more look at the TMS showed. Only `proven` changes something here."""

    finding: Literal["proven", "unchanged", "different", "not_in_doubt"]
    checked_at: datetime
    message: str


_FINDINGS = {
    "proven": "The courier shows exactly this change. It is done.",
    "unchanged": "The courier shows the parcel as before. That does not prove that nothing"
    " happened, so the change stays locked.",
    "different": "The courier shows something else than this change. It stays locked."
    " Compare the parcel there.",
    "not_in_doubt": "This change is not in doubt, so there was nothing to check.",
}


@writes.post("/verify")
async def verify(write_id: UUID, request: Request, scope: Changer) -> Verification:
    """Reads the parcel once and compares. It never sends anything and unlocks nothing."""
    services = services_of(request)
    wait = services.write_checks.wait_for(str(write_id))
    if wait is not None:
        raise too_many(wait)
    with database_trouble():
        try:
            checked = await services.rechecks.look(
                write_id,
                lane=Lane.START,
                deadline=services.clock.monotonic() + _CHECK_SECONDS,
                actor=scope.actor,
                tenant_id=scope.tenant_id,
            )
        except LookupError:
            raise ApiError(404, "not_found", "Not found.") from None
    if checked.finding is Finding.NOT_READABLE:
        raise unavailable(checked.retry_after or 10)
    finding = checked.finding.value
    return Verification(finding=finding, checked_at=checked.at, message=_FINDINGS[finding])


@router.post("/take-over")
async def take_over(conversation_id: UUID, body: Move, request: Request, scope: Changer) -> ChatNow:
    with _answers():
        return _now(
            await services_of(request).desk.take_over(
                scope.tenant_id, conversation_id, scope.operator, version=body.version
            )
        )


@router.post("/give-back")
async def give_back(conversation_id: UUID, body: Move, request: Request, scope: Changer) -> ChatNow:
    with _answers():
        return _now(
            await services_of(request).desk.give_back(
                scope.tenant_id, conversation_id, scope.operator, version=body.version
            )
        )


@router.post("/confirm-recipient")
async def confirm_recipient(
    conversation_id: UUID, body: Move, request: Request, scope: Changer
) -> ChatNow:
    with _answers():
        return _now(
            await services_of(request).desk.confirm_recipient(
                scope.tenant_id, conversation_id, scope.operator, version=body.version
            )
        )


@router.post("/messages")
async def say(conversation_id: UUID, body: Say, request: Request, scope: Changer) -> ChatNow:
    with _answers(body.text):
        return _now(
            await services_of(request).desk.say(
                scope.tenant_id,
                conversation_id,
                scope.operator,
                body.text,
                version=body.version,
                client_id=body.client_id,
            )
        )


@router.post("/offers")
async def offer(conversation_id: UUID, body: Offer, request: Request, scope: Changer) -> ChatNow:
    with _answers():
        return _now(
            await services_of(request).desk.offer(
                scope.tenant_id,
                conversation_id,
                scope.operator,
                _payload(body.change),
                version=body.version,
                client_id=body.client_id,
            )
        )


@router.post("/confirm")
async def confirm(
    conversation_id: UUID, body: Confirm, request: Request, scope: Changer
) -> Execution:
    with _answers():
        done = await services_of(request).desk.confirm(
            scope.tenant_id,
            conversation_id,
            scope.operator,
            body.offer_id,
            version=body.version,
        )
    results: dict[str, Literal["done", "not_done", "needs_review", "running"]] = {
        "SUCCEEDED": "done",
        "FAILED": "not_done",
        "CANCELLED": "not_done",
        "REVIEW": "needs_review",
    }
    now = _now(done.standing)
    return Execution(**now.model_dump(), result=results.get(done.ending, "running"))


def _payload(change: NewTime | NewAddress | PayOnline | SendBack) -> Payload:
    if isinstance(change, NewTime):
        return Reattempt(date=change.date, slot=change.slot, note=change.note)
    if isinstance(change, NewAddress):
        return AddressChange(
            line1=change.line1,
            landmark=change.landmark,
            city=change.city,
            pincode=change.pincode,
        )
    if isinstance(change, PayOnline):
        return PaymentChange()
    wish = Want.RETURN if change.reason == "requested" else Want.NOT_ORDERED
    return Return(reason=RETURN_WISHES[wish])


def _now(standing: Standing) -> ChatNow:
    return ChatNow(
        version=standing.version,
        state=standing.state,
        owner="ai" if standing.owner == "AI" else "human",
        operator=standing.operator,
    )


@contextmanager
def _answers(text: str = "") -> Iterator[None]:
    """Every refusal as an honest HTTP answer. A chat of somebody else does not exist here."""
    try:
        with database_trouble():
            yield
    except PromiseBlocked:
        found = promised_words(text)  # only for the person who just typed it
        what = "This" if found is None else f"“{found}”"
        raise ApiError(
            422,
            "promise_blocked",
            f"{what} sounds like money, and nobody here can promise that. Change the text.",
        ) from None
    except DeskRefused as refused:
        code = refused.code
        if code in ("unknown_chat", "unknown_offer"):
            raise ApiError(404, "not_found", "Not found.") from None
        if code == "demo_limit":
            raise demo_used_up() from None
        if code == "pincode_unchecked":
            raise ApiError(
                503,
                code,
                "The pincode could not be checked right now. Please try again.",
                headers={"Retry-After": "5"},
            ) from None
        if code in _INVALID:
            raise ApiError(422, code, _INVALID[code]) from None
        message = _CONFLICTS.get(code, "This is not possible right now.")
        raise ApiError(409, code, message) from None
