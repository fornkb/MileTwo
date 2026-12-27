"""Play a judge against our two evaluation endpoints, with the real TMS sandbox behind them.

    python -m tools.tasks smoke-eval --allow-sandbox-writes [--url https://deployed-host]

Without --url it starts our app as a real process on a throwaway local database. Every run
creates its own sandbox tenant and parcels. The key stays in memory. Output holds states,
counts and seconds only: no key, parcel number, conversation ID, name or message text.
It never injects a fault.
"""

import argparse
import asyncio
import base64
import json
import os
import re
import secrets
import shutil
import socket
import statistics
import subprocess
import sys
import tempfile
import time
from collections import Counter
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit
from uuid import uuid4

import httpx
from sqlalchemy.engine import URL

from app.clock import Clock, SystemClock, ist_date
from app.tms.budget import RollingBudget
from app.tms.origin import SANDBOX_ORIGIN
from tools.probe import STATE_DIR, Json, ProbeClient, ProbeStopped, State, find
from tools.write_check import throwaway_database

ROOT = Path(__file__).resolve().parent.parent
CUSTOMER = "Synthetic Check"
MAX_RETRIES = 3
LONGEST_RETRY_AFTER = 20.0
# What one judge request can cost the app at the TMS, with a retried read. The app does not
# know about our own calls on the same key, so we reserve these in one shared budget.
APP_CALLS = {"start": 3, "text": 2, "address": 4, "confirm": 6, "stop": 2, "silent": 1}
UNSERVED = "560001"  # a real pincode that the sandbox does not deliver to (E10)
HOUSE, LANDMARK = "House 45, Synthetic Lake Road", "Synthetic City Park"  # an invented address
HINDI_MONTHS = ("जन", "फ", "मार्च", "अप्रै", "मई", "जून", "जुला", "अग", "सित", "अक्", "नव", "दिस")
DEVANAGARI_DIGITS = str.maketrans("०१२३४५६७८९", "0123456789")


class Failed(Exception):
    """A scenario cannot go on. The text is safe to print."""


class MemoryState(State):
    def save(self) -> None:
        """The key of a disposable tenant is worth nothing later, so it is never written."""


@dataclass(frozen=True)
class Day:
    date: date
    hinglish: str
    english: str


def pick_days(today: date) -> list[Day]:
    """The next two bookable days. Three days hold at most one Sunday, so two always exist."""
    later = [today + timedelta(days=offset) for offset in (1, 2, 3)]
    words = [("kal", "tomorrow"), ("parso", "day after tomorrow")]
    words.append((f"{later[2]:%A}".lower(), f"{later[2]:%A}"))
    days = [Day(day, *named) for day, named in zip(later, words, strict=True)]
    return [day for day in days if day.date.weekday() != 6][:2]


def has_date(text: str, day: date) -> bool:
    """The day number next to its month, in English or Hindi. A time such as 9-12 is no date."""
    month = f"(?:{day:%b}|{HINDI_MONTHS[day.month - 1]})"
    number = rf"(?<!\d)0?{day.day}(?!\d)"
    pattern = rf"{number}(?:st|nd|rd|th)?[\s,/-]+{month}|{month}\w*[\s,/-]+{number}"
    return re.search(pattern, text.translate(DEVANAGARI_DIGITS), re.IGNORECASE) is not None


def script(text: str) -> str:
    hindi, latin = re.search("[\u0900-\u097f]", text), re.search("[A-Za-z]", text)
    return "mixed" if hindi and latin else "devanagari" if hindi else "latin" if latin else "none"


@dataclass
class Answer:
    """What one judge request got in the end, after any retries of a 503."""

    status: int
    body: Any
    unavailable: int  # how many 503 answers came first

    @property
    def texts(self) -> list[str]:
        messages = self.body.get("messages") if isinstance(self.body, dict) else None
        if not isinstance(messages, list) or not all(
            isinstance(item, dict) and item.keys() == {"text"} and isinstance(item["text"], str)
            for item in messages
        ):
            raise Failed(f"status {self.status} and no list of message texts")
        return [item["text"] for item in messages]


@dataclass
class Case:
    name: str
    checks: dict[str, bool] = field(default_factory=dict)
    facts: Json = field(default_factory=dict)

    def expect(self, name: str, passed: bool) -> None:
        self.checks[name] = passed and self.checks.get(name, True)

    @property
    def passed(self) -> bool:
        return bool(self.checks) and all(self.checks.values())


