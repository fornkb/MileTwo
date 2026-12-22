"""Judge test hooks. The wire contract is frozen here; behaviour arrives in phase 3.

The router is mounted only when EVAL_HOOKS_ENABLED is true. Otherwise these paths do not
exist and return the same 404 as any unknown path, whatever the body looks like.
"""

from typing import Annotated, Any, NoReturn

from fastapi import APIRouter
from pydantic import BaseModel, Field, SecretStr, StringConstraints

from app.api.errors import ApiError

router = APIRouter(prefix="/api/eval")
_UNAVAILABLE: dict[int | str, dict[str, Any]] = {503: {"description": "Not implemented yet"}}


class StartConversation(BaseModel):
    awb: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=64)]
    tms_api_key: Annotated[SecretStr, Field(min_length=1, max_length=512)]


class CustomerMessage(BaseModel):
    text: Annotated[str, StringConstraints(max_length=4000)]


class AgentMessage(BaseModel):
    text: str


class ConversationStarted(BaseModel):
    conversation_id: str
    messages: list[AgentMessage]


class AgentReplies(BaseModel):
    messages: list[AgentMessage]


def _not_implemented() -> NoReturn:
    raise ApiError(503, "not_implemented", "The conversation engine is not available yet.")


@router.post("/conversations", responses=_UNAVAILABLE)
async def start_conversation(_body: StartConversation) -> ConversationStarted:
    _not_implemented()


@router.post("/conversations/{conversation_id}/messages", responses=_UNAVAILABLE)
async def send_message(conversation_id: str, _body: CustomerMessage) -> AgentReplies:
    _not_implemented()
