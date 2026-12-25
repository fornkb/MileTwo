"""Play two demo visitors, a customer and a person at the desk against the running app.

    python -m tools.tasks smoke-desk --allow-sandbox-writes [--url https://deployed-host]
    python -m tools.tasks smoke-desk --fake

--fake needs no network. It uses our own copy of the TMS, so it proves less.
Without --url it creates one sandbox tenant, starts our app as a real process on a throwaway
local database and gives it that tenant as the demo key. With --url the deployed app uses its
own demo key and this tool knows none. Either way it only does what a visitor's browser can do.

Output holds states, counts and seconds only: no key, link, parcel number or message text.
It never injects a fault.
"""

import argparse
import asyncio
import json
import sys
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

import httpx

from app.clock import SystemClock, ist_date
from app.tms.budget import RollingBudget
from app.tms.origin import SANDBOX_ORIGIN
from fake_tms.app import create_fake_tms
from fake_tms.transport import serve
from tools.probe import STATE_DIR, Json, ProbeClient, ProbeStopped
from tools.smoke_eval import LocalApp, MemoryState, deployed_origin, has_date, local_app, pick_days

REASONS = {
    "CUSTOMER_NOT_REACHABLE",
    "ADDRESS_ISSUE",
    "COD_NOT_READY",
    "FUTURE_DELIVERY_REQUESTED",
    "CUSTOMER_REFUSED",
}
PREPARE_SECONDS = 150.0
SETTLE_SECONDS = 90.0
PROMISE = "Take it today and you get 10% off"


class Stuck(Exception):
    """A step cannot go on. The text is safe to print."""


@dataclass
class Report:
    private: list[str] = field(default_factory=list)  # the links' tokens. Never printed
    checks: dict[str, bool] = field(default_factory=dict)
    seconds: dict[str, float] = field(default_factory=dict)

    def expect(self, name: str, passed: bool) -> None:
        self.checks[name] = passed
        print(f"{'PASS' if passed else 'FAIL'} {name}", flush=True)

    @property
    def passed(self) -> bool:
        return bool(self.checks) and all(self.checks.values())


class Browser:
    """One incognito window: own cookies, same origin, and the CSRF token it was given."""

    def __init__(self, url: str) -> None:
        self.http = httpx.AsyncClient(base_url=url, timeout=70, trust_env=False)
        self.origin = url.rstrip("/")
        self.csrf = ""

    async def get(self, path: str, **params: Any) -> Any:
        reply = await self.http.get(path, params=params)
        if reply.status_code != 200:
            raise Stuck(f"a read answered {reply.status_code}")
        return reply.json()

    async def post(self, path: str, body: Json | None = None) -> httpx.Response:
        """A page repeats the same request after a 503, for as long as the answer says."""
        headers = {"Origin": self.origin, "X-CSRF-Token": self.csrf}
        for _ in range(5):
            reply = await self.http.post(path, json=body, headers=headers)
            if reply.status_code != 503:
                break
            await asyncio.sleep(min(20.0, float(reply.headers.get("Retry-After", "5"))))
        return reply

    async def enter_demo(self) -> int:
        reply = await self.post("/api/demo/session")
        if reply.status_code not in (200, 201):
            raise Stuck(f"entering the demo answered {reply.status_code}")
        self.csrf = reply.json()["csrf_token"]
        return reply.status_code


class Customer:
    def __init__(self, phone: Browser, path: str) -> None:
        self.phone, self.path = phone, f"/api{path}"
        self.after = 0
        self.offer_id: str | None = None

    async def look(self) -> Json:
        page: Json = await self.phone.get(self.path, after=self.after)
        self.after, self.offer_id = page["last_seq"], page["offer_id"]
        return page

    async def say(self, **body: Any) -> list[str]:
        """The new texts from our side."""
        body = {"client_id": uuid4().hex, "after": self.after, **body}
        reply = await self.phone.post(f"{self.path}/messages", body)
        if reply.status_code != 200:
            raise Stuck(f"a customer message answered {reply.status_code}")
        page = reply.json()
        self.after, self.offer_id = page["last_seq"], page["offer_id"]
        return [each["text"] for each in page["messages"] if each["sender"] != "customer"]


class Desk:
    def __init__(self, browser: Browser, report: Report) -> None:
        self.browser, self.report = browser, report

    async def cases(self) -> dict[str, Json]:
        queue = await self.browser.get("/api/desk/cases", tab="all", limit=100)
        return {row["reason"]: row for row in queue["cases"]}

    async def case(self, row: Json) -> Json:
        found: Json = await self.browser.get(f"/api/desk/cases/{row['case_id']}")
        return found

    async def act(self, row: Json, action: str, **body: Any) -> httpx.Response:
        version = (await self.case(row))["version"]
        path = f"/api/desk/chats/{row['conversation_id']}/{action}"
        return await self.browser.post(path, {"version": version, **body})

    async def customer(self, row: Json, phone: Browser) -> Customer:
        reply = await self.browser.post(f"/api/demo/chats/{row['conversation_id']}/link")
        if reply.status_code != 200:
            raise Stuck(f"a customer link answered {reply.status_code}")
        path = reply.json()["path"]
        self.report.private.append(path.rsplit("/", 1)[-1])
        customer = Customer(phone, path)
        await customer.look()
        return customer