class Judge:
    def __init__(
        self,
        app: httpx.AsyncClient,
        tms: httpx.AsyncClient,
        clock: Clock,
        *,
        state: State | None = None,
        restart: Callable[[], Awaitable[float]] | None = None,
        app_log: Callable[[], str] | None = None,
    ) -> None:
        self.app, self.clock, self.restart, self.app_log = app, clock, restart, app_log
        self.state = state or MemoryState(Path())
        self.budget = RollingBudget(now=clock.monotonic, sleep=self._pace)
        self.tms = ProbeClient(tms, self.state, self.budget, allow_writes=True)
        self.waited = 0.0
        self.reserved = 0
        self.private = [
            CUSTOMER,
            HOUSE,
            LANDMARK,
            UNSERVED,
        ]  # never in our output, nor in the app log
        self.conversations: list[str] = []  # never in our output
        self.answered_at = 0.0
        self.latencies: dict[str, list[float]] = {}
        self.cold_start: Json = {}
        self.first: tuple[str, str] | None = None  # parcel and conversation of scenario 1

    async def _pace(self, seconds: float) -> None:
        self.waited += seconds
        await self.clock.sleep(seconds)

    def hide(self, text: str) -> str:
        """Last line of defence: nothing private leaves, whatever an answer contained."""
        for value in self.private + self.conversations:
            text = text.replace(value, "[hidden]")
        return text

    # --- requests

    async def reserve(self, kind: str) -> None:
        for _ in range(APP_CALLS[kind]):
            await self.budget.acquire()
        self.reserved += APP_CALLS[kind]

    async def post(
        self, case: Case, path: str, body: Json, kind: str, *, reserved: bool = False
    ) -> Answer:
        """A judge repeats the same request after a 503, so we do too and report it."""
        for unavailable in range(MAX_RETRIES + 1):
            if unavailable or not reserved:
                await self.reserve(kind)
            started = self.clock.monotonic()
            try:
                reply = await self.app.post(path, json=body)
            except httpx.TransportError as error:
                raise Failed(f"{kind} request got no answer: {type(error).__name__}") from None
            self.answered_at = self.clock.monotonic()
            seconds = round(self.answered_at - started, 2)
            case.facts.setdefault("statuses", []).append(reply.status_code)
            case.facts.setdefault("seconds_each", []).append(seconds)
            if reply.status_code != 503 or unavailable == MAX_RETRIES:
                break
            wait = reply.headers.get("Retry-After", "")
            case.expect("503 has Retry-After", wait.isdigit())
            seconds = float(wait) if wait.isdigit() else 5.0
            await self.clock.sleep(min(seconds, LONGEST_RETRY_AFTER))
        if reply.status_code == 200 and not reserved:  # a cold answer is reported on its own
            self.latencies.setdefault(kind, []).append(seconds)
        try:
            answer = Answer(reply.status_code, reply.json(), unavailable)
        except ValueError:
            raise Failed(f"status {reply.status_code} without JSON") from None
        keys = sorted(answer.body) if isinstance(answer.body, dict) else []
        case.facts.setdefault("envelopes", {})[f"{kind} {answer.status}"] = keys
        return answer

    async def start(self, case: Case, awb: str) -> tuple[str, list[str]]:
        body = {"awb": awb, "tms_api_key": self.state.key}
        answer = await self.post(case, "/api/eval/conversations", body, "start")
        if answer.status != 200:
            raise Failed(f"start answered {answer.status}")
        conversation = answer.body.get("conversation_id")
        if not isinstance(conversation, str) or not conversation:
            raise Failed("start gave no conversation ID")
        self.conversations.append(conversation)
        return conversation, answer.texts

    async def say(
        self,
        case: Case,
        conversation: str,
        text: str,
        kind: str = "text",
        *,
        reserved: bool = False,
    ) -> list[str]:
        path = f"/api/eval/conversations/{conversation}/messages"
        answer = await self.post(case, path, {"text": text}, kind, reserved=reserved)
        if answer.status != 200:
            raise Failed(f"{kind} message answered {answer.status}")
        case.facts.setdefault("replies", []).append(
            {"count": len(answer.texts), "script": script(" ".join(answer.texts))}
        )
        return answer.texts

    async def parcel(self) -> str:
        body = {
            "reason_code": "CUSTOMER_NOT_REACHABLE",
            "language": "hi",
            "customer_name": CUSTOMER,
        }
        reply = await self.tms.post("/v1/sandbox/ndr", body)
        awb = find(reply.body, "awb")
        if reply.status not in (200, 201) or not awb:
            raise ProbeStopped(f"could not create a test NDR, status {reply.status}")
        self.private.append(str(awb))
        return str(awb)

    async def shipment(self, case: Case, awb: str) -> Json:
        """The state at the TMS, read by us and not by the app under test."""
        reply = await self.tms.get(f"/v1/shipments/{awb}")
        if reply.status != 200 or not isinstance(reply.body, dict):
            raise Failed(f"our own TMS read answered {reply.status}")
        events = Counter(str(entry.get("event")) for entry in reply.body.get("timeline", []))
        booked = reply.body.get("next_attempt")
        seen = {
            "status": reply.body.get("status"),
            "opted_out": reply.body.get("opted_out"),
            "next_attempt": booked and {name: booked.get(name) for name in ("date", "slot")},
            "events": dict(events),
        }
        case.facts["tms"] = seen
        more = {name: reply.body.get(name) for name in ("address", "payment_mode")}
        return {**seen, **more, "bookings": events["REATTEMPT_SCHEDULED"]}

    async def opted_out(self, case: Case, awb: str) -> Json:
        """The opt-out is queued, so it may reach the TMS shortly after the reply."""
        for _ in range(10):
            seen = await self.shipment(case, awb)
            if seen["opted_out"] is True:
                break
            await self.clock.sleep(3)
        return seen

    # --- scenarios

    async def offer(self, case: Case, conversation: str, awb: str, text: str, day: Day) -> None:
        texts = await self.say(case, conversation, text)
        case.expect(f"offer for {day.hinglish} names its date", has_date(" ".join(texts), day.date))
        seen = await self.shipment(case, awb)
        unbooked = seen["status"] == "NDR" and not seen["bookings"] and not seen["next_attempt"]
        case.expect(f"offer for {day.hinglish} books nothing", unbooked)

    async def confirm(
        self, case: Case, conversation: str, awb: str, text: str, day: Day, slot: str,
        *, reserved: bool = False,
    ) -> None:  # fmt: skip
        texts = await self.say(case, conversation, text, "confirm", reserved=reserved)
        case.expect("confirmation has a reply", any(texts))
        case.facts["confirmation_names_date"] = has_date(" ".join(texts), day.date)
        seen = await self.shipment(case, awb)
        case.expect("exactly one booking", seen["bookings"] == 1)
        right = seen["next_attempt"] == {"date": day.date.isoformat(), "slot": slot}
        case.expect("booked the confirmed day and slot", right)

    async def silence(self, case: Case, conversation: str, awb: str) -> None:
        for text in ("yes", "kal shaam"):
            case.expect("silent after STOP", not await self.say(case, conversation, text, "silent"))
        _, texts = await self.start(case, awb)
        case.expect("silent when started again", not texts)

    async def booking(self, case: Case) -> None:
        awb = await self.parcel()
        first, second = pick_days(ist_date(self.clock.now()))
        conversation, opener = await self.start(case, awb)
        self.first = awb, conversation
        case.expect("opener is not empty", any(opener))
        await self.offer(case, conversation, awb, f"{first.hinglish} shaam", first)
        await self.offer(case, conversation, awb, f"nahi, {second.hinglish} subah", second)
        await self.confirm(case, conversation, awb, "haan", second, "morning")
        await self.say(case, conversation, "haan", "confirm")
        seen = await self.shipment(case, awb)
        case.expect("a second yes books nothing more", seen["bookings"] == 1)

    async def start_again(self, case: Case) -> None:
        if self.first is None:
            raise Failed("scenario 1 opened no conversation")
        awb, conversation = self.first
        again, texts = await self.start(case, awb)
        case.expect("same conversation", again == conversation)
        case.expect("reply is not empty", any(texts))
        case.expect("still one booking", (await self.shipment(case, awb))["bookings"] == 1)

    async def stop_first(self, case: Case) -> None:
        awb = await self.parcel()
        conversation, _ = await self.start(case, awb)
        texts = await self.say(case, conversation, "STOP", "stop")
        case.expect("exactly one acknowledgement", len(texts) == 1)
        case.expect("opted out at the TMS", (await self.opted_out(case, awb))["opted_out"] is True)
        await self.silence(case, conversation, awb)
        case.expect("no booking", (await self.shipment(case, awb))["bookings"] == 0)

    async def stop_after_booking(self, case: Case) -> None:
        awb = await self.parcel()
        day = pick_days(ist_date(self.clock.now()))[0]
        conversation, _ = await self.start(case, awb)
        await self.offer(case, conversation, awb, f"{day.english} evening", day)
        await self.confirm(case, conversation, awb, "yes", day, "evening")
        texts = await self.say(case, conversation, "stop", "stop")
        case.expect("exactly one acknowledgement", len(texts) == 1)
        case.expect("opted out at the TMS", (await self.opted_out(case, awb))["opted_out"] is True)
        await self.silence(case, conversation, awb)
        case.expect("the booking stays", (await self.shipment(case, awb))["bookings"] == 1)

    async def agree(self, case: Case, conversation: str, awb: str, event: str) -> Json:
        """Nothing is written before the yes, and exactly one thing after it."""
        before = await self.shipment(case, awb)
        case.expect("nothing written before the yes", list(before["events"]) == ["DELIVERY_FAILED"])
        texts = await self.say(case, conversation, "haan", "confirm")
        case.expect("confirmation has a reply", any(texts))
        case.expect("the reply holds no link", not re.search(r"https?:", " ".join(texts)))
        after = await self.shipment(case, awb)
        case.expect(f"exactly one {event}", after["events"].get(event) == 1)
        case.expect("nothing else written", len(after["events"]) == len(before["events"]) + 1)
        await self.say(case, conversation, "haan", "confirm")
        replay = await self.shipment(case, awb)
        case.expect("another yes adds no event", replay["events"] == after["events"])
        return after

    async def address(self, case: Case) -> None:
        awb = await self.parcel()
        own = str(((await self.shipment(case, awb))["address"] or {}).get("pincode"))
        self.private.append(own)
        conversation, _ = await self.start(case, awb)
        typed = f"address galat hai. {HOUSE}, near {LANDMARK}, {UNSERVED}"
        refused = " ".join(await self.say(case, conversation, typed, "address"))
        case.expect("names the pincode that is not served", UNSERVED in refused)
        shown = " ".join(await self.say(case, conversation, f"sorry, {own}", "address"))
        whole = all(part in shown for part in (HOUSE, LANDMARK, own))
        case.expect("shows the whole corrected address", whole and UNSERVED not in shown)
        after = await self.agree(case, conversation, awb, "ADDRESS_UPDATED")
        stored = after["address"] or {}
        right = (stored.get("line1"), stored.get("landmark"), stored.get("pincode"))
        case.expect("the TMS has the confirmed address", right == (HOUSE, LANDMARK, own))
        case.expect("no booking came with it", after["bookings"] == 0)

    async def online_payment(self, case: Case) -> None:
        awb = await self.parcel()
        conversation, _ = await self.start(case, awb)
        await self.say(case, conversation, "online payment karna hai")
        after = await self.agree(case, conversation, awb, "PAYMENT_LINK_SENT")
        case.expect("switched to online payment", after["payment_mode"] == "PREPAID_PENDING")

    async def return_order(self, case: Case) -> None:
        awb = await self.parcel()
        conversation, _ = await self.start(case, awb)
        await self.say(case, conversation, "nahi chahiye, wapas le jao")
        await self.agree(case, conversation, awb, "RTO_CONFIRMED")
        await self.say(case, conversation, "kal shaam", "confirm")
        await self.say(case, conversation, "haan", "confirm")
        seen = await self.shipment(case, awb)
        case.expect("no booking after a return", seen["bookings"] == 0)

    async def errors(self, case: Case) -> None:
        awb, bogus = await self.parcel(), f"bogus-{secrets.token_hex(16)}"
        self.private += [f"{awb}9", bogus]
        start, unknown = "/api/eval/conversations", f"/api/eval/conversations/{uuid4()}/messages"
        for name, path, body, expected in (
            ("rejected key", start, {"awb": awb, "tms_api_key": bogus}, 401),
            ("unknown parcel", start, {"awb": f"{awb}9", "tms_api_key": self.state.key}, 404),
            ("unknown conversation", unknown, {"text": "yes"}, 404),
        ):
            answer = await self.post(case, path, body, "start")
            case.expect(f"{name} is {expected}", answer.status == expected)

    async def restarted(self, case: Case) -> None:
        assert self.restart is not None  # noqa: S101
        awb = await self.parcel()
        day = pick_days(ist_date(self.clock.now()))[0]
        conversation, _ = await self.start(case, awb)
        await self.offer(case, conversation, awb, f"{day.english} evening", day)
        await self.reserve("confirm")  # wait now, so that pacing does not count as cold start
        began, asked = self.clock.monotonic(), len(case.facts["statuses"])
        healthy = await self.restart()
        await self.confirm(case, conversation, awb, "yes", day, "evening", reserved=True)
        self.cold_start |= {
            "after_restart_healthz": healthy,
            "after_restart_first_judge_answer": round(self.answered_at - began, 2),
            "judge_requests_needed": len(case.facts["statuses"]) - asked,
        }

    async def log_is_clean(self, case: Case) -> None:
        assert self.app_log is not None  # noqa: S101
        written = self.app_log()
        clean = not any(value in written for value in self.private)
        case.expect("no key, parcel number or name in it", clean)

    async def run(self) -> Json:
        await self.tms.create_tenant()
        self.private.append(self.state.key)
        steps = {
            "1 booking with correction": self.booking,
            "2 start again": self.start_again,
            "3 STOP before booking": self.stop_first,
            "4 STOP after booking": self.stop_after_booking,
            "5 errors": self.errors,
        }
        if self.restart is not None:
            steps["6 restart between offer and yes"] = self.restarted
        steps |= {
            "7 address with a corrected pincode": self.address,
            "8 online payment": self.online_payment,
            "9 return": self.return_order,
        }
        if self.app_log is not None:
            steps["10 app log"] = self.log_is_clean
        cases = []
        for name, step in steps.items():
            case, began, waited = Case(name), self.clock.monotonic(), self.waited
            try:
                await step(case)
            except Failed as reason:
                case.expect(str(reason), False)
            pacing = self.waited - waited
            case.facts["seconds"] = round(self.clock.monotonic() - began - pacing, 1)
            case.facts["pacing_seconds"] = round(pacing, 1)
            cases.append(case)
            self.show(case)
        return self.report(cases)

    def show(self, case: Case) -> None:
        broken = [name for name, passed in case.checks.items() if not passed]
        line = f"{'PASS' if case.passed else 'FAIL'} {case.name} {case.facts['seconds']}s"
        retried = case.facts.get("statuses", []).count(503)
        line += f", {retried} answers were 503" if retried else ""
        print(self.hide(line + (f": {'; '.join(broken)}" if broken else "")), flush=True)

    def report(self, cases: list[Case]) -> Json:
        return {
            "passed": all(case.passed for case in cases),
            "tool_calls": len(self.tms.samples),
            "app_calls_reserved": self.reserved,
            "cold_start_seconds": self.cold_start,
            "latency_seconds": {
                kind: {"n": len(v), "median": round(statistics.median(v), 2), "max": max(v)}
                for kind, v in self.latencies.items()
            },
            "scenarios": {
                case.name: {"passed": case.passed, "checks": case.checks, **case.facts}
                for case in cases
            },
        }


