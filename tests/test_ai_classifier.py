"""Two stubbed free providers behind one classifier. No test here can reach the network."""

import asyncio
import json
import logging
from collections.abc import Awaitable, Callable, Iterator
from typing import Any

import httpx
import pytest

from app.ai.classifier import FIRST_SHARE, FreeClassifier, build_classifier
from app.ai.limits import FAILURES_TO_OPEN, OPEN_SECONDS
from app.ai.prompt import SYSTEM_PROMPT, user_message
from app.ai.provider import MAX_REPLY_BYTES
from app.ai.schema import GEMINI_SCHEMA, GROQ_SCHEMA
from app.ai.types import Answer, Classifier, Intent, SafeInput
from app.config import Settings
from app.safety.outbound import Known, project
from tests.conftest import FakeClock

GEMINI_KEY = "gemini-key-Zq81"
GROQ_KEY = "groq-key-Xw27"
KEYS = {"gemini_api_key": GEMINI_KEY, "groq_api_key": GROQ_KEY}
SAFE = SafeInput("ask_when", "COLLECTING", "yaar thoda jhol hai, agle hafte dekhte hain")
FORM: dict[str, object] = {
    "intent": "reschedule",
    "day": "later",
    "slot": "none",
    "talks_about_past": False,
    "says_courier_never_came": False,
    "courier_note": "none",
    "language": "hinglish",
}
UNCLEAR = {**FORM, "intent": "unclear", "day": "none"}

type Stub = Callable[[httpx.Request], httpx.Response | Awaitable[httpx.Response]]


def gemini(form: object = FORM, *, reason: str = "STOP", **more: object) -> httpx.Response:
    text = form if isinstance(form, str) else json.dumps(form)
    parts = [{"text": "let me think", "thought": True}, {"text": text}]
    candidate = {"content": {"role": "model", "parts": parts}, "finishReason": reason}
    usage = {"promptTokenCount": 900, "candidatesTokenCount": 60, "thoughtsTokenCount": 40}
    return httpx.Response(200, json={"candidates": [candidate], "usageMetadata": usage, **more})


def groq(form: object = FORM, *, reason: str = "stop", **message: object) -> httpx.Response:
    text = form if isinstance(form, str) else json.dumps(form)
    choice = {
        "index": 0,
        "message": {"role": "assistant", "content": text, **message},
        "finish_reason": reason,
    }
    usage = {"prompt_tokens": 850, "completion_tokens": 70, "total_tokens": 920}
    return httpx.Response(200, json={"choices": [choice], "usage": usage})


class Providers:
    """Answers both hosts and remembers every request."""

    def __init__(self) -> None:
        self.gemini: Stub = lambda _: gemini()
        self.groq: Stub = lambda _: groq()
        self.requests: list[httpx.Request] = []

    async def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        hosts = {"generativelanguage.googleapis.com": self.gemini, "api.groq.com": self.groq}
        response = hosts[request.url.host](request)
        return response if isinstance(response, httpx.Response) else await response

    @property
    def asked(self) -> list[str]:
        names = {"generativelanguage.googleapis.com": "gemini", "api.groq.com": "groq"}
        return [names[request.url.host] for request in self.requests]


@pytest.fixture
def providers() -> Providers:
    return Providers()


type Build = Callable[..., FreeClassifier]


@pytest.fixture
def build(
    make_settings: Callable[..., Settings], fake_clock: FakeClock, providers: Providers
) -> Build:
    def make(**values: Any) -> FreeClassifier:
        settings = make_settings(**{**KEYS, **values})
        classifier = build_classifier(
            settings, fake_clock, transport=httpx.MockTransport(providers)
        )
        assert classifier is not None
        return classifier

    return make


@pytest.fixture
def ask(build: Build, fake_clock: FakeClock) -> Callable[..., Awaitable[Answer]]:
    classifier: FreeClassifier | None = None

    async def once(safe: SafeInput = SAFE, seconds: float = 20) -> Answer:
        nonlocal classifier
        classifier = classifier or build()
        return await classifier.classify(safe, fake_clock.monotonic() + seconds)

    return once


type Ask = Callable[..., Awaitable[Answer]]