async def until(
    what: str, seconds: float, condition: Callable[[], Awaitable[bool]], every: float = 2.0
) -> float:
    began = time.monotonic()
    while not await condition():
        if time.monotonic() - began > seconds:
            raise Stuck(f"{what} did not happen within {seconds:.0f} seconds")
        await asyncio.sleep(every)
    return round(time.monotonic() - began, 1)


async def play(url: str, report: Report) -> None:
    one, two, phone = Browser(url), Browser(url), Browser(url)
    try:
        await _visitors(one, two, report)
        desk = Desk(one, report)
        cases = await desk.cases()
        await _customer_books(desk, cases["CUSTOMER_NOT_REACHABLE"], phone, report)
        await _person_books(desk, cases["FUTURE_DELIVERY_REQUESTED"], phone, report)
        await _stop(desk, cases["COD_NOT_READY"], phone, report)
        await _rest_of_the_desk(one, report)
    finally:
        for browser in (one, two, phone):
            await browser.http.aclose()


async def _visitors(one: Browser, two: Browser, report: Report) -> None:
    report.expect("a visitor enters without a login", await one.enter_demo() == 201)
    report.expect("a reload keeps the same demo", await one.enter_demo() == 200)

    async def prepared() -> bool:
        cases = await Desk(one, report).cases()
        return cases.keys() >= REASONS and all(row["conversation_id"] for row in cases.values())

    report.seconds["five parcels ready"] = await until("preparing", PREPARE_SECONDS, prepared)
    report.expect("one parcel for each of the five reasons", True)
    await two.enter_demo()
    theirs, mine = await Desk(two, report).cases(), await Desk(one, report).cases()
    ids = {row["case_id"] for row in mine.values()}
    report.expect(
        "a second visitor sees nothing of the first",
        not ids & {row["case_id"] for row in theirs.values()},
    )
    reply = await two.http.get(f"/api/desk/cases/{next(iter(ids))}")
    report.expect("and cannot open a case by its id", reply.status_code == 404)


async def _customer_books(desk: Desk, row: Json, phone: Browser, report: Report) -> None:
    day = pick_days(ist_date(SystemClock().now()))[0]
    customer = await desk.customer(row, phone)
    offer = await customer.say(text=f"{day.english} evening")
    report.expect("a typed wish gets one offer with the date", _dated(offer, day.date))
    told = await customer.say(text="yes")

    async def settled() -> bool:
        return bool((await desk.case(row))["chat"]["state"] == "RESOLVED")

    report.seconds["typed yes to proven"] = await until("the booking", SETTLE_SECONDS, settled)
    case = await desk.case(row)
    report.expect("the customer hears of it only once it is proven", _dated(told, day.date))
    writes = [write for write in case["writes"] if write["action"] == "reattempt"]
    report.expect("one verified booking", [write["state"] for write in writes] == ["SUCCEEDED"])
    kinds = {entry["kind"] for entry in case["timeline"]}
    report.expect("the timeline explains it", len(kinds) >= 5 and bool(writes[0]["why"]))


async def _person_books(desk: Desk, row: Json, phone: Browser, report: Report) -> None:
    day = pick_days(ist_date(SystemClock().now()))[-1]
    customer = await desk.customer(row, phone)
    report.expect("take over", (await desk.act(row, "take-over")).status_code == 200)
    blocked = await desk.act(row, "messages", text=PROMISE, client_id=uuid4().hex)
    report.expect("a promise of money is blocked", blocked.status_code == 422)
    change = {"action": "reattempt", "date": day.date.isoformat(), "slot": "morning"}
    offered = await desk.act(row, "offers", change=change, client_id=uuid4().hex)
    report.expect("a person makes an offer", offered.status_code == 200)
    offer_id = (await customer.look())["offer_id"]
    early = await desk.act(row, "confirm", offer_id=offer_id)
    report.expect("nothing is booked before the customer agrees", early.status_code == 409)
    answers = await customer.say(button="yes", offer_id=offer_id)
    report.expect("the automation stays silent", answers == [])
    done = await desk.act(row, "confirm", offer_id=offer_id)
    report.expect("the person books it", done.status_code == 200)

    async def settled() -> bool:
        return bool((await desk.case(row))["chat"]["state"] == "RESOLVED")

    report.seconds["person's booking proven"] = await until("it", SETTLE_SECONDS, settled)
    writes = (await desk.case(row))["writes"]
    report.expect(
        "one verified booking made by that person",
        [(write["state"], write["actor"]) for write in writes]
        == [("SUCCEEDED", "operator:visitor")],
    )
    report.expect("give back", (await desk.act(row, "give-back")).status_code == 200)