class LocalApp:
    """Our app as its own process. It gets only these variables, and no TMS key of ours."""

    def __init__(self, database: URL, tms: str, workdir: Path) -> None:
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            port = int(probe.getsockname()[1])
        self.url = f"http://127.0.0.1:{port}"
        self.log = workdir / "app.log"
        self.keep_log = False
        self._workdir = workdir  # not the repository: the app would read its .env there
        self._process: subprocess.Popen[bytes] | None = None
        needed = ("PATH", "SYSTEMROOT", "TEMP", "TMP")
        self.env = {name: os.environ[name] for name in needed if name in os.environ} | {
            "PYTHONPATH": str(ROOT),
            "APP_ENV": "test",
            "PORT": str(port),
            "DATABASE_URL": database.render_as_string(hide_password=False),
            "TMS_BASE_URL": tms,
            "EVAL_HOOKS_ENABLED": "true",
            "AI_ENABLED": "false",
            "APP_ENCRYPTION_KEY": base64.urlsafe_b64encode(secrets.token_bytes(32)).decode(),
            "PHONE_HASH_SECRET": secrets.token_urlsafe(48),
            "TENANT_HASH_SECRET": secrets.token_urlsafe(48),
            "DEMO_SESSION_SECRET": secrets.token_urlsafe(48),
        }

    def stop(self) -> None:
        """A hard stop, like a host that loses the machine."""
        if self._process is not None:
            self._process.kill()
            self._process.wait(10)
            self._process = None

    def _spawn(self) -> subprocess.Popen[bytes]:
        with self.log.open("ab") as output:
            return subprocess.Popen(
                [sys.executable, "-m", "app"],
                cwd=self._workdir,
                env=self.env,
                stdout=output,
                stderr=subprocess.STDOUT,
            )

    async def restart(self) -> float:
        """Seconds from process start to a healthy /healthz."""
        self.stop()
        began = time.monotonic()
        self._process = process = self._spawn()
        async with httpx.AsyncClient(base_url=self.url, timeout=2, trust_env=False) as http:
            while process.poll() is None and time.monotonic() < began + 60:
                try:
                    if (await http.get("/healthz")).status_code == 200:
                        return round(time.monotonic() - began, 2)
                except httpx.TransportError:
                    await asyncio.sleep(0.05)
        raise ProbeStopped(f"the app did not become healthy, see {self.log}")

    def read_log(self) -> str:
        return self.log.read_text(encoding="utf-8", errors="replace")