def outcomes(answer: Answer) -> list[tuple[str, str]]:
    return [(call.provider, call.outcome) for call in answer.calls]


def fails(error: Exception) -> Stub:
    def raise_it(_: httpx.Request) -> httpx.Response:
        raise error

    return raise_it


# --- What is asked, and how


async def test_gemini_answers_and_groq_is_not_asked(ask: Ask, providers: Providers) -> None:
    answer = await ask()
    assert answer.result is not None
    assert answer.result.intent is Intent.RESCHEDULE
    assert answer.reason == "ok"
    assert providers.asked == ["gemini"]
    (call,) = answer.calls
    assert (call.model, call.outcome) == ("gemini-3.5-flash-lite", "ok")
    assert (call.input_tokens, call.output_tokens) == (900, 100)  # thinking counts as output


async def test_the_gemini_request(ask: Ask, providers: Providers) -> None:
    await ask()
    (request,) = providers.requests
    assert str(request.url) == (
        "https://generativelanguage.googleapis.com/v1beta/models/"
        "gemini-3.5-flash-lite:generateContent"
    )
    assert request.headers["x-goog-api-key"] == GEMINI_KEY
    assert "authorization" not in request.headers
    body = json.loads(request.content)
    assert body["systemInstruction"]["parts"] == [{"text": SYSTEM_PROMPT}]
    assert body["contents"] == [{"role": "user", "parts": [{"text": user_message(SAFE)}]}]
    config = body["generationConfig"]
    assert config["responseMimeType"] == "application/json"
    assert config["responseJsonSchema"] == GEMINI_SCHEMA
    assert config["temperature"] == 0
    assert config["maxOutputTokens"] <= 1024
    assert body.keys() == {"systemInstruction", "contents", "generationConfig"}  # no tools


@pytest.mark.parametrize(
    ("model", "level"), [("gemini-3.5-flash-lite", "minimal"), ("gemini-3.8-flash", "low")]
)
async def test_every_model_thinks_as_little_as_it_can(
    build: Build, providers: Providers, model: str, level: str
) -> None:
    await build(gemini_model=model).classify(SAFE, 1_000_000)
    config = json.loads(providers.requests[0].content)["generationConfig"]
    assert config["thinkingConfig"] == {"thinkingLevel": level}


async def test_the_groq_request(ask: Ask, providers: Providers) -> None:
    providers.gemini = lambda _: httpx.Response(503)
    await ask()
    request = providers.requests[1]
    assert str(request.url) == "https://api.groq.com/openai/v1/chat/completions"
    assert request.headers["authorization"] == f"Bearer {GROQ_KEY}"
    assert "x-goog-api-key" not in request.headers
    body = json.loads(request.content)
    assert body["model"] == "openai/gpt-oss-20b"
    assert body["response_format"] == {
        "type": "json_schema",
        "json_schema": {"name": "classified", "strict": True, "schema": GROQ_SCHEMA},
    }
    assert body["temperature"] == 0
    assert body["max_completion_tokens"] <= 1024
    assert not {"stream", "tools", "tool_choice"} & body.keys()


async def test_both_get_the_same_bytes_and_no_foreign_key(ask: Ask, providers: Providers) -> None:
    providers.gemini = lambda _: httpx.Response(500)
    await ask()
    first, second = (json.loads(request.content) for request in providers.requests)
    texts = [part["text"] for part in first["contents"][0]["parts"]]
    assert texts == [second["messages"][1]["content"]]
    assert first["systemInstruction"]["parts"][0]["text"] == second["messages"][0]["content"]
    for request, foreign in zip(providers.requests, (GROQ_KEY, GEMINI_KEY), strict=True):
        assert foreign not in repr(request.headers.raw)
        for key in (GEMINI_KEY, GROQ_KEY):
            assert key not in str(request.url)
            assert key.encode() not in request.content


async def test_cookies_and_redirects_are_ignored(ask: Ask, providers: Providers) -> None:
    providers.gemini = lambda _: httpx.Response(
        302, headers={"Location": "https://api.groq.com/steal", "Set-Cookie": "id=1"}
    )
    first, _ = await ask(), await ask()
    assert outcomes(first) == [("gemini", "unavailable"), ("groq", "ok")]
    assert [request.url.path for request in providers.requests[1::2]] == [
        "/openai/v1/chat/completions"
    ] * 2
    assert all("cookie" not in request.headers for request in providers.requests)


