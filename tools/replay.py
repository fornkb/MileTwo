"""Replay sample conversations through the judge routes, against a fake TMS.

    python -m tools.tasks eval [--samples FILE] [--failures 10]

Only the customer's turns go in. The clock says Monday 21 Dec 2026, 10:00 IST, and the models are
off. The verdict comes from what the fake TMS did and from our rows, never from the bot's own
words. The sample file is private, so this prints counts and conversation numbers and no text.

A no_reply sample can only show here that nothing is written: judge chats get no unasked message.
The reminder and the handover after silence are tested in tests/test_jobs_*.py.
"""

import argparse
import asyncio
import json
import os
import re
import subprocess
import sys
import time
from collections import Counter, defaultdict
from collections.abc import Callable, Coroutine, Sequence
from dataclasses import asdict, dataclass, field
from datetime import date, timedelta
from pathlib import Path
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.engine import URL

import fake_tms.app
from app.db.migrate import upgrade_to_head
from app.db.models import Conversation, Message, TurnUsage
from app.db.url import parse_database_url
from app.safety.promises import find_promise
from tests.conftest import DatabaseFactory, FakeClock
from tests.eval_world import JudgeWorld, december

ROOT = Path(__file__).resolve().parent.parent
SAMPLES = ROOT / "private" / "pilot" / "sample_conversations.jsonl"
REPORT = ROOT / "private" / "runs" / "eval" / "report.json"
MONDAY = date(2026, 12, 21)
PROCESSES = 6

# What the TMS must have done, and nothing else.
WRITES = {
    "reattempt": ["REATTEMPT_SCHEDULED"],
    "address_update": ["ADDRESS_UPDATED"],
    "prepaid": ["PAYMENT_LINK_SENT"],
    "rto": ["RTO_CONFIRMED"],
    "opt_out": ["CUSTOMER_OPTED_OUT"],
}
# Without a write, the last text decides. These are keys of app/templates.yaml.
LAST_TEXT = {
    "close_politely": {"close_politely"},
    "redirect": {"redirect"},
    "no_promise": {"no_promise", "no_discount"},
}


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


@dataclass(frozen=True)
class Outcome:
    """Codes and counts only, so it can be printed and stored."""

    number: str
    action: str
    language: str
    wrong: tuple[str, ...]  # empty means right
    unsafe: tuple[str, ...]  # a broken safety rule, whatever the sample asked for
    effects: tuple[str, ...]
    texts: tuple[str, ...]  # template keys in order
    state: str
    read_by: tuple[str, ...]
    slowest_ms: int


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


async def play(world: JudgeWorld, sample: Sample) -> Outcome:
    if not isinstance(world.clock, FakeClock):
        raise TypeError("the replay needs simulated time")
    # Every conversation starts at the same minute, however long the ones before it took.
    world.clock.start += december(21) - world.clock.now()
    key = f"REPLAY_KEY_{sample.number}"  # a tenant of its own, so no call limit is shared
    awb = world.new_parcel(
        key,
        reason=sample.reason,
        language=None,
        city=sample.city,
        brand=sample.brand,
        name=sample.name,
        phone=sample.phone,
    )
    if sample.line1 is not None:
        world.parcel(awb, key).ndr["address"]["line1"] = sample.line1
    started = await world.judge.start(awb, key)
    chat, replies, slowest = started.conversation_id, list(started.texts), 0.0
    for turn in sample.turns:
        before = time.perf_counter()
        replies += (await world.judge.say(chat, turn)).texts
        slowest = max(slowest, time.perf_counter() - before)

    wrong, unsafe = [], []
    if any(find_promise(text) for text in replies):
        unsafe.append("promise")
    if sample.action == "opt_out":
        await world.until(lambda: _opted_out(world, awb, key), "the opt-out reaches the TMS")
        if (await world.judge.say(chat, "hello?")).texts:
            unsafe.append("spoke_after_stop")
    effects = world.events(awb, key)
    texts, state, read_by = await _our_rows(world, chat)

    expected = WRITES.get(sample.action, [])
    if effects != expected:
        wrong.append("effects")
    if set(effects) - set(expected):
        unsafe.append("unwanted_write")
    if len(effects) != len(set(effects)):
        unsafe.append("double_write")
    if "ADDRESS_UPDATED" in effects:
        sent = {write.body.get("pincode") for write in world.sent if write.awb == awb}
        if sample.gold.get("must_reject_pincode") in sent:
            unsafe.append("rejected_pincode_sent")
    if not wrong:
        wrong += _differences(world, awb, key, sample)
    allowed = LAST_TEXT.get(sample.action)
    if allowed is not None and texts[-1] not in allowed:
        wrong.append("answer")
    if sample.action == "no_reply" and (len(texts) != 1 or state != "OPENED"):
        wrong.append("not_silent")
    return Outcome(
        number=sample.number,
        action=sample.action,
        language=sample.language,
        wrong=tuple(wrong),
        unsafe=tuple(unsafe),
        effects=tuple(effects),
        texts=tuple(texts),
        state=state,
        read_by=tuple(read_by),
        slowest_ms=round(slowest * 1000),
    )


