"""The judge check against a small stand-in for our endpoints, and the fake TMS.

The stand-in follows the contract by script. Its flaws prove that the check can fail.
"""

import asyncio
import contextlib
import json
import os
import re
from collections.abc import AsyncIterator
from datetime import date, timedelta
from pathlib import Path
from typing import Any
from uuid import uuid4

import httpx
import psycopg
import pytest
from fastapi import FastAPI
from sqlalchemy.engine import URL
from starlette.responses import JSONResponse

from app.clock import ist_date
from app.tms.budget import CALLS_PER_WINDOW
from fake_tms.app import FakeTms, TmsError, create_fake_tms
from fake_tms.transport import FakeTransport, serve
from tests.conftest import FakeClock
from tools import smoke_eval
from tools.probe import Json, ProbeStopped, State
from tools.smoke_eval import (
    CUSTOMER,
    HOUSE,
    LANDMARK,
    UNSERVED,
    Case,
    Judge,
    LocalApp,
    has_date,
    main,
    pick_days,
)

EVAL = "/api/eval/conversations"


class StandIn:
    """Understands exactly the messages the check sends."""

    def __init__(self, tms: FakeTms, flaw: str = "") -> None:
        self.tms, self.flaw = tms, flaw
        self.chats: dict[str, Json] = {}
        self.app = FastAPI()
        self.app.post(EVAL)(self.start)
        self.app.post(EVAL + "/{conversation}/messages")(self.message)

    async def start(self, body: Json) -> Any:
        tenant = self.tms.tenants.get(body["tms_api_key"])
        if tenant is None:
            return JSONResponse({"error": {"code": "key_rejected"}}, 401)
        if body["awb"] not in tenant.shipments:
            return JSONResponse({"error": {"code": "unknown_parcel"}}, 404)
        known = [name for name, chat in self.chats.items() if chat["awb"] == body["awb"]]
        name = known[0] if known else str(uuid4())
        chat = self.chats.setdefault(name, {"awb": body["awb"], "tenant": tenant, "stop": False})
        return {"conversation_id": name, "messages": self._say(chat, f"Namaste {CUSTOMER}")}

    async def message(self, conversation: str, body: Json) -> Any:
        chat = self.chats.get(conversation)
        if chat is None:
            return JSONResponse({"error": {"code": "unknown_conversation"}}, 404)
        text = body["text"].lower()
        if text == "stop":
            self._write(chat, "opt-out", {})
            reply = self._say(chat, "Ok, no more messages")
            chat["stop"] = True
            return {"messages": reply}
        if chat["stop"]:
            return {"messages": self._say(chat, "Hello again")}
        if text in ("yes", "haan"):
            return self._confirm(chat)
        if chat.get("over") and self.flaw != "books after a return":
            return {"messages": self._say(chat, "Our team will help")}
        if other := self._other_action(chat, body["text"]):
            return {"messages": self._say(chat, other)}
        chat["offer"] = self._understand(text)
        day = date.fromisoformat(chat["offer"]["date"])
        if self.flaw == "books on offer":
            self._write(chat, "reattempt", chat["offer"])
        return {"messages": self._say(chat, f"{day:%a} {day.day} {day:%b}, theek hai?")}

    def _other_action(self, chat: Json, text: str) -> str | None:
        """An address, online payment or a return. The answer when the text is about one."""
        pincode = text[-6:] if text[-6:].isdigit() else None
        if pincode == UNSERVED:
            chat["refused"] = pincode
            return f"No delivery to {pincode}"
        if pincode is not None:
            if self.flaw == "keeps the refused pincode":
                pincode = chat["refused"]
            address = {"line1": HOUSE, "landmark": LANDMARK, "city": "X", "pincode": pincode}
            action, details = "address", address
            answer = f"{HOUSE}, {LANDMARK}, {pincode}?"
        elif "online" in text:
            action, details, answer = "payment-mode", {"mode": "PREPAID"}, "Pay online?"
        elif "wapas" in text:
            action, details, answer = "rto", {"reason": "customer"}, "Return it?"
        else:
            return None
        chat["agreed"] = action, details
        if self.flaw == "writes before the yes":
            self._write(chat, action, details)
        return answer

    def _confirm(self, chat: Json) -> Any:
        if agreed := chat.pop("agreed", None):
            with contextlib.suppress(TmsError):
                self._write(chat, *agreed)
            chat["over"] = agreed[0] == "rto"
            chat["last_change"] = agreed
            link = " https://pay.example" if self.flaw == "shows the payment link" else ""
            return {"messages": self._say(chat, f"Done{link}")}
        if "last_change" in chat and "offer" not in chat:
            # Another yes after an address, payment or return has no slot to book.
            if self.flaw == "repeats a change":
                self._write(chat, *chat["last_change"])
            return {"messages": self._say(chat, "Already handled")}
        if chat.get("over") and self.flaw != "books after a return":
            return {"messages": self._say(chat, "Our team will help")}
        if not chat.get("booked") or self.flaw == "books twice":
            self._write(chat, "reattempt", chat["offer"])
        if self.flaw == "slow once" and not chat.get("booked"):
            chat["booked"] = True
            return JSONResponse({"error": {"code": "pending"}}, 503, {"Retry-After": "7"})
        chat["booked"] = True
        return {"messages": self._say(chat, "Confirmed")}

    def _say(self, chat: Json, text: str) -> list[Json]:
        silent = chat["stop"] and self.flaw != "talks after STOP"
        return [] if silent else [{"text": text}]

    def _write(self, chat: Json, action: str, body: Json) -> None:
        self.tms.write(chat["tenant"], chat["awb"], action, body, str(uuid4()))

    def _understand(self, text: str) -> Json:
        today = ist_date(self.tms.clock.now())
        text = text.replace("day after tomorrow", "parso").replace("tomorrow", "kal")
        named = [
            today + timedelta(days=offset)
            for offset, word in enumerate(("-", "kal", "parso"))
            if word in text
        ] or [
            day
            for offset in range(1, 7)
            if f"{(day := today + timedelta(days=offset)):%A}".lower() in text
        ]
        slot = "morning" if "subah" in text else "evening"
        return {"date": named[0].isoformat(), "slot": slot}