# --- When the second one is asked


@pytest.mark.parametrize(
    ("stub", "outcome"),
    [
        (lambda _: httpx.Response(429), "quota"),
        (lambda _: httpx.Response(500), "unavailable"),
        (lambda _: httpx.Response(503), "unavailable"),
        (lambda _: httpx.Response(401), "rejected"),
        (lambda _: httpx.Response(404), "rejected"),
        (fails(httpx.ConnectError("no route")), "unavailable"),
        (fails(httpx.ReadTimeout("slow")), "timeout"),
        (lambda _: httpx.Response(200, content=b"<html>"), "bad_reply"),
        (lambda _: httpx.Response(200, json={}), "bad_reply"),
        (lambda _: httpx.Response(200, json=[]), "bad_reply"),
        (lambda _: gemini("Sure! Here it is"), "bad_reply"),
        (lambda _: gemini('{"intent": "yes"'), "bad_reply"),
        (lambda _: gemini({**FORM, "note": "hi"}), "bad_reply"),
        (lambda _: gemini({k: v for k, v in FORM.items() if k != "slot"}), "bad_reply"),
        (lambda _: gemini({**FORM, "intent": "book_now"}), "bad_reply"),
        (lambda _: gemini({**FORM, "language": "te"}), "bad_reply"),
        (lambda _: gemini(reason="MAX_TOKENS"), "bad_reply"),
        (lambda _: gemini("", reason="LANGUAGE"), "unsupported_language"),
        (lambda _: httpx.Response(200, content=b" " * (MAX_REPLY_BYTES + 1)), "bad_reply"),
    ],
)
async def test_a_failure_of_the_first_goes_to_the_second(
    stub: Stub, outcome: str, ask: Ask, providers: Providers
) -> None:
    providers.gemini = stub
    answer = await ask()
    assert answer.result is not None
    assert outcomes(answer) == [("gemini", outcome), ("groq", "ok")]
    assert providers.asked == ["gemini", "groq"]


@pytest.mark.parametrize(
    "stub",
    [
        lambda _: httpx.Response(200, json={"promptFeedback": {"blockReason": "SAFETY"}}),
        lambda _: gemini("", reason="SAFETY"),
        lambda _: gemini("", reason="PROHIBITED_CONTENT"),
        lambda _: gemini("", reason="SPII"),
    ],
)
async def test_a_refusal_is_not_shown_to_the_second(
    stub: Stub, ask: Ask, providers: Providers
) -> None:
    providers.gemini = stub
    answer = await ask()
    assert (answer.result, answer.reason) == (None, "refused")
    assert providers.asked == ["gemini"]


async def test_unclear_is_an_answer(ask: Ask, providers: Providers) -> None:
    providers.gemini = lambda _: gemini(UNCLEAR)
    answer = await ask()
    assert answer.result is not None
    assert answer.result.intent is Intent.UNCLEAR
    assert providers.asked == ["gemini"]


@pytest.mark.parametrize(
    ("stub", "reason"),
    [
        (lambda _: groq({**FORM, "extra": 1}), "bad_reply"),
        (lambda _: groq(reason="length"), "bad_reply"),
        (lambda _: groq(None), "bad_reply"),
        (lambda _: groq(FORM, refusal="I cannot"), "refused"),
        (lambda _: groq("", reason="content_filter"), "refused"),
        (lambda _: httpx.Response(200, json={"choices": []}), "bad_reply"),
        (lambda _: httpx.Response(400, json={"error": {"message": "x"}}), "rejected"),
        (fails(httpx.ConnectTimeout("slow")), "timeout"),
    ],
)
async def test_when_both_fail_the_rules_stay_in_charge(
    stub: Stub, reason: str, ask: Ask, providers: Providers
) -> None:
    providers.gemini = lambda _: httpx.Response(500)
    providers.groq = stub
    answer = await ask()
    assert (answer.result, answer.reason) == (None, reason)
    assert outcomes(answer) == [("gemini", "unavailable"), ("groq", reason)]