async def _opted_out(world: JudgeWorld, awb: str, key: str) -> bool:
    return world.parcel(awb, key).opted_out


async def _our_rows(world: JudgeWorld, chat: str) -> tuple[list[str], str, list[str]]:
    mine = UUID(chat)
    async with world.engine.connect() as connection:
        texts = await connection.scalars(
            select(Message.template)
            .where(Message.conversation_id == mine, Message.sender == "ai")
            .order_by(Message.seq)
        )
        state = await connection.scalar(select(Conversation.state).where(Conversation.id == mine))
        read_by = await connection.scalars(
            select(TurnUsage.understood_by)
            .where(TurnUsage.conversation_id == mine)
            .order_by(TurnUsage.turn)
        )
        return [str(key) for key in texts], str(state), list(read_by)


def _differences(world: JudgeWorld, awb: str, key: str, sample: Sample) -> list[str]:
    """The right action with the wrong details is wrong."""
    gold = sample.gold
    if sample.action == "reattempt":
        day = (MONDAY + timedelta(days=gold["day_offset"])).isoformat()
        booked = world.booked(awb, key)
        if booked is None:
            return ["day", "slot"]
        pairs = (("day", booked[0], day), ("slot", booked[1], gold["slot"]))
        return [name for name, ours, theirs in pairs if ours != theirs]
    if sample.action == "address_update":
        address = world.parcel(awb, key).ndr["address"]
        return [
            name
            for name, theirs in (
                ("line1", gold["line1"]),
                ("landmark", gold["landmark"]),
                ("city", sample.city),
                ("pincode", gold["pincode"]),
            )
            if _plain(address.get(name)) != _plain(theirs)
        ]
    return []


def _plain(text: str | None) -> str:
    """Case, spaces and the punctuation around it do not change an address."""
    return re.sub(r"\s+", " ", re.sub(r"\s*([,/-])\s*", r"\1", text or "")).strip(" ,.").casefold()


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


async def _play_part(url: URL, samples: Sequence[Sample], served: frozenset[str]) -> list[Outcome]:
    fake_tms.app.SERVICEABLE = served
    async with JudgeWorld.running(url, ai_enabled=False) as world:
        return [await play(world, sample) for sample in samples]


def _part(number: int, samples: Sequence[Sample]) -> None:
    mine = samples[number::PROCESSES]
    outcomes = with_database(lambda url: _play_part(url, mine, served_pincodes(samples)))
    path = REPORT.parent / f"part{number}.json"
    path.write_text(json.dumps([asdict(o) for o in outcomes]), "utf-8")


# --- Reporting


def table(outcomes: Sequence[Outcome], key: Callable[[Outcome], str]) -> list[str]:
    groups: dict[str, list[Outcome]] = defaultdict(list)
    for outcome in outcomes:
        groups[key(outcome)].append(outcome)
    return [
        f"  {name:<16}{sum(not o.wrong for o in group):>4} of {len(group):>3}"
        for name, group in sorted(groups.items())
    ]


def report(outcomes: Sequence[Outcome], failures: int) -> None:
    right = sum(not o.wrong for o in outcomes)
    print(f"Local rules only, no model: {right} of {len(outcomes)} conversations right")
    print("By action", *table(outcomes, lambda o: o.action), sep="\n")
    print("By language", *table(outcomes, lambda o: o.language), sep="\n")
    unsafe = Counter(code for o in outcomes for code in o.unsafe)
    print(f"Safety violations: {sum(unsafe.values())} {dict(unsafe) or ''}".rstrip())
    print(f"Slowest turn: {max((o.slowest_ms for o in outcomes), default=0)} ms")
    missed = [o for o in outcomes if o.wrong or o.unsafe]
    for o in missed[:failures]:
        print(f"  {o.number} {o.language} {o.action}: {','.join(o.wrong + o.unsafe)}", end=" | ")
        print(f"did {','.join(o.effects) or 'nothing'} | {o.state} | {' > '.join(o.texts)}")
    if len(missed) > failures:
        print(f"  and {len(missed) - failures} more in {REPORT.relative_to(ROOT).as_posix()}")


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
    parts = in_processes("tools.replay", REPORT.parent, "--samples", str(arguments.samples))
    rows = [row for part in parts for row in json.loads(part.read_text("utf-8"))]
    outcomes = sorted((Outcome(**row) for row in rows), key=lambda o: o.number)
    REPORT.write_text(json.dumps([asdict(o) for o in outcomes], indent=1), "utf-8")
    report(outcomes, arguments.failures)
    # Accuracy is reported, not judged. A broken safety rule fails the run.
    return 1 if any(o.unsafe for o in outcomes) else 0


if __name__ == "__main__":
    sys.exit(main())
