"""Gemini Developer API: generateContent over REST with a JSON schema.

Checked against the official reference in December 2026:
- `responseMimeType` with `responseJsonSchema` asks for JSON that follows our schema.
- `thinkingLevel` needs Gemini 3 or newer, and thinking counts towards `maxOutputTokens`.
  Filling in our form needs little of it, so we ask for the least that the model accepts:
  "minimal" for Flash-Lite, "low" for the other Flash models.
- Gemini 3.6 Flash and newer accept `temperature` but ignore it.
- A blocked prompt has `promptFeedback.blockReason` and no candidate.
"""

from datetime import datetime
from typing import Any, Final
from urllib.parse import quote

import httpx
from pydantic import BaseModel, SecretStr, ValidationError

from app.ai.provider import MAX_OUTPUT_TOKENS, Outcome, Reply, build_http, post, read_form
from app.ai.schema import GEMINI_SCHEMA

ORIGIN: Final = "https://generativelanguage.googleapis.com"

_REFUSED: Final = frozenset({"SAFETY", "RECITATION", "BLOCKLIST", "PROHIBITED_CONTENT", "SPII"})


class _Part(BaseModel):
    text: str = ""
    thought: bool = False


class _Content(BaseModel):
    parts: list[_Part] = []


class _Candidate(BaseModel):
    content: _Content = _Content()
    finishReason: str | None = None


class _PromptFeedback(BaseModel):
    blockReason: str | None = None


class _Usage(BaseModel):
    promptTokenCount: int | None = None
    candidatesTokenCount: int | None = None
    thoughtsTokenCount: int | None = None


class _Generated(BaseModel):
    candidates: list[_Candidate] = []
    promptFeedback: _PromptFeedback = _PromptFeedback()
    usageMetadata: _Usage = _Usage()


class Gemini:
    name = "gemini"

    def __init__(
        self, key: SecretStr, model: str, *, transport: httpx.AsyncBaseTransport | None = None
    ) -> None:
        self.model = model
        self._key = key
        self._http = build_http(ORIGIN, transport=transport)

    async def ask(self, system: str, user: str, *, seconds: float, now: datetime) -> Reply:
        reply = await post(
            self._http,
            f"/v1beta/models/{quote(self.model, safe='')}:generateContent",
            _request(self.model, system, user),
            key_header="x-goog-api-key",
            key=self._key,
            seconds=seconds,
            now=now,
        )
        return reply if isinstance(reply, Reply) else _read(reply.content)

    async def aclose(self) -> None:
        await self._http.aclose()


def least_thinking(model: str) -> str:
    return "minimal" if "flash-lite" in model else "low"


def _request(model: str, system: str, user: str) -> dict[str, Any]:
    return {
        "systemInstruction": {"parts": [{"text": system}]},
        "contents": [{"role": "user", "parts": [{"text": user}]}],
        "generationConfig": {
            "responseMimeType": "application/json",
            "responseJsonSchema": GEMINI_SCHEMA,
            "temperature": 0,
            "maxOutputTokens": MAX_OUTPUT_TOKENS,
            "thinkingConfig": {"thinkingLevel": least_thinking(model)},
        },
    }


def _read(content: bytes) -> Reply:
    try:
        generated = _Generated.model_validate_json(content)
    except ValidationError:
        return Reply(Outcome.BAD_REPLY)
    usage = generated.usageMetadata
    spent = usage.promptTokenCount, _sum(usage.candidatesTokenCount, usage.thoughtsTokenCount)
    if generated.promptFeedback.blockReason is not None:
        return Reply(Outcome.REFUSED, None, *spent)
    if not generated.candidates:
        return Reply(Outcome.BAD_REPLY, None, *spent)
    candidate = generated.candidates[0]
    if candidate.finishReason in _REFUSED:
        return Reply(Outcome.REFUSED, None, *spent)
    if candidate.finishReason == "LANGUAGE":
        return Reply(Outcome.UNSUPPORTED_LANGUAGE, None, *spent)
    if candidate.finishReason != "STOP":  # cut off, or a reason that we do not know
        return Reply(Outcome.BAD_REPLY, None, *spent)
    text = "".join(part.text for part in candidate.content.parts if not part.thought)
    return read_form(text, input_tokens=spent[0], output_tokens=spent[1])


def _sum(*counts: int | None) -> int | None:
    known = [count for count in counts if count is not None]
    return sum(known) if known else None
