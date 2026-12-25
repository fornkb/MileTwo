"""Chat completions in the OpenAI format, used for Groq only. The settings allow no other host.

Checked against Groq's documentation in December 2026:
- `response_format` with a strict `json_schema` works for the gpt-oss models. It cannot be
  combined with streaming or tools.
- gpt-oss always reasons. "low" is its smallest effort, and `include_reasoning: false` keeps
  that text out of the reply.
- Not described there, so handled defensively: `message.refusal` and "content_filter".
"""

from datetime import datetime
from typing import Any

import httpx
from pydantic import BaseModel, SecretStr, ValidationError

from app.ai.provider import MAX_OUTPUT_TOKENS, Outcome, Reply, build_http, post, read_form
from app.ai.schema import GROQ_SCHEMA


class _Message(BaseModel):
    content: str | None = None
    refusal: str | None = None


class _Choice(BaseModel):
    message: _Message
    finish_reason: str | None = None


class _Usage(BaseModel):
    prompt_tokens: int | None = None
    completion_tokens: int | None = None


class _Completion(BaseModel):
    choices: list[_Choice]
    usage: _Usage | None = None


class OpenAICompatible:
    name = "groq"

    def __init__(
        self,
        key: SecretStr,
        model: str,
        base_url: str,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.model = model
        self._key = key
        self._http = build_http(base_url, transport=transport)

    async def ask(self, system: str, user: str, *, seconds: float, now: datetime) -> Reply:
        reply = await post(
            self._http,
            "/chat/completions",
            _request(self.model, system, user),
            key_header="Authorization",
            key_prefix="Bearer ",
            key=self._key,
            seconds=seconds,
            now=now,
        )
        return reply if isinstance(reply, Reply) else _read(reply.content)

    async def aclose(self) -> None:
        await self._http.aclose()


def _request(model: str, system: str, user: str) -> dict[str, Any]:
    return {
        "model": model,
        "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
        "response_format": {
            "type": "json_schema",
            "json_schema": {"name": "classified", "strict": True, "schema": GROQ_SCHEMA},
        },
        "temperature": 0,
        "max_completion_tokens": MAX_OUTPUT_TOKENS,
        "reasoning_effort": "low",
        "include_reasoning": False,
    }


def _read(content: bytes) -> Reply:
    try:
        completion = _Completion.model_validate_json(content)
    except ValidationError:
        return Reply(Outcome.BAD_REPLY)
    usage = completion.usage or _Usage()
    spent = usage.prompt_tokens, usage.completion_tokens
    if not completion.choices:
        return Reply(Outcome.BAD_REPLY, None, *spent)
    choice = completion.choices[0]
    if choice.message.refusal or choice.finish_reason == "content_filter":
        return Reply(Outcome.REFUSED, None, *spent)
    if choice.finish_reason != "stop":
        return Reply(Outcome.BAD_REPLY, None, *spent)
    return read_form(choice.message.content or "", input_tokens=spent[0], output_tokens=spent[1])
