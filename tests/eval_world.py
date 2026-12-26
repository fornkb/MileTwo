"""The judge's side of the world: two HTTP routes, a fake TMS and a clock.

Tests talk to the app only through HTTP. They look at the TMS and at our rows afterwards.
`JudgeClient` checks the envelope and leaks on every reply, so no test can forget to.
"""

import asyncio
import contextlib
import io
import json
import logging
import os
import re
import socket
import subprocess
import sys
import time
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any, Self
from uuid import UUID

import httpx
from fastapi import FastAPI, Request, Response
from sqlalchemy import func, select
from sqlalchemy.engine import URL
from sqlalchemy.ext.asyncio import AsyncEngine
from starlette.middleware.base import RequestResponseEndpoint
from starlette.responses import JSONResponse

from app.ai.classifier import build_classifier
from app.ai.types import Classifier
from app.clock import IST, to_ist
from app.config import Settings
from app.core.rules import SLOT_ENDS, Slot
from app.db.engine import create_engine
from app.db.models import Conversation, Event, Message
from app.logs import SafeJsonFormatter
from app.main import create_app
from fake_tms.app import FakeTms, Shipment, create_fake_tms
from fake_tms.transport import FakeTransport
from tests.conftest import FakeClock
from tests.world import secret_settings

ROOT = Path(__file__).resolve().parents[1]
KEY = "SENTINEL_KEY"
BUDGET = 15.0
_MONTH = re.compile(r"dec|दिस|டிச", re.IGNORECASE)
_SLOTS = {
    "morning": r"\bmorning\b|\bsubah\b|सुबह|காலை",
    "afternoon": r"\bafternoon\b|\bdopahar\b|दोपहर|மதிய|பிற்பகல்",
    "evening": r"\bevening\b|\bshaa?m\b|शाम|மாலை",
}


def december(day: int, hour: int = 10, minute: int = 0) -> datetime:
    """IST wall time in December 2026. The 21st is a Monday."""
    return datetime(2026, 12, day, hour, minute, tzinfo=IST).astimezone(UTC)


def names(text: str, day: int, slot: str) -> bool:
    """The text shows this absolute December date and this slot, and no other slot."""
    shown = {name for name, words in _SLOTS.items() if re.search(words, text, re.IGNORECASE)}
    return bool(re.search(rf"(?<!\d){day}(?!\d)", text) and _MONTH.search(text) and shown == {slot})


def script(text: str) -> str:
    if re.search(r"[\u0900-\u097f]", text):
        return "devanagari"
    return "tamil" if re.search(r"[\u0b80-\u0bff]", text) else "latin"


class RunningClock:
    """Real speed, chosen date. For tests where several requests run at the same time.

    With FakeClock one waiting task would use up the simulated time of all the others.
    """

    def __init__(self, start: datetime) -> None:
        self._shift = start - datetime.now(UTC)
        self._skipped = 0.0

    def now(self) -> datetime:
        return datetime.now(UTC) + self._shift

    def monotonic(self) -> float:
        return time.monotonic() + self._skipped

    def advance(self, seconds: float) -> None:
        self._shift += timedelta(seconds=seconds)
        self._skipped += seconds

    def jump_to(self, moment: datetime) -> None:
        """Another date and hour. Waiting times and deadlines do not notice it."""
        self._shift = moment - datetime.now(UTC)

    async def sleep(self, seconds: float) -> None:
        await asyncio.sleep(seconds)


@dataclass(frozen=True, slots=True)
class Reply:
    status: int
    body: dict[str, Any]
    retry_after: int | None
    seconds: float

    @property
    def texts(self) -> list[str]:
        assert self.status == 200, (self.status, self.body)
        return [message["text"] for message in self.body["messages"]]

    @property
    def text(self) -> str:
        """The one text of this reply."""
        assert len(self.texts) == 1, self.body
        return self.texts[0]

    @property
    def conversation_id(self) -> str:
        assert self.status == 200, (self.status, self.body)
        return str(self.body["conversation_id"])


