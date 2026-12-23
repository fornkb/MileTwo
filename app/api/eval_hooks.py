"""Judge test hooks. The wire contract is frozen: exact envelopes, no streaming, no extra fields.

The router is mounted only when EVAL_HOOKS_ENABLED is true. Otherwise these paths do not
exist and return the same 404 as any unknown path, whatever the body looks like.

Both routes use the same engine as every other channel. The key in the request is the only
one ever used for that chat. It is stored encrypted, never logged, and there is no fallback
to a key of our own. The conversation id is random and works as the capability for its chat.
"""

import logging
import math
import re
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Annotated, Any, cast
from uuid import UUID

from fastapi import APIRouter, Request
from pydantic import BaseModel, Field, SecretStr, StringConstraints
from sqlalchemy.exc import SQLAlchemyError

from app.agent.orchestrator import (
    RETRY_SOON_SECONDS,
    KeyRefused,
    NotSettled,
    TmsUnavailable,
    UnknownParcel,
)
from app.agent.store import UnknownConversation
from app.api.errors import ApiError
from app.core.tenants import Source, TenantRefused
from app.logs import log_event
from app.services import Services

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/eval")
MAX_TEXT = 1000

_ERRORS: dict[int | str, dict[str, Any]] = {
    404: {"description": "Unknown AWB or conversation"},
    503: {"description": "Not known yet. Send the same request again after Retry-After"},
}


class StartConversation(BaseModel):
    awb: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=64)]
    tms_api_key: Annotated[SecretStr, Field(max_length=512)]


class CustomerMessage(BaseModel):
    text: Annotated[str, StringConstraints(max_length=MAX_TEXT)]


class AgentMessage(BaseModel):
    text: str


class ConversationStarted(BaseModel):
    conversation_id: str
    messages: list[AgentMessage]


class AgentReplies(BaseModel):
    messages: list[AgentMessage]


@router.post(
    "/conversations", responses={**_ERRORS, 401: {"description": "The TMS refused the key"}}
)
async def start_conversation(body: StartConversation, request: Request) -> ConversationStarted:
    services = _services(request)
    with _as_http_errors():
        tenant = await services.tenants.register(_parse_key(body.tms_api_key), Source.EVAL)
        started = await services.agent.start(tenant, body.awb)
    return ConversationStarted(
        conversation_id=str(started.conversation_id), messages=_messages(started.texts)
    )


@router.post("/conversations/{conversation_id}/messages", responses=_ERRORS)
async def send_message(
    conversation_id: str, body: CustomerMessage, request: Request
) -> AgentReplies:
    services = _services(request)
    with _as_http_errors():
        texts = await services.agent.receive(
            _parse_id(conversation_id), body.text, source=Source.EVAL
        )
    return AgentReplies(messages=_messages(texts))


def _messages(texts: list[str]) -> list[AgentMessage]:
    return [AgentMessage(text=text) for text in texts]


def _services(request: Request) -> Services:
    services = cast("Services | None", request.app.state.services)
    if services is None:
        raise _unavailable()
    return services


def _parse_key(raw: SecretStr) -> SecretStr:
    """What cannot stand in a header is not a key, so it is refused like any wrong key."""
    key = raw.get_secret_value().strip()
    if re.fullmatch(r"[!-~]+", key) is None:
        raise KeyRefused
    return SecretStr(key)


def _parse_id(raw: str) -> UUID:
    try:
        return UUID(raw)
    except ValueError:
        raise UnknownConversation from None


@contextmanager
def _as_http_errors() -> Iterator[None]:
    try:
        yield
    except (KeyRefused, TenantRefused):
        raise ApiError(401, "key_refused", "The TMS key was not accepted.") from None
    except UnknownParcel:
        raise ApiError(404, "unknown_awb", "No failed delivery for this AWB.") from None
    except UnknownConversation:
        raise ApiError(404, "unknown_conversation", "No such conversation.") from None
    except (TmsUnavailable, NotSettled) as wait:
        raise _unavailable(wait.retry_after) from None
    except (SQLAlchemyError, OSError, TimeoutError) as error:
        log_event(logger, logging.WARNING, "database_trouble", error_type=type(error).__name__)
        raise _unavailable() from None


def _unavailable(retry_after: float = RETRY_SOON_SECONDS) -> ApiError:
    """It never says that a write failed, because it may still complete."""
    return ApiError(
        503,
        "try_again",
        "No verified answer yet. Please send the same request again.",
        headers={"Retry-After": str(max(1, math.ceil(retry_after)))},
    )