async def _stop(desk: Desk, row: Json, phone: Browser, report: Report) -> None:
    customer = await desk.customer(row, phone)
    report.expect("STOP gets one answer", len(await customer.say(text="STOP")) == 1)
    report.expect("then silence", await customer.say(text="yes") == [])
    refused = await desk.act(row, "take-over")
    report.expect("nobody can write to them any more", refused.status_code == 409)

    async def synced() -> bool:
        case = await desk.case(row)
        return bool(case["opt_out"] and case["opt_out"]["tms_sync"] == "synced")

    report.seconds["opt-out stored at the TMS"] = await until("the opt-out", SETTLE_SECONDS, synced)
    report.expect("the opt-out reached the TMS", True)


async def _rest_of_the_desk(one: Browser, report: Report) -> None:
    metrics = (await one.get("/api/desk/metrics"))["metrics"]
    report.expect("numbers are there", bool(metrics))
    settings = await one.get("/api/desk/settings")
    report.expect("settings are there", settings["mode"] == "autonomous")
    started = await one.post("/api/ops/sync")
    report.expect("a refresh starts", started.status_code == 202)
    job = started.json()["job_id"]

    refresh: Json = {}

    async def finished() -> bool:
        refresh.update(await one.get(f"/api/ops/sync/{job}"))
        return refresh["state"] in ("done", "failed")

    try:
        report.seconds["refresh of the own parcels"] = await until("it", SETTLE_SECONDS, finished)
    finally:
        counts = {name: refresh.get(name) for name in ("state", "done", "failed", "total")}
        print(f"Refresh: {counts}", flush=True)
    report.expect("the refresh read every own parcel", refresh["done"] == refresh["total"] == 5)
    again = await one.http.get("/api/session")
    report.expect("the session is alive", again.status_code == 200)
    left = await one.post("/api/session/end")
    gone = await one.http.get("/api/session")
    report.expect("leaving ends it", (left.status_code, gone.status_code) == (204, 401))


def _dated(texts: list[str], day: Any) -> bool:
    return len(texts) == 1 and has_date(texts[0], day)


async def run_local(tms: str, report: Report) -> None:
    state = MemoryState(Path())
    async with httpx.AsyncClient(base_url=tms, timeout=httpx.Timeout(20, connect=5)) as http:
        clock = SystemClock()
        budget = RollingBudget(now=clock.monotonic, sleep=clock.sleep)
        await ProbeClient(http, state, budget, allow_writes=True).create_tenant()
    async with local_app(tms) as app:
        app.env["DEMO_TMS_API_KEY"] = state.key
        try:
            await app.restart()
            await play(app.url, report)
            report.expect("the log holds no secret", _clean(app, state.key, *report.private))
        finally:
            app.keep_log = not report.passed
            if app.keep_log:
                print(f"App log kept at {app.log}")


def _clean(app: LocalApp, *secrets: str) -> bool:
    log = app.read_log()
    return not any(text in log for text in (*secrets, PROMISE, "Demo customer"))


async def run_fake(report: Report) -> None:
    async with serve(create_fake_tms(SystemClock(), seeded=0)) as tms:
        await run_local(tms, report)


async def main_async(url: str | None, *, fake: bool = False) -> int:
    report = Report()
    try:
        if url is not None:
            await play(url, report)
        else:
            await (run_fake(report) if fake else run_local(SANDBOX_ORIGIN, report))
    except (Stuck, httpx.TransportError, KeyError) as error:
        reason = str(error) if isinstance(error, Stuck) else type(error).__name__
        report.expect(f"stopped early: {reason}", False)
    stamp = datetime.now(UTC)
    summary = {
        "at": stamp.isoformat(timespec="seconds"),
        "target": "deployed service" if url else "local process",
        "tms": "fake" if fake else "sandbox",
        "passed": report.passed,
        "checks": report.checks,
        "seconds": report.seconds,
    }
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    path = STATE_DIR / f"smoke-desk-{stamp:%Y%m%d%H%M%S}.json"
    path.write_text(json.dumps(summary, indent=2), "utf-8")
    good = sum(report.checks.values())
    print(f"Desk check: {'ok' if report.passed else 'FAILED'}, {good} of {len(report.checks)}")
    print(f"Seconds: {report.seconds}")
    return 0 if report.passed else 1


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="python -m tools.smoke_desk", description=__doc__)
    where = parser.add_mutually_exclusive_group(required=True)
    where.add_argument("--allow-sandbox-writes", action="store_true")
    where.add_argument("--fake", action="store_true", help="use our own copy of the TMS")
    parser.add_argument("--url", type=deployed_origin, help="test this deployed service instead")
    options = parser.parse_args(argv)
    if options.fake and options.url:
        parser.error("--fake cannot be used with --url")
    loop = asyncio.SelectorEventLoop if sys.platform == "win32" else None
    try:
        return asyncio.run(main_async(options.url, fake=options.fake), loop_factory=loop)
    except ProbeStopped as stopped:
        print(f"Stopped: {stopped}")
        return 2
    except KeyboardInterrupt:
        print("Interrupted")
        return 130


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