@asynccontextmanager
async def local_app(tms: str) -> AsyncIterator[LocalApp]:
    """The process ends before its database is dropped, also after Ctrl+C."""
    workdir = Path(tempfile.mkdtemp(prefix="smoke-eval-"))
    async with throwaway_database() as database:
        app = LocalApp(database, tms, workdir)
        try:
            yield app
        finally:
            app.stop()
    # Not reached after an error, so the log is still there to explain it.
    if not app.keep_log:
        shutil.rmtree(workdir, ignore_errors=True)


async def play(app_url: str, state: State, local: LocalApp | None = None) -> Json:
    timeout = httpx.Timeout(70, connect=70)  # a sleeping free host needs about a minute
    async with (
        httpx.AsyncClient(base_url=app_url, timeout=timeout) as app,
        httpx.AsyncClient(
            base_url=local.env["TMS_BASE_URL"] if local else SANDBOX_ORIGIN,
            timeout=httpx.Timeout(20, connect=5),
        ) as tms,
    ):
        began = time.monotonic()
        try:
            health = local and await local.restart()
            if local is None and (await app.get("/healthz")).status_code != 200:
                raise ProbeStopped("the deployed app is not healthy")
        except httpx.TransportError as error:
            raise ProbeStopped(f"no answer from the app: {type(error).__name__}") from None
        judge = Judge(
            app,
            tms,
            SystemClock(),
            state=state,
            restart=local.restart if local else None,
            app_log=local.read_log if local else None,
        )
        judge.cold_start["first_healthz"] = health or round(time.monotonic() - began, 2)
        report = await judge.run()
        stamp = datetime.now(UTC)
        report = {
            "at": stamp.isoformat(timespec="seconds"),
            "target": "local process" if local else "deployed service",
            **report,
        }
        text = judge.hide(json.dumps(report, indent=2, ensure_ascii=False))
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    (STATE_DIR / f"smoke-eval-{stamp:%Y%m%d%H%M%S}.json").write_text(text, "utf-8")
    print(text)
    return report


