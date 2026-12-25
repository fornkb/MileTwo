"""HTTP behaviour that needs no database."""

import io
import json
import logging
from collections.abc import AsyncIterator, Callable, Iterator
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
import pytest
from fastapi import FastAPI
from fastapi.routing import APIRoute

from app.api.eval_hooks import AgentReplies, ConversationStarted
from app.config import Settings
from app.logs import SafeJsonFormatter
from app.main import create_app
from tests.test_config import production

MakeSettings = Callable[..., Settings]
START = {"awb": "TEST-1", "tms_api_key": "SENTINEL_KEY"}


@pytest.fixture
def web_dist(tmp_path: Path) -> Path:
    (tmp_path / "assets").mkdir()
    (tmp_path / "index.html").write_text("<!doctype html><title>page</title>", encoding="utf-8")
    (tmp_path / "assets" / "app.js").write_text("export {}", encoding="utf-8")
    return tmp_path


@asynccontextmanager
async def client_for(app: FastAPI) -> AsyncIterator[httpx.AsyncClient]:
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://test") as client,
    ):
        yield client


@pytest.fixture
async def client(make_settings: MakeSettings, web_dist: Path) -> AsyncIterator[httpx.AsyncClient]:
    async with client_for(create_app(make_settings(), web_dist=web_dist)) as running:
        yield running


@pytest.fixture
async def hooks(make_settings: MakeSettings, web_dist: Path) -> AsyncIterator[httpx.AsyncClient]:
    settings = make_settings(eval_hooks_enabled=True)
    async with client_for(create_app(settings, web_dist=web_dist)) as running:
        yield running


@pytest.fixture
def log_lines() -> Iterator[io.StringIO]:
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    handler.setFormatter(SafeJsonFormatter())
    root, ours = logging.getLogger(), logging.getLogger("app")
    previous = ours.level
    root.addHandler(handler)
    ours.setLevel(logging.INFO)
    yield stream
    root.removeHandler(handler)
    ours.setLevel(previous)


async def test_health_does_not_need_a_database(client: httpx.AsyncClient) -> None:
    assert (await client.get("/healthz")).json() == {"status": "ok"}
    assert (await client.head("/healthz")).status_code == 200, "uptime monitors often use HEAD"
    ready = await client.get("/readyz")
    assert ready.status_code == 503
    assert ready.json()["checks"]["database"] == "not_configured"


@pytest.mark.parametrize("content", [json.dumps(START), "{broken", "", "[]"])
@pytest.mark.parametrize(
    "path", ["/api/eval/conversations", "/api/eval/conversations/any-id/messages"]
)
async def test_eval_hooks_do_not_exist_when_disabled(
    client: httpx.AsyncClient, path: str, content: str
) -> None:
    reply = await client.post(path, content=content)
    unknown = await client.post("/api/nothing-here", content=content)
    assert reply.status_code == 404
    assert reply.json() == unknown.json()


async def test_a_huge_body_is_refused_before_it_is_parsed(hooks: httpx.AsyncClient) -> None:
    async def chunks() -> AsyncIterator[bytes]:
        for _ in range(100):  # without a Content-Length that would give it away
            yield b"x" * 10_000

    for path in ("/api/eval/conversations", "/api/eval/conversations/abc/messages"):
        reply = await hooks.post(path, content=chunks())
        assert (reply.status_code, reply.json()["error"]["code"]) == (413, "too_large")


async def test_hooks_without_storage_say_unavailable_and_never_fake_success(
    hooks: httpx.AsyncClient,
) -> None:
    replies = [
        await hooks.post("/api/eval/conversations", json=START),
        await hooks.post("/api/eval/conversations/abc/messages", json={"text": "hello"}),
    ]
    for reply in replies:
        assert reply.status_code == 503
        assert int(reply.headers["retry-after"]) >= 1
        assert reply.json()["error"]["code"] == "try_again"
        assert "messages" not in reply.json()


def test_eval_response_contract_is_exact() -> None:
    message = {"text": "hi"}
    started = {"conversation_id": "c1", "messages": [message]}
    assert ConversationStarted.model_validate(started).model_dump() == started
    replies = {"messages": [message]}
    assert AgentReplies.model_validate(replies).model_dump() == replies