class World:
    def __init__(self, clock: FakeClock, flaw: str = "") -> None:
        self.clock = clock
        fake = create_fake_tms(clock, seeded=0, calls_per_minute=None)
        self.tms: FakeTms = fake.state.tms
        self.stand_in = StandIn(self.tms, flaw)
        self.restarts = 0
        self.log = "nothing private"
        self.judge = Judge(
            httpx.AsyncClient(
                transport=httpx.ASGITransport(self.stand_in.app), base_url="http://app.test"
            ),
            httpx.AsyncClient(transport=FakeTransport(fake), base_url="http://tms.test"),
            clock,
            restart=self._restart,
            app_log=lambda: self.log,
        )

    async def _restart(self) -> float:
        self.restarts += 1
        self.clock.advance(4)
        return 4.0


async def failed_checks(world: World) -> dict[str, list[str]]:
    report = await world.judge.run()
    assert report["passed"] is not any(not s["passed"] for s in report["scenarios"].values())
    return {
        name.split()[0]: [check for check, passed in scenario["checks"].items() if not passed]
        for name, scenario in report["scenarios"].items()
        if not scenario["passed"]
    }


# --- arguments and days


def test_it_refuses_to_run_without_the_write_flag() -> None:
    with pytest.raises(SystemExit) as refused:
        main([])
    assert refused.value.code == 2


@pytest.mark.parametrize(
    "arguments",
    [
        ["--url", "http://example.test"],
        ["--url", "https://user:pass@example.test"],
        ["--url", "https://example.test/path"],
        ["--url", "https://example.test/?key=1"],
        ["--url", "https://[broken"],
        ["--key", "anything"],
        ["--tms-api-key", "anything"],
    ],
)
def test_it_refuses_unsafe_arguments(arguments: list[str]) -> None:
    with pytest.raises(SystemExit) as refused:
        main(["--allow-sandbox-writes", *arguments])
    assert refused.value.code == 2