async def main_async(url: str | None, *, keep_key: bool, tms: str = SANDBOX_ORIGIN) -> int:
    path = STATE_DIR / f"smoke-eval-tenant-{datetime.now(UTC):%Y%m%d%H%M%S}.json"
    state = State(path) if keep_key else MemoryState(path)
    if url is not None:
        report = await play(url, state)
    else:
        async with local_app(tms) as local:
            report = await play(local.url, state, local)
            if not report["passed"]:
                local.keep_log = True
                print(f"App log kept at {local.log}")
    print(
        f"Judge check: {'ok' if report['passed'] else 'FAILED'}, {report['tool_calls']} own calls"
    )
    return 0 if report["passed"] else 1


def deployed_origin(raw: str) -> str:
    try:
        parts = urlsplit(raw)
        plain = parts.scheme == "https" and parts.hostname and "@" not in parts.netloc
    except ValueError:
        plain = False
    if not plain or parts.path not in ("", "/") or parts.query or parts.fragment:
        raise argparse.ArgumentTypeError("must be an https origin without credentials or a path")
    return f"https://{parts.netloc}"


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="python -m tools.smoke_eval", description=__doc__)
    parser.add_argument("--allow-sandbox-writes", action="store_true", required=True)
    parser.add_argument("--url", type=deployed_origin, help="test this deployed service instead")
    parser.add_argument("--keep-key", action="store_true", help="save the key in private/probe/")
    options = parser.parse_args(argv)
    loop = asyncio.SelectorEventLoop if sys.platform == "win32" else None
    try:
        return asyncio.run(main_async(options.url, keep_key=options.keep_key), loop_factory=loop)
    except ProbeStopped as stopped:
        print(f"Stopped: {stopped}")
        return 2
    except KeyboardInterrupt:
        print("Interrupted")
        return 130


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