async def test_a_missing_first_key_leaves_the_second(build: Build, providers: Providers) -> None:
    classifier = build(gemini_api_key=None)
    answer = await classifier.classify(SAFE, 2000)
    assert outcomes(answer) == [("groq", "ok")]
    assert providers.asked == ["groq"]


# --- Off


@pytest.mark.parametrize(
    "values",
    [
        {**KEYS, "ai_enabled": False},
        {},
        {"gemini_api_key": " ", "groq_api_key": ""},
    ],
)
def test_no_classifier_without_permission_or_key(
    values: dict[str, Any], make_settings: Callable[..., Settings], fake_clock: FakeClock
) -> None:
    def never(_: httpx.Request) -> httpx.Response:
        raise AssertionError("no request may be sent")

    transport = httpx.MockTransport(never)
    assert build_classifier(make_settings(**values), fake_clock, transport=transport) is None


@pytest.mark.parametrize(
    "safe",
    [
        SafeInput("ask_when", "COLLECTING", "mera number 98123 45670 hai yaar jhol"),
        SafeInput("ask_when", "COLLECTING", "mera naam Zubin hai, jhol hai"),
        SafeInput("ask_when", "COLLECTING", "a" * 401),
        SafeInput("Please call 98123", "COLLECTING", SAFE.customer_message),
        SafeInput("ask_when", "flat 12", SAFE.customer_message),
    ],
)
async def test_text_that_was_never_masked_is_not_sent(
    safe: SafeInput, ask: Ask, providers: Providers
) -> None:
    answer = await ask(safe)
    assert answer == Answer(None, "not_masked")
    assert providers.requests == []


# --- Limits


async def test_groq_default_minute_budget(
    build: Build, providers: Providers, fake_clock: FakeClock
) -> None:
    classifier = build(gemini_api_key=None)
    for _ in range(4):
        assert (await classifier.classify(SAFE, 2000)).result is not None
    assert (await classifier.classify(SAFE, 2000)).reason == "own_cap"
    assert providers.asked == ["groq"] * 4
    fake_clock.advance(61)
    assert (await classifier.classify(SAFE, 2000)).result is not None


async def test_own_caps_move_on_and_then_stop(build: Build, providers: Providers) -> None:
    classifier = build(gemini_max_per_minute=1, groq_max_per_day=1)
    first = await classifier.classify(SAFE, 2000)
    second = await classifier.classify(SAFE, 2000)
    third = await classifier.classify(SAFE, 2000)
    assert [outcomes(each) for each in (first, second, third)] == [
        [("gemini", "ok")],
        [("groq", "ok")],
        [],
    ]
    assert (third.result, third.reason) == (None, "own_cap")
    assert providers.asked == ["gemini", "groq"]


async def test_the_daily_count_survives_a_restart(build: Build, providers: Providers) -> None:
    classifier = build(gemini_max_per_day=5, groq_api_key=None)
    classifier.seed("gemini", 5)
    classifier.seed("groq", 5)  # has no key, so there is nothing to restore
    assert (await classifier.classify(SAFE, 2000)).reason == "own_cap"
    assert providers.requests == []


@pytest.mark.parametrize(("header", "seconds"), [("7", 7), (None, 60), ("soon", 60)])
async def test_a_quota_reply_starts_a_cooldown(
    header: str | None, seconds: int, ask: Ask, providers: Providers, fake_clock: FakeClock
) -> None:
    headers = {"Retry-After": header} if header else {}
    providers.gemini = lambda _: httpx.Response(429, headers=headers, json={"error": {}})
    await ask()
    providers.gemini = lambda _: gemini()
    fake_clock.advance(seconds - 0.5)
    assert outcomes(await ask()) == [("groq", "ok")]
    fake_clock.advance(1)
    assert outcomes(await ask()) == [("gemini", "ok")]