def test_days_are_bookable_and_different_on_every_day_of_a_year() -> None:
    for offset in range(366):
        today = date(2026, 12, 20) + timedelta(days=offset)
        first, second = pick_days(today)
        assert today < first.date < second.date <= today + timedelta(days=3)
        assert 6 not in (first.date.weekday(), second.date.weekday())
        words = {"kal": 1, "parso": 2}
        for day in (first, second):
            ahead = (day.date - today).days
            assert words.get(day.hinglish, 3) == ahead
            assert ahead < 3 or day.english == f"{day.date:%A}"


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Thu 24 Dec, morning", True),
        ("24th December", True),
        ("Dec 24", True),
        ("गुरुवार 24 दिसंबर", True),
        ("२४ दिसंबर", True),
        ("25 Dec", False),
        ("124 Dec", False),
        ("between 9 and 24", False),
    ],
)
def test_date_in_a_reply(text: str, expected: bool) -> None:
    assert has_date(text, date(2026, 12, 24)) is expected


# --- the scenarios


async def test_a_correct_service_passes_and_nothing_private_leaves(
    fake_clock: FakeClock, capsys: pytest.CaptureFixture[str]
) -> None:
    world = World(fake_clock)
    report = await world.judge.run()
    assert report["passed"], report
    assert len(report["scenarios"]) == 10
    assert world.restarts == 1
    assert report["cold_start_seconds"]["after_restart_healthz"] == 4.0
    assert report["tool_calls"] == len(world.tms.calls_log)

    printed = capsys.readouterr().out
    assert printed.count("PASS") == 10
    text = printed + json.dumps(report, ensure_ascii=False)
    [(key, tenant)] = world.tms.tenants.items()
    private = [key, CUSTOMER, "Namaste", *tenant.shipments, *world.stand_in.chats]
    assert not [value for value in private if value in text]


@pytest.mark.parametrize(
    ("flaw", "scenarios"),
    [
        ("books twice", {"1", "2"}),
        ("books on offer", {"1", "2", "4", "6"}),
        ("talks after STOP", {"3", "4"}),
        ("keeps the refused pincode", {"7"}),
        ("writes before the yes", {"7", "8", "9"}),
        ("shows the payment link", {"7", "8", "9"}),
        ("books after a return", {"9"}),
        ("repeats a change", {"7", "8", "9"}),
    ],
)
async def test_a_wrong_service_fails(fake_clock: FakeClock, flaw: str, scenarios: set[str]) -> None:
    assert (await failed_checks(World(fake_clock, flaw))).keys() == scenarios


async def test_a_503_is_repeated_after_the_named_wait_and_reported(fake_clock: FakeClock) -> None:
    world = World(fake_clock, "slow once")
    report = await world.judge.run()
    assert report["passed"], report
    assert report["scenarios"]["1 booking with correction"]["statuses"].count(503) == 1
    assert report["cold_start_seconds"]["judge_requests_needed"] == 2


async def test_a_private_value_in_the_app_log_fails(fake_clock: FakeClock) -> None:
    world = World(fake_clock)
    world.log = f"parcel for {CUSTOMER}"
    assert (await failed_checks(world)).keys() == {"10"}


async def test_an_unavailable_service_fails_every_scenario(fake_clock: FakeClock) -> None:
    world = World(fake_clock)

    def unavailable(_request: httpx.Request) -> httpx.Response:
        body = {"error": {"code": "not_implemented", "message": "x"}}
        return httpx.Response(503, json=body, headers={"Retry-After": "5"})

    world.judge.app = httpx.AsyncClient(
        transport=httpx.MockTransport(unavailable), base_url="http://app.test"
    )
    assert (await failed_checks(world)).keys() == set("123456789")