@pytest.mark.parametrize(
    "body",
    [
        {"awb": "", "tms_api_key": "SENTINEL_KEY"},
        {"awb": {"SENTINEL_NAME": 1}, "tms_api_key": "SENTINEL_KEY"},
        {"awb": "SENTINEL" * 20, "tms_api_key": ["SENTINEL_KEY"]},
        {"tms_api_key": "SENTINEL_KEY", "SENTINEL_FIELD": 1},
    ],
)
async def test_validation_errors_never_echo_input(
    hooks: httpx.AsyncClient, body: dict[str, object], log_lines: io.StringIO
) -> None:
    reply = await hooks.post("/api/eval/conversations", json=body)
    assert reply.status_code == 422
    assert reply.json()["error"]["fields"][0]["field"].startswith("body.")
    assert "SENTINEL" not in reply.text + log_lines.getvalue()


@pytest.mark.parametrize(
    "path",
    [
        "/api",
        "/api/",
        "/api/x",
        "/API/x",
        "/%2Fapi/x",
        "/%61pi/x",
        "/healthz/",
        "/readyz/x",
        "/hooks/tms/secret",
        "/webhooks/x",
        "/assets/missing.js",
        "/assets/..%2f..%2f.env",
        "/..%2f.env",
        "/.env",
        "/favicon.ico",
    ],
)
async def test_machine_paths_never_return_the_page(client: httpx.AsyncClient, path: str) -> None:
    reply = await client.get(path)
    assert reply.status_code == 404
    assert reply.json()["error"]["code"] == "not_found"


async def test_page_and_assets_are_served(client: httpx.AsyncClient) -> None:
    for path in ("/", "/some/page"):
        page = await client.get(path)
        assert page.status_code == 200
        assert page.headers["content-type"].startswith("text/html")
        assert page.headers["cache-control"] == "no-cache"
        rules = page.headers["content-security-policy"].split("; ")
        assert {"default-src 'self'", "frame-ancestors 'none'"} <= set(rules)
        assert not any("http" in rule or "*" in rule for rule in rules), "no other server"
    assert "javascript" in (await client.get("/assets/app.js")).headers["content-type"]
    assert (await client.post("/")).status_code == 405


async def test_missing_build_is_reported(make_settings: MakeSettings, tmp_path: Path) -> None:
    async with client_for(create_app(make_settings(), web_dist=tmp_path / "none")) as client:
        reply = await client.get("/")
    assert (reply.status_code, reply.json()["error"]["code"]) == (503, "web_not_built")


async def test_display_name_has_one_source(make_settings: MakeSettings, web_dist: Path) -> None:
    settings = make_settings(display_name="Example", app_revision="abc123")
    async with client_for(create_app(settings, web_dist=web_dist)) as client:
        assert (await client.get("/api/meta")).json() == {
            "display_name": "Example",
            "revision": "abc123",
        }


async def test_unexpected_errors_are_generic_outside_and_masked_in_logs(
    make_settings: MakeSettings, web_dist: Path, log_lines: io.StringIO
) -> None:
    async def explode(token: str) -> None:
        raise RuntimeError(f"SENTINEL_ERROR {token}")

    app = create_app(make_settings(), web_dist=web_dist)
    app.router.routes.insert(0, APIRoute("/api/explode/{token}", explode))
    async with client_for(app) as client:
        reply = await client.get(
            "/api/explode/SENTINEL_PATH?phone=SENTINEL_QUERY",
            headers={"Authorization": "Bearer SENTINEL_AUTH"},
        )
    assert reply.status_code == 500
    assert reply.json()["error"]["code"] == "internal_error"
    logs = log_lines.getvalue()
    assert "SENTINEL" not in reply.text + logs
    entries = [json.loads(line) for line in logs.splitlines()]
    failure = next(entry for entry in entries if entry["event"] == "request_failed")
    assert failure["exception"]["type"] == "RuntimeError"
    assert failure["route"] == "/api/explode/{token}"
    assert failure["request_id"] == reply.headers["x-request-id"]


async def test_api_schema_is_published_only_outside_production(
    client: httpx.AsyncClient, make_settings: MakeSettings, web_dist: Path
) -> None:
    settings = make_settings(**production(database_url=None))
    async with client_for(create_app(settings, web_dist=web_dist)) as live:
        for path in ("/api/openapi.json", "/api/docs"):
            assert (await client.get(path)).status_code == 200
            assert (await live.get(path)).status_code == 404
