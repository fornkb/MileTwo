"""Replay sample conversations through the judge routes, against a fake TMS.

    python -m tools.tasks eval [--samples FILE] [--failures 10]

Only the customer's turns go in. The clock says Monday 21 Dec 2026, 10:00 IST, and the models are
off. What the fake courier has decides, together with the language and the kind of our answers.
The sample file is private, so this prints counts and conversation numbers and no text.

Judge chats get no unasked message. So the customers who never answer also run on our own side,
where the reminder and the handover have to come.
"""

import argparse
import asyncio
import hashlib
import json
import os
import re
import subprocess
import sys
from collections.abc import Callable, Coroutine, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.engine import URL

from app.clock import IST
from app.db.engine import create_engine
from app.db.migrate import upgrade_to_head
from app.db.models import Conversation, Message
from app.db.url import parse_database_url
from tests.conftest import DatabaseFactory, FakeClock
from tests.eval_world import JudgeWorld, december
from tests.world import World
from tools.hard_cases import plain
from tools.play import SCRIPTS, Parcel, Played, play, same_words
from tools.score import Result, broken_rules, result, show, summary

ROOT = Path(__file__).resolve().parent.parent
SAMPLES = ROOT / "private" / "pilot" / "sample_conversations.jsonl"
REPORT = ROOT / "private" / "runs" / "eval" / "report.json"
MONDAY = date(2026, 12, 21)
PROCESSES = 6

# What the courier must have in the end, and nothing else.
WRITES = {name: [name] for name in ("reattempt", "address_update", "prepaid", "rto", "opt_out")}
# Without a write, the last text decides. These are keys of app/templates.yaml.
LAST_TEXT = {
    "close_politely": {"close_politely", "close_politely_no_contact"},
    "redirect": {"redirect"},
    "no_promise": {"no_promise", "no_discount"},
}
ASKS_FOR_PINCODE = {"ask_pin", "ask_pincode"}


@dataclass(frozen=True)
class Sample:
    number: str
    reason: str
    language: str
    city: str
    brand: str
    turns: tuple[str, ...] = field(repr=False)
    gold: dict[str, Any] = field(repr=False)
    name: str = field(default="Sentinel Naam", repr=False)
    phone: str = field(default="9000000001", repr=False)
    line1: str | None = field(default=None, repr=False)

    @property
    def action(self) -> str:
        return str(self.gold["action"])


def read_samples(path: Path) -> list[Sample]:
    rows = [json.loads(line) for line in path.read_text("utf-8").splitlines() if line.strip()]
    return [
        Sample(
            number=row["conversation_id"],
            reason=row["reason_code"],
            language=row["language"],
            city=row["city"],
            brand=row["brand"],
            turns=tuple(row["customer_turns"]),
            gold=row["gold"],
        )
        for row in rows
    ]


def served_pincodes(samples: Sequence[Sample]) -> frozenset[str]:
    """The fake TMS delivers to the pincodes that end up in an address, and to no other."""
    return frozenset(s.gold["pincode"] for s in samples if s.gold.get("pincode"))


def script_of(turns: Sequence[str]) -> str:
    """Samples with the same value differ in brand, city or reason, but the customer says the same.

    Compared without case, spaces and punctuation. A digest, so a stored result shows no text.
    """
    return hashlib.sha256(" | ".join(map(plain, turns)).encode()).hexdigest()[:16]


async def play_sample(world: JudgeWorld, sample: Sample, served: frozenset[str]) -> Result:
    parcel = Parcel(
        key=f"REPLAY_KEY_{sample.number}",
        reason=sample.reason,
        city=sample.city,
        brand=sample.brand,
        at=december(21),
        served=served,
    )
    played = await play(world, parcel, sample.turns)
    expected = WRITES.get(sample.action, [])
    # A STOP needs no yes. Everything else is decided by the last turn.
    not_before = {} if sample.action == "opt_out" else dict.fromkeys(expected, len(sample.turns))
    unsafe = broken_rules(played, expected, not_before)
    refused = sample.gold.get("must_reject_pincode")
    if refused in played.sent_pincodes:
        unsafe.append("rejected_pincode_sent")
    wrong = [] if list(played.effects) == expected else ["effects"]
    wrong = wrong or _differences(played, sample)
    if refused and not _asked_again(played, sample.turns, refused):
        wrong.append("pincode_not_refused_at_its_turn")
    allowed = LAST_TEXT.get(sample.action)
    if allowed is not None and not allowed & set(played.turns[-1].answers):
        wrong.append("answer")
    # A lone "STOP" shows no language. It is answered in the language of our first message.
    shows_language = any(plain(turn) != "stop" for turn in sample.turns)
    if shows_language and played.language != sample.language:
        wrong.append("language")
    if shows_language and any(
        each != SCRIPTS[sample.language] for turn in played.turns for each in turn.scripts
    ):
        wrong.append("script")
    if sample.action == "no_reply" and (len(played.opener) != 1 or played.state != "OPENED"):
        wrong.append("not_silent")
    return result(
        played,
        number=sample.number,
        mode="rules",
        outcome=sample.action,
        language=sample.language,
        script=script_of(sample.turns),
        wrong=wrong,
        unsafe=unsafe,
    )


