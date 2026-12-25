"""Ask one free model, then at most one other. Otherwise the caller stays with its own rules.

- Both get exactly the same masked text, and it must have come from `outbound.project`.
- One request each, no retry, and one time limit for both together.
- A refusal ends it. Showing a blocked message to a second company would not be right.
"""

import logging
import re
from asyncio import timeout as time_limit
from collections.abc import Sequence
from typing import Final

import httpx
from pydantic import SecretStr

from app.ai.gemini import Gemini
from app.ai.limits import Caps, Limits, Ticket
from app.ai.openai_compat import OpenAICompatible
from app.ai.prompt import SYSTEM_PROMPT, user_message
from app.ai.provider import Outcome, Provider, Reply
from app.ai.types import Answer, Call, SafeInput
from app.clock import Clock
from app.config import Settings
from app.logs import log_event
from app.safety.outbound import is_projection

logger = logging.getLogger(__name__)

# While a second provider could still answer, the first may not use up all the time.
FIRST_SHARE: Final = 0.65

_OUR_NAME: Final = re.compile(r"[A-Za-z][A-Za-z_]{0,39}")  # a template key or a state


class FreeClassifier:
    def __init__(
        self, providers: Sequence[Provider], limits: Limits, clock: Clock, *, timeout_seconds: float
    ) -> None:
        self._providers = tuple(providers)
        self._limits = limits
        self._clock = clock
        self._timeout = timeout_seconds

    async def classify(self, safe: SafeInput, deadline: float) -> Answer:
        ends = min(deadline, self._clock.monotonic() + self._timeout)
        calls: list[Call] = []
        try:
            if not _is_masked(safe):
                return Answer(None, Outcome.NOT_MASKED.value)
            if not await self._take_slot(ends):
                return Answer(None, Outcome.BUSY.value)
            try:
                return await self._ask_in_turn(user_message(safe), ends, calls)
            finally:
                self._limits.slots.release()
        except Exception as exc:  # a bug of ours must not cost the customer an answer
            log_event(logger, logging.ERROR, "ai_failed", error_type=type(exc).__name__)
            return Answer(None, Outcome.INTERNAL_ERROR.value, tuple(calls))

    def seed(self, provider: str, used_today: int) -> None:
        """Restore the daily count once after a restart. A provider without a key is ignored."""
        if any(each.name == provider for each in self._providers):
            self._limits.seed(provider, used_today)

    async def aclose(self) -> None:
        for provider in self._providers:
            await provider.aclose()

    async def _take_slot(self, ends: float) -> bool:
        try:
            async with time_limit(max(0.0, ends - self._clock.monotonic())):
                await self._limits.slots.acquire()
        except TimeoutError:
            return False
        return True

    async def _ask_in_turn(self, user: str, ends: float, calls: list[Call]) -> Answer:
        reason = Outcome.NOT_CONFIGURED
        for at, provider in enumerate(self._providers):
            left = ends - self._clock.monotonic()
            if left <= 0:
                reason = Outcome.TIMEOUT
                break
            ticket = self._limits.gate(provider.name).enter()
            if isinstance(ticket, Outcome):
                reason = ticket
                _log(provider, reason, 0)
                continue
            others = self._providers[at + 1 :]
            if any(self._limits.gate(other.name).blocked() is None for other in others):
                left *= FIRST_SHARE
            reply = await self._call(provider, ticket, user, left, calls)
            if reply.result is not None:
                return Answer(reply.result, Outcome.OK.value, tuple(calls))
            reason = reply.outcome
            if reason is Outcome.REFUSED:
                break
        return Answer(None, reason.value, tuple(calls))

    async def _call(
        self, provider: Provider, ticket: Ticket, user: str, seconds: float, calls: list[Call]
    ) -> Reply:
        started = self._clock.monotonic()
        reply: Reply | None = None
        try:
            reply = await provider.ask(SYSTEM_PROMPT, user, seconds=seconds, now=self._clock.now())
        finally:  # also when the turn is cancelled, or a probe would stay out for ever
            self._limits.gate(provider.name).leave(
                ticket,
                reply.outcome if reply else None,
                reply.retry_after if reply else None,
            )
        latency = round((self._clock.monotonic() - started) * 1000)
        calls.append(
            Call(
                provider.name,
                provider.model,
                reply.outcome.value,
                latency,
                reply.input_tokens,
                reply.output_tokens,
            )
        )
        _log(provider, reply.outcome, latency)
        return reply


def _is_masked(safe: SafeInput) -> bool:
    """Masking twice changes nothing, so text that would still change was never masked."""
    ours = _OUR_NAME.fullmatch(safe.bot_last_question) and _OUR_NAME.fullmatch(safe.state)
    return bool(ours) and is_projection(safe.customer_message)


def _log(provider: Provider, outcome: Outcome, latency: int) -> None:
    log_event(
        logger,
        logging.INFO if outcome is Outcome.OK else logging.WARNING,
        "ai_call",
        route=provider.name,
        status=outcome.value,
        duration_ms=latency,
    )


def build_classifier(
    settings: Settings, clock: Clock, *, transport: httpx.AsyncBaseTransport | None = None
) -> FreeClassifier | None:
    """None when AI is switched off or no key is set. The app then works by its own rules."""
    if not settings.ai_enabled:
        return None
    providers: list[Provider] = []
    if key := _usable(settings.gemini_api_key):
        providers.append(Gemini(key, settings.gemini_model, transport=transport))
    if key := _usable(settings.groq_api_key):
        providers.append(
            OpenAICompatible(
                key, settings.groq_model, settings.openai_compat_base_url, transport=transport
            )
        )
    if not providers:
        return None
    caps = {
        Gemini.name: Caps(settings.gemini_max_per_minute, settings.gemini_max_per_day),
        OpenAICompatible.name: Caps(settings.groq_max_per_minute, settings.groq_max_per_day),
    }
    limits = Limits(clock, caps, max_concurrent=settings.ai_max_concurrent)
    return FreeClassifier(providers, limits, clock, timeout_seconds=settings.ai_timeout_seconds)


def _usable(key: SecretStr | None) -> SecretStr | None:
    return key if key is not None and key.get_secret_value().strip() else None