async def test_the_circuit_opens_and_recovers(
    build: Build, providers: Providers, fake_clock: FakeClock
) -> None:
    classifier = build(groq_max_per_minute=100)  # its own cap is not the subject here

    async def ask() -> Answer:
        return await classifier.classify(SAFE, fake_clock.monotonic() + 20)

    providers.gemini = lambda _: httpx.Response(503)
    for _ in range(FAILURES_TO_OPEN):
        await ask()
        fake_clock.advance(1)
    providers.gemini = lambda _: gemini()
    assert outcomes(await ask()) == [("groq", "ok")]  # not even tried
    fake_clock.advance(OPEN_SECONDS)
    assert outcomes(await ask()) == [("gemini", "ok")]
    assert outcomes(await ask()) == [("gemini", "ok")]


# --- Time


def seconds_allowed(request: httpx.Request) -> float:
    timeouts = request.extensions["timeout"]
    assert isinstance(timeouts, dict)
    return float(timeouts["read"])


async def test_both_share_one_time_limit(
    ask: Ask, providers: Providers, fake_clock: FakeClock
) -> None:
    def slow(_: httpx.Request) -> httpx.Response:
        fake_clock.advance(3)
        return httpx.Response(500)

    providers.gemini = slow
    await ask(seconds=60)
    first, second = map(seconds_allowed, providers.requests)
    assert first == pytest.approx(6 * FIRST_SHARE)
    assert second == pytest.approx(6 - 3)


async def test_the_turn_deadline_is_shorter(ask: Ask, providers: Providers) -> None:
    providers.gemini = lambda _: httpx.Response(500)
    await ask(seconds=2)
    first, second = map(seconds_allowed, providers.requests)
    assert first == pytest.approx(2 * FIRST_SHARE)
    assert second == pytest.approx(2)


async def test_a_lone_provider_gets_all_the_time(build: Build, providers: Providers) -> None:
    await build(groq_api_key=None).classify(SAFE, 2000)
    assert seconds_allowed(providers.requests[0]) == pytest.approx(6)


async def test_no_time_left_means_no_request(
    ask: Ask, providers: Providers, fake_clock: FakeClock
) -> None:
    assert (await ask(seconds=0)).result is None
    assert providers.requests == []

    def very_slow(_: httpx.Request) -> httpx.Response:
        fake_clock.advance(7)
        return httpx.Response(500)

    providers.gemini = very_slow
    answer = await ask()
    assert (answer.reason, providers.asked) == ("timeout", ["gemini"])


async def test_a_trickle_is_cut_off(build: Build, providers: Providers) -> None:
    async def trickle() -> Any:
        while True:
            yield b" "
            await asyncio.sleep(0.01)

    providers.gemini = lambda _: httpx.Response(200, content=trickle())
    classifier = build(ai_timeout_seconds=0.3)
    async with asyncio.timeout(5):
        answer = await classifier.classify(SAFE, 2000)
    assert outcomes(answer) == [("gemini", "timeout"), ("groq", "ok")]


async def test_only_a_few_at_a_time(build: Build, providers: Providers) -> None:
    release, running, most = asyncio.Event(), 0, 0

    async def held(_: httpx.Request) -> httpx.Response:
        nonlocal running, most
        running += 1
        most = max(most, running)
        await release.wait()
        running -= 1
        return gemini()

    providers.gemini = held
    classifier = build(ai_max_concurrent=2, ai_timeout_seconds=0.5)
    calls = [asyncio.create_task(classifier.classify(SAFE, 2000)) for _ in range(5)]
    await asyncio.sleep(0.05)
    assert (running, most) == (2, 2)
    release.set()
    answers = await asyncio.gather(*calls)
    assert most == 2
    assert all(answer.result for answer in answers)


async def test_waiting_for_a_slot_ends_with_the_deadline(
    build: Build, providers: Providers
) -> None:
    async def for_ever(_: httpx.Request) -> httpx.Response:
        await asyncio.Event().wait()
        raise AssertionError

    providers.gemini = for_ever
    classifier = build(ai_max_concurrent=1, ai_timeout_seconds=0.2, groq_api_key=None)
    first = asyncio.create_task(classifier.classify(SAFE, 2000))
    await asyncio.sleep(0)
    second = await classifier.classify(SAFE, 1000.05)
    assert second == Answer(None, "busy")
    assert (await first).reason == "timeout"