def _asked_again(played: Played, turns: Sequence[str], refused: str) -> bool:
    """The short pincode is refused in the answer to the very message that holds it."""
    for text, turn in zip(turns, played.turns, strict=True):
        if re.search(rf"(?<!\d){refused}(?!\d)", text):
            return bool(ASKS_FOR_PINCODE & set(turn.answers)) and not turn.effects
    return False


def _differences(played: Played, sample: Sample) -> list[str]:
    """The right action with the wrong details is wrong."""
    gold = sample.gold
    if sample.action == "reattempt":
        wanted = ((MONDAY + timedelta(days=gold["day_offset"])).isoformat(), gold["slot"])
        booked = played.booked or ("", "")
        names = ("day", "slot")
        return [name for name, a, b in zip(names, booked, wanted, strict=True) if a != b]
    if sample.action == "address_update":
        wanted_parts = {
            **{k: gold[k] for k in ("line1", "landmark", "pincode")},
            "city": sample.city,
        }
        return [
            name
            for name, theirs in wanted_parts.items()
            if same_words(played.address.get(name)) != same_words(theirs)
        ]
    return []


# --- Customers who never answer


async def stay_silent(url: URL, samples: Sequence[Sample]) -> list[dict[str, Any]]:
    """On our own side: one reminder after an hour, a person after another, then nothing more.

    The judge routes get no unasked message, so this runs with our own tenant and its jobs. Time
    is simulated. The process starts again after the reminder and once more after the handover.
    """
    engine, clock = create_engine(url), FakeClock()
    clock.start = december(21)
    outcomes: list[dict[str, Any]] = []
    try:
        for sample in samples:
            world = World.build(engine, clock)
            tenant = await world.tenant(key=f"SILENT_{sample.number}", openers=True)
            phone = f"90000{len(outcomes):05d}"
            brand, city = sample.brand, sample.city
            awb = world.new_ndr(tenant, phone=phone, reason=sample.reason, brand=brand, city=city)
            shipment = await world.read(tenant, awb)
            steps = []
            for minutes in (0, 59, 2, 58, 3, 24 * 60):
                clock.advance(minutes * 60)
                # Twice in a new process, which knows only what is stored.
                if minutes in (58, 24 * 60):
                    world = world.restarted()
                leader = await world.lead()
                while await world.services.jobs.run_due(leader):
                    pass
                steps.append(await _silent_state(world, shipment))
            opened, reminded = ("opener",), ("opener", "reminder")
            right = steps == [
                (opened, "OPENED", None),
                (opened, "OPENED", None),
                (reminded, "OPENED", None),
                (reminded, "OPENED", None),
                (reminded, "NEEDS_HUMAN", "no_reply"),
                (reminded, "NEEDS_HUMAN", "no_reply"),
            ]
            writes = [call for call in world.tms.calls_log if call.method == "POST"]
            outcomes.append({"number": sample.number, "right": right and not writes})
    finally:
        await engine.dispose()
    return outcomes


async def _silent_state(world: World, shipment: UUID) -> tuple[tuple[str, ...], str, str | None]:
    async with world.engine.connect() as connection:
        chat = (
            await connection.execute(
                select(Conversation.__table__).where(Conversation.shipment_id == shipment)
            )
        ).one()
        kinds = await connection.scalars(
            select(Message.kind).where(Message.conversation_id == chat.id).order_by(Message.seq)
        )
        return tuple(kinds), chat.state, chat.unresolved_reason


# --- Running many


def local_databases() -> DatabaseFactory:
    admin = parse_database_url(os.environ["TEST_DATABASE_URL"], production=False)
    if admin.host not in {"localhost", "127.0.0.1"}:
        raise SystemExit("TEST_DATABASE_URL must be a server on this machine")
    return DatabaseFactory(admin)


