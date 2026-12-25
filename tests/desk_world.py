"""The desk over HTTP: visitors and staff with their own browsers, and a customer's phone.

Everything goes through the real app with its background worker, real Postgres, the fake TMS
and a clock that only moves when a test says so.
"""

import contextlib
from collections.abc import AsyncIterator
from typing import Any, Self

import httpx
from pydantic import SecretStr
from sqlalchemy.engine import URL

from app.core.tenants import Source, TenantContext
from app.services import Services
from tests.eval_world import JudgeWorld, Reply

PILOT_KEY = "PILOT_SENTINEL_KEY"
DEMO_KEY = "DEMO_SENTINEL_KEY"
STAFF = {
    "agent-one": "code-of-agent-one-abcdefghijkl",
    "agent-two": "code-of-agent-two-abcdefghijkl",
}


class Browser:
    """One person's browser: own cookies, and the CSRF token of the last session reply."""

    def __init__(self, http: httpx.AsyncClient) -> None:
        self.http = http
        self.csrf = ""

    async def get(self, path: str, **params: Any) -> Reply:
        return _reply(await self.http.get(path, params=params))

    async def post(self, path: str, body: Any = None, **headers: str) -> Reply:
        return _reply(await self.http.post(path, json=body, headers=self._headers(headers)))

    async def patch(self, path: str, body: Any, **headers: str) -> Reply:
        return _reply(await self.http.patch(path, json=body, headers=self._headers(headers)))

    async def enter(self, path: str, body: Any = None) -> Reply:
        reply = await self.post(path, body)
        self.csrf = reply.body.get("csrf_token", "")
        return reply

    def _headers(self, more: dict[str, str]) -> dict[bytes, bytes]:
        given = {name.replace("_", "-"): value for name, value in more.items()}
        headers = {"Origin": "http://test", "X-CSRF-Token": self.csrf, **given}
        return {name.encode(): value.encode() for name, value in headers.items()}


def _reply(response: httpx.Response) -> Reply:
    body = response.json() if response.content else {}
    wait = response.headers.get("Retry-After")
    return Reply(response.status_code, body, int(wait) if wait else None, 0.0)


class DeskWorld(JudgeWorld):
    @classmethod
    @contextlib.asynccontextmanager
    async def running(cls, database: URL, **settings: Any) -> AsyncIterator[Self]:
        values = {
            "tms_api_key": PILOT_KEY,
            "demo_tms_api_key": DEMO_KEY,
            "staff_access": ",".join(f"{name}:{code}" for name, code in STAFF.items()),
            **settings,
        }
        async with super().running(database, **values) as world:
            yield world

    async def _boot(self) -> None:
        for key in (PILOT_KEY, DEMO_KEY):
            if key not in self.tms.tenants:
                self.tms.create_tenant(key)
        await super()._boot()

    @property
    def services(self) -> Services:
        services = self.app.state.services
        assert isinstance(services, Services)
        return services

    async def browser(self) -> Browser:
        """Nobody yet. Every browser has its own cookies."""
        http = httpx.AsyncClient(transport=httpx.ASGITransport(self.app), base_url="http://test")
        return Browser(await self._stack.enter_async_context(http))

    async def visitor(self) -> Browser:
        browser = await self.browser()
        assert (await browser.enter("/api/demo/session")).status == 201
        return browser

    async def staff(self, name: str = "agent-one") -> Browser:
        browser = await self.browser()
        reply = await browser.enter("/api/staff/session", {"name": name, "code": STAFF[name]})
        assert reply.status == 201, reply.body
        return browser

    async def pilot(self) -> TenantContext:
        return await self.services.tenants.register(SecretStr(PILOT_KEY), Source.PILOT)