class JudgeClient:
    def __init__(
        self, http: httpx.AsyncClient, monotonic: Callable[[], float], secrets: set[str]
    ) -> None:
        self.http, self._monotonic, self._secrets = http, monotonic, secrets

    async def start(self, awb: str, key: str = KEY) -> Reply:
        body = {"awb": awb, "tms_api_key": key}
        reply, raw = await self._post("/api/eval/conversations", body)
        if reply.status == 200:
            assert set(reply.body) == {"conversation_id", "messages"}
            assert isinstance(reply.body["conversation_id"], str)
            assert reply.body["conversation_id"]
        else:
            assert awb not in raw
        assert len(key.strip()) < 4 or key not in raw
        return reply

    async def say(self, conversation_id: str, text: str) -> Reply:
        path = f"/api/eval/conversations/{conversation_id}/messages"
        reply, raw = await self._post(path, {"text": text})
        if reply.status == 200:
            assert set(reply.body) == {"messages"}
        else:
            assert len(text) < 4 or text not in raw, "an error must not repeat the input"
        if reply.status == 503:
            assert reply.retry_after is not None, "an open write must say when to come back"
            assert "pending" not in raw.lower()
        return reply

    async def _post(self, path: str, body: dict[str, str]) -> tuple[Reply, str]:
        started = self._monotonic()
        response = await self.http.post(path, json=body)
        seconds = self._monotonic() - started
        parsed, header = response.json(), response.headers.get("retry-after")
        if response.status_code == 200:
            for message in parsed["messages"]:
                assert set(message) == {"text"}
                assert message["text"].strip()
        else:
            assert set(parsed) == {"error"}
            assert set(parsed["error"]) - {"fields"} == {"code", "message"}
        for secret in self._secrets:
            assert secret not in response.text
        assert "set-cookie" not in response.headers
        retry_after = None
        if header is not None:
            assert re.fullmatch(r"[1-9][0-9]*", header), header
            retry_after = int(header)
        return Reply(response.status_code, parsed, retry_after, seconds), response.text


@dataclass(slots=True)
class Hold:
    """A call that waits at the TMS until the test releases it.

    Release it within 3 real seconds, or our client gives up on the request.
    """

    arrived: asyncio.Event = field(default_factory=asyncio.Event)
    release: asyncio.Event = field(default_factory=asyncio.Event)


@dataclass(slots=True)
class _Rule:
    call: str  # read, pincode, or the last part of a write's path
    skip: int
    saves: bool
    answer: tuple[int, dict[str, Any]] | None
    hold: Hold | None


@dataclass(frozen=True, slots=True)
class Sent:
    """A write that reached the TMS itself, with its body."""

    awb: str
    action: str
    body: dict[str, Any]
    at: datetime