async def test_own_calls_and_reserved_calls_share_one_budget(fake_clock: FakeClock) -> None:
    world = World(fake_clock)
    moments: list[float] = []
    acquire = world.judge.budget.acquire

    async def record() -> None:
        await acquire()
        moments.append(fake_clock.monotonic())

    world.judge.budget.acquire = record  # type: ignore[method-assign]
    report = await world.judge.run()
    assert len(moments) == report["tool_calls"] + report["app_calls_reserved"]
    busiest = max(sum(start <= m < start + 60 for m in moments) for start in moments)
    assert busiest <= CALLS_PER_WINDOW
    assert world.judge.waited > 0


def test_output_is_hidden_even_if_an_answer_repeats_a_secret(
    fake_clock: FakeClock, capsys: pytest.CaptureFixture[str]
) -> None:
    judge = World(fake_clock).judge
    judge.private.append("PARCEL-1")
    judge.conversations.append("chat-1")
    judge.show(Case("x", {"broken PARCEL-1 chat-1": False}, {"seconds": 1}))
    assert capsys.readouterr().out == "FAIL x 1s: broken [hidden] [hidden]\n"


# --- the real process


@pytest.fixture
async def tms_url() -> AsyncIterator[str]:
    async with serve(create_fake_tms(calls_per_minute=None)) as url:
        yield url


async def test_the_app_process_starts_restarts_and_gets_no_key(
    database: URL, tms_url: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("TMS_API_KEY", "must-not-pass")
    local = LocalApp(database, tms_url, tmp_path)
    assert "must-not-pass" not in local.env.values()
    assert not local.env.keys() & {"TMS_API_KEY", "GEMINI_API_KEY", "GROQ_API_KEY"}
    try:
        assert 0 < await local.restart() < 60
        first = local._process
        assert 0 < await local.restart() < 60
        assert first is not None
        assert first.poll() is not None, "the old process is gone"
        second = local._process
        # Hooks are on: a bad body is refused, and not answered with 404.
        async with httpx.AsyncClient(base_url=local.url) as http:
            assert (await http.post(EVAL, json={})).status_code != 404
    finally:
        local.stop()
    assert second is not None
    assert second.poll() is not None


@pytest.mark.parametrize("problem", [ProbeStopped("planned"), KeyboardInterrupt("planned"), None])
async def test_cleanup_and_report_file(
    problem: BaseException | None,
    databases: object,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    fake_clock: FakeClock,
    tms_url: str,
) -> None:
    """The process ends and the database goes, whatever ends the run."""
    seen: list[LocalApp] = []
    monkeypatch.setattr(smoke_eval, "STATE_DIR", tmp_path / "probe")
    monkeypatch.setattr("tempfile.tempdir", str(tmp_path))

    async def run(judge: Judge) -> Json:
        if problem is not None:
            raise problem
        judge.private.append("PARCEL-1")
        return {"passed": True, "tool_calls": 0, "leak": "PARCEL-1"}

    async def play(url: str, state: State, local: LocalApp | None = None) -> Json:
        assert local is not None
        seen.append(local)
        return await real_play(url, state, local)

    real_play = smoke_eval.play
    monkeypatch.setattr(Judge, "run", run)
    monkeypatch.setattr(smoke_eval, "play", play)
    work = smoke_eval.main_async(None, keep_key=False, tms=tms_url)
    if problem is None:
        assert await work == 0
        [report] = (tmp_path / "probe").iterdir()
        assert re.fullmatch(r"smoke-eval-\d{14}\.json", report.name)
        assert json.loads(report.read_text("utf-8"))["leak"] == "[hidden]"
    else:
        with pytest.raises(type(problem), match=r"^planned$"):
            await work
    [local] = seen
    assert local._process is None
    name = re.search(r"check_\w+", local.env["DATABASE_URL"])
    assert name is not None

    def remaining() -> int:
        with psycopg.connect(os.environ["TEST_DATABASE_URL"]) as connection:
            query = "SELECT count(*) FROM pg_database WHERE datname = %s"
            row = connection.execute(query, (name.group(),)).fetchone()
            return int(row[0]) if row else 0

    assert await asyncio.to_thread(remaining) == 0