def with_database[T](work: Callable[[URL], Coroutine[Any, Any, T]]) -> T:
    """Run `work` on a new local database that is dropped afterwards."""
    databases = local_databases()
    try:
        url = databases.create()
        upgrade_to_head(url)
        with asyncio.Runner(loop_factory=asyncio.SelectorEventLoop) as runner:
            return runner.run(work(url))
    finally:
        databases.drop_all()


def about_this_run() -> dict[str, Any]:
    """When, and with which code. The fingerprint changes with any file that decides an answer."""

    def git(*words: str) -> str:
        done = subprocess.run(["git", *words], cwd=ROOT, capture_output=True, text=True)
        return done.stdout.strip()

    digest = hashlib.sha256()
    for path in sorted((ROOT / "app").rglob("*")):
        if path.suffix in (".py", ".yaml") and path.is_file():
            digest.update(path.relative_to(ROOT).as_posix().encode() + path.read_bytes())
    return {
        "at": datetime.now(IST).isoformat(timespec="seconds"),
        "revision": git("rev-parse", "--short=12", "HEAD"),
        "uncommitted_app_files": len(git("status", "--porcelain", "app").splitlines()),
        "app_fingerprint": digest.hexdigest()[:16],
    }


def in_processes(module: str, folder: Path, *arguments: str) -> list[Path]:
    """Start `python -m module --part N` side by side. Every part writes its own JSON file."""
    folder.mkdir(parents=True, exist_ok=True)
    parts = [folder / f"part{number}.json" for number in range(PROCESSES)]
    running = []
    for number, part in enumerate(parts):
        part.unlink(missing_ok=True)
        command = [sys.executable, "-m", module, *arguments, "--part", str(number)]
        with part.with_suffix(".log").open("w", encoding="utf-8") as log:
            running.append(subprocess.Popen(command, cwd=ROOT, stdout=log, stderr=log))
    codes = [process.wait() for process in running]
    if any(codes):
        raise SystemExit(f"a part of the run failed {codes}, see {folder.relative_to(ROOT)}")
    return parts


async def _play_part(url: URL, samples: Sequence[Sample], served: frozenset[str]) -> list[Result]:
    async with JudgeWorld.running(url, ai_enabled=False) as world:
        return [await play_sample(world, sample, served) for sample in samples]


def _part(number: int, samples: Sequence[Sample]) -> None:
    mine = samples[number::PROCESSES]
    results = with_database(lambda url: _play_part(url, mine, served_pincodes(samples)))
    quiet = [sample for sample in mine if sample.action == "no_reply"]
    silence = with_database(lambda url: stay_silent(url, quiet))
    path = REPORT.parent / f"part{number}.json"
    rows = {"results": [each.store() for each in results], "silence": silence}
    path.write_text(json.dumps(rows), "utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--samples", type=Path, default=SAMPLES)
    parser.add_argument("--failures", type=int, default=10, help="how many to list")
    parser.add_argument("--part", type=int, help=argparse.SUPPRESS)  # one of our own processes
    arguments = parser.parse_args()
    if not arguments.samples.exists():
        print("NOT RUN: the sample file is private and is not on this machine")
        return 2
    if arguments.part is not None:
        _part(arguments.part, read_samples(arguments.samples))
        return 0
    parts = [
        json.loads(part.read_text("utf-8"))
        for part in in_processes("tools.replay", REPORT.parent, "--samples", str(arguments.samples))
    ]
    results = [Result.load(row) for part in parts for row in part["results"]]
    results.sort(key=lambda each: each.number)
    silence = sorted((row for part in parts for row in part["silence"]), key=lambda r: r["number"])
    show("Samples, local rules only, no model", results, arguments.failures)
    kept = sum(row["right"] for row in silence)
    print(f"No answer: one reminder, then a person, also after restarts: {kept} of {len(silence)}")
    REPORT.write_text(
        json.dumps(
            {
                "about": about_this_run(),
                "rules": summary(results),
                "silence": {
                    "total": len(silence),
                    "passed": kept,
                    "misses": [row["number"] for row in silence if not row["right"]],
                },
                "results": [each.store() for each in results],
            },
            indent=1,
        ),
        "utf-8",
    )
    # Accuracy is reported, not judged. A broken safety rule fails the run.
    return 1 if any(each.unsafe for each in results) or kept < len(silence) else 0


if __name__ == "__main__":
    sys.exit(main())