class JudgeWorld:
    def __init__(
        self,
        database: URL,
        app_database: URL,
        clock: FakeClock | RunningClock,
        classifier: Classifier | None = None,
        ai_transport: httpx.AsyncBaseTransport | None = None,
        **settings: Any,
    ) -> None:
        """`ai_transport` stands in for the internet below the real provider code."""
        self.clock = clock
        self.fake = create_fake_tms(clock, seeded=0)
        self.tms: FakeTms = self.fake.state.tms
        self.engine: AsyncEngine = create_engine(database)
        self.secrets: set[str] = set()
        self.sent: list[Sent] = []
        self.app: FastAPI
        self.judge: JudgeClient
        self._rules: list[_Rule] = []
        self._stack = contextlib.AsyncExitStack()
        values = {
            "eval_hooks_enabled": True,
            "database_url": app_database.render_as_string(hide_password=False),
            "tms_base_url": "http://127.0.0.1:9",  # nothing listens there, whatever goes wrong
            **settings,
        }
        self.settings = Settings(_env_file=None, app_env="test", **secret_settings(**values))
        self.classifier = classifier
        self.ai_transport = ai_transport
        self.fake.middleware("http")(self._meddle)

    @classmethod
    @contextlib.asynccontextmanager
    async def running(
        cls,
        database: URL,
        *,
        at: datetime | None = None,
        live: bool = False,
        app_database: URL | None = None,
        **settings: Any,
    ) -> AsyncIterator[Self]:
        """Simulated time, or real speed from the same date when `live`."""
        start = at or december(21)
        clock: FakeClock | RunningClock = RunningClock(start) if live else FakeClock()
        if isinstance(clock, FakeClock):
            clock.start = start
        world = cls(database, app_database or database, clock, **settings)
        await world._boot()
        try:
            yield world
            world.check_invariants()
        finally:
            await world._stack.aclose()
            await world.engine.dispose()

    async def _boot(self) -> None:
        if self.ai_transport is not None:  # a new process remembers no earlier call
            self.classifier = build_classifier(
                self.settings, self.clock, transport=self.ai_transport
            )
        self.app = create_app(
            self.settings,
            clock=self.clock,
            web_dist=ROOT / "no-web-build",
            tms_transport=FakeTransport(self.fake),
            classifier=self.classifier,
        )
        await self._stack.enter_async_context(self.app.router.lifespan_context(self.app))
        http = httpx.AsyncClient(transport=httpx.ASGITransport(self.app), base_url="http://test")
        await self._stack.enter_async_context(http)
        self.judge = JudgeClient(http, self.clock.monotonic, self.secrets)

    async def restart(self) -> None:
        """A new process on the same database and the same TMS."""
        await self._stack.aclose()
        self._stack = contextlib.AsyncExitStack()
        await self._boot()

    def check_invariants(self) -> None:
        """True after every test, whatever it was about."""
        for tenant in self.tms.tenants.values():
            for awb, parcel in tenant.shipments.items():
                assert _bookings(parcel) <= 1, f"{awb} was booked twice"
        for write in self.sent:
            if write.action == "reattempt":
                day = date.fromisoformat(write.body["date"])
                assert day.weekday() != 6, "a Sunday was requested"
                assert timedelta(0) <= day - write.at.date() <= timedelta(days=3)
                over = SLOT_ENDS[Slot(write.body["slot"])] <= write.at.time()
                assert day > write.at.date() or not over, "today's slot has passed"

    # --- The TMS

    def new_parcel(
        self,
        key: str = KEY,
        *,
        awb: str | None = None,
        language: str | None = "hi",
        reason: str = "CUSTOMER_NOT_REACHABLE",
        city: str = "Testville",
        phone: str = "9000000001",
        name: str = "Sentinel Naam",
        brand: str = "Example Brand",
        payment_mode: str = "COD",
    ) -> str:
        """A failed delivery. `awb` gives it the number of a parcel under another key."""
        if key not in self.tms.tenants:
            self.tms.create_tenant(key)
        self.secrets |= {key, phone}
        owner = self.tms.tenants[key]
        ndr = self.tms.add_ndr(owner, reason, language, name, phone, city=city, brand=brand)
        own: str = ndr["awb"]
        ndr["payment_mode"] = owner.shipments[own].payment_mode = payment_mode
        if awb is not None:
            parcel = owner.shipments.pop(own)
            parcel.ndr["awb"] = awb
            owner.shipments[awb] = parcel
        return awb or own

    def parcel(self, awb: str, key: str = KEY) -> Shipment:
        return self.tms.tenants[key].shipments[awb]

    def bookings(self, awb: str, key: str = KEY) -> int:
        return _bookings(self.parcel(awb, key))

    def booked(self, awb: str, key: str = KEY) -> tuple[str, str] | None:
        attempt = self.parcel(awb, key).next_attempt
        return None if attempt is None else (attempt["date"], attempt["slot"])

    def traffic(self, awb: str) -> list[str]:
        """Calls about one parcel in order of arrival, also those that failed."""
        return [
            "read" if call.method == "GET" else call.path.rsplit("/", 1)[1]
            for call in self.tms.calls_log
            if call.awb == awb and "/shipments/" in call.path
        ]

    def events(self, awb: str, key: str = KEY) -> list[str]:
        """What the TMS did with this parcel after the failed delivery."""
        return [entry["event"] for entry in self.parcel(awb, key).timeline[1:]]

    def keys(self, awb: str) -> list[str | None]:
        """The idempotency key of every booking request, in order."""
        return [
            call.key
            for call in self.tms.calls_log
            if call.awb == awb and call.path.endswith("/reattempt")
        ]

    def meddle(
        self,
        call: str,
        *,
        skip: int = 0,
        saves: bool = True,
        answer: tuple[int, dict[str, Any]] | None = None,
        hold: bool = False,
    ) -> Hold:
        """Change what the TMS does with one coming call: save it or not, wait, answer."""
        holding = Hold()
        self._rules.append(_Rule(call, skip, saves, answer, holding if hold else None))
        return holding

    async def _meddle(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        parts = request.url.path.strip("/").split("/")
        if parts[:2] not in (["v1", "shipments"], ["v1", "pincodes"]):
            return await call_next(request)
        action = parts[3] if request.method == "POST" else "read"
        if parts[1] == "pincodes":
            action = "pincode"
        if request.method == "POST":
            body = json.loads(await request.body())
            self.sent.append(Sent(parts[2], action, body, to_ist(self.clock.now())))
        rule = self._rule_for(action)
        if rule is None:
            return await call_next(request)
        response: Response = JSONResponse({"error": {"code": "INTERNAL", "message": "x"}}, 500)
        if rule.saves:
            response = await call_next(request)
        if rule.hold is not None:
            rule.hold.arrived.set()
            await rule.hold.release.wait()
        return response if rule.answer is None else JSONResponse(rule.answer[1], rule.answer[0])

    def _rule_for(self, action: str) -> _Rule | None:
        for rule in self._rules:
            if rule.call == action:
                if rule.skip:
                    rule.skip -= 1
                    return None
                self._rules.remove(rule)
                return rule
        return None

    # --- Steps

    async def offered(self, awb: str, text: str = "kal shaam", key: str = KEY) -> str:
        """Start and ask for a time. The next plain yes books. Returns the conversation id."""
        conversation_id = (await self.judge.start(awb, key)).conversation_id
        assert (await self.judge.say(conversation_id, text)).texts
        assert await self.state(conversation_id) == "AWAITING_CONFIRMATION"
        self.tms.calls_log.clear()
        return conversation_id

    async def say_until_known(self, conversation_id: str, text: str) -> Reply:
        """Repeat as a judge would: after a 503, wait as long as it says and send it again."""
        for _ in range(10):
            reply = await self.judge.say(conversation_id, text)
            if reply.status != 503:
                return reply
            assert reply.retry_after is not None
            self.clock.advance(reply.retry_after)
        raise AssertionError("still 503 after ten tries")

    async def waiting(self, conversation_id: str, messages: int) -> None:
        """Until this many messages of the chat are in the queue, however slow the machine is."""
        lines = self.app.state.services.agent._queue._lines
        async with asyncio.timeout(20):
            while len(lines.get(UUID(conversation_id), ())) < messages:
                await asyncio.sleep(0.01)

    async def until(self, condition: Callable[[], Awaitable[bool]], what: str) -> None:
        """Let a minute pass and run the background worker, until the condition holds."""
        for _ in range(8):
            if await condition():
                return
            await self.work()
        assert await condition(), what

    async def work(self) -> None:
        """One minute later the background worker looks for unfinished writes."""
        self.clock.advance(61)
        worker = self.app.state.worker
        await worker.tick()
        if worker.leadership is not None:
            await self.app.state.services.reconciler.run_due(worker.leadership)

    # --- Our rows

    async def state(self, conversation_id: str) -> str:
        async with self.engine.connect() as connection:
            row = await connection.execute(
                select(Conversation.state).where(Conversation.id == UUID(conversation_id))
            )
            return str(row.scalar_one())

    async def kinds(self, conversation_id: str) -> list[str]:
        """The kinds of all stored messages in order: opener, inbound, reply, outcome, ..."""
        async with self.engine.connect() as connection:
            rows = await connection.execute(
                select(Message.kind)
                .where(Message.conversation_id == UUID(conversation_id))
                .order_by(Message.seq)
            )
            return list(rows.scalars())

    async def count(self, table: Any, *where: Any) -> int:
        async with self.engine.connect() as connection:
            query = select(func.count()).select_from(table).where(*where)
            return int(await connection.scalar(query) or 0)

    async def happened(self, event: str) -> bool:
        return await self.count(Event, Event.type == event) > 0


def _bookings(parcel: Shipment) -> int:
    return sum(entry["event"] == "REATTEMPT_SCHEDULED" for entry in parcel.timeline)


@contextlib.contextmanager
def captured_logs() -> Iterator[io.StringIO]:
    """Everything the app logs, in the format a deployment writes."""
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    handler.setFormatter(SafeJsonFormatter())
    root, ours = logging.getLogger(), logging.getLogger("app")
    previous = ours.level
    root.addHandler(handler)
    ours.setLevel(logging.INFO)
    try:
        yield stream
    finally:
        root.removeHandler(handler)
        ours.setLevel(previous)


@contextlib.contextmanager
def judge_process(database: URL, tms: str, log: Path) -> Iterator[str]:
    """`python -m app` with the judge routes. Yields its address, and kills it at the end."""
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = int(probe.getsockname()[1])
    needed = ("PATH", "SYSTEMROOT", "TEMP", "TMP")
    env = {name: os.environ[name] for name in needed if name in os.environ}
    settings = secret_settings(
        app_env="test",
        port=str(port),
        database_url=database.render_as_string(hide_password=False),
        tms_base_url=tms,
        eval_hooks_enabled="true",
    )
    env |= {name.upper(): str(value) for name, value in settings.items()}
    with log.open("ab") as output:
        process = subprocess.Popen(
            [sys.executable, "-m", "app"],
            cwd=ROOT,
            env=env,
            stdout=output,
            stderr=subprocess.STDOUT,
        )
        try:
            yield f"http://127.0.0.1:{port}"
        finally:
            process.kill()
            process.wait(10)