async def test_a_cancelled_probe_does_not_block_the_provider(
    build: Build, providers: Providers, fake_clock: FakeClock
) -> None:
    classifier = build(groq_api_key=None, gemini_max_per_minute=50)
    providers.gemini = lambda _: httpx.Response(503)
    for _ in range(FAILURES_TO_OPEN):
        await classifier.classify(SAFE, 2000)
    fake_clock.advance(OPEN_SECONDS)
    reached = asyncio.Event()

    async def hang(_: httpx.Request) -> httpx.Response:
        reached.set()
        await asyncio.Event().wait()
        raise AssertionError

    providers.gemini = hang
    probe = asyncio.create_task(classifier.classify(SAFE, 2000))
    await reached.wait()
    probe.cancel()
    with pytest.raises(asyncio.CancelledError):
        await probe
    providers.gemini = lambda _: gemini()
    assert outcomes(await classifier.classify(SAFE, 2000)) == [("gemini", "ok")]


# --- Nothing leaks, nothing escapes


async def test_a_bug_of_ours_is_only_a_missing_answer(ask: Ask, providers: Providers) -> None:
    providers.gemini = fails(RuntimeError("secret detail"))
    assert (await ask()).reason == "internal_error"


@pytest.fixture
def records() -> Iterator[list[logging.LogRecord]]:
    """Everything that any library logs, at every level."""
    kept: list[logging.LogRecord] = []

    class Keep(logging.Handler):
        def emit(self, record: logging.LogRecord) -> None:
            kept.append(record)

    handler, root = Keep(), logging.getLogger()
    before = root.level
    root.addHandler(handler)
    root.setLevel(logging.DEBUG)
    yield kept
    root.setLevel(before)
    root.removeHandler(handler)


async def test_logs_hold_a_route_a_code_and_a_time(
    ask: Ask, providers: Providers, records: list[logging.LogRecord]
) -> None:
    canary = "PROVIDER-CANARY-77"
    providers.gemini = lambda _: httpx.Response(
        500, json={"error": {"message": canary, "echo": SAFE.customer_message}}
    )
    providers.groq = fails(httpx.ReadError(f"{canary} {GROQ_KEY}"))
    answer = await ask()
    ours = [record for record in records if record.name == "app.ai.classifier"]
    assert [record.getMessage() for record in ours] == ["ai_call", "ai_call"]
    fields = [vars(record)["safe_fields"] for record in ours]
    assert [set(each) for each in fields] == [{"route", "status", "duration_ms"}] * 2
    assert [(each["route"], each["status"]) for each in fields] == [
        ("gemini", "unavailable"),
        ("groq", "unavailable"),
    ]
    everything = repr(answer) + "".join(
        record.getMessage() + repr(vars(record)) for record in records
    )
    for secret in (canary, GEMINI_KEY, GROQ_KEY, SAFE.customer_message):
        assert secret not in everything


async def test_a_masked_message_with_slang_reaches_the_model(
    ask: Ask, providers: Providers
) -> None:
    known = Known(name="Zubin Contractor")
    for raw, rest in (
        (
            "mera naam Zubin hai, zubin@example.com, 98123 45670, yaar scene jhol hai nipta do",
            "yaar scene jhol hai nipta do",
        ),
        (
            "என் பெயர் ஜூபின், zubin@example.com, 98123 45670, ரொம்ப கடுப்பா இருக்கு சட்டுனு முடிங்க",
            "ரொம்ப கடுப்பா இருக்கு சட்டுனு முடிங்க",
        ),
    ):
        masked = project(raw, known).text
        assert masked is not None
        assert (await ask(SafeInput("ask_when", "COLLECTING", masked))).result is not None
        sent = json.loads(providers.requests[-1].content)["contents"][0]["parts"][0]["text"]
        assert rest in sent
        assert "[NAME]" in sent
        for secret in ("ubin", "ஜூபின்", "98123", "45670", "example"):
            assert secret not in sent


async def test_it_is_a_classifier_and_closes(build: Build) -> None:
    classifier: Classifier = build()
    assert isinstance(classifier, FreeClassifier)
    await classifier.aclose()
    assert (await classifier.classify(SAFE, 2000)).result is None
