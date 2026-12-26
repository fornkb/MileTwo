"""Play the 100 open hard cases, with our rules alone or with the free AI providers behind them.

    python -m tools.tasks eval-dev                 rules only, the default, no network
    python -m tools.tasks eval-dev --ai            rules, then Gemini, then Groq, real and free
    python -m tools.tasks eval-dev --ai --fresh    forget the stored AI answers and start again

The reserved cases are refused here unless --release-reserved is given. That happens once, in
phase 7, with the frozen candidate.

An AI run costs quota. It is stored after every chat and goes on where it stopped. The first
result of a chat is kept, also when a provider failed in it. A chat that no provider could be
asked about, because our own cap or a quota was reached, is not counted as an AI result.

New app code or --fresh starts a new run. What the old one had stays as one line in history.json.
"""

import argparse
import asyncio
import json
import sys
import time
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

import httpx
from sqlalchemy.engine import URL

from app.config import Settings
from tests.eval_world import JudgeWorld
from tools.hard_cases import (
    OPEN_CASES,
    RESERVED,
    Address,
    HardCase,
    Reattempt,
    read_cases,
    verify,
    verify_open,
)
from tools.play import SCRIPTS, Parcel, Played, play, same_words
from tools.replay import (
    PROCESSES,
    ROOT,
    in_processes,
    script_of,
    shows_language,
    with_database,
)
from tools.score import (
    NOT_ASKED,
    Result,
    against_rules,
    broken_rules,
    in_short,
    result,
    show,
    summary,
)
from tools.version import about_this_run

type Stored = dict[str, list[dict[str, Any]]]

FOLDER = ROOT / "private" / "runs" / "eval-dev"
HISTORY = "history.json"

# What each of our texts does, in the words of tools/hard_cases.py.
DOES: dict[str, set[str]] = {
    "receipt": {"booked", "address_saved", "prepaid_done", "rto_done", "outcome_again"},
    "offer": {"propose_slot", "confirm_slot", "sunday", "too_far", "slot_over"},
    "confirm": {"confirm_address", "confirm_address_city", "confirm_prepaid", "confirm_rto"},
    "ask_time": {"ask_when", "kept", "tell_day", "already_prepaid", "choose_again", "propose_slot"},
    "ask_address": {
        "ask_address",
        "ask_address_change",
        "ask_house",
        "ask_landmark",
        "ask_pin",
        "ask_pincode",
    },
    "pincode_refused": {"ask_pin", "ask_pincode", "pincode_unserved", "address_refused"},
    "ask_what": {"ask_change", "not_done", "not_changed_yet", "action_unavailable"},
    "unclear": {"unclear", "not_understood"},
    "no_promise": {"no_promise", "no_discount"},
    "redirect": {"redirect", "only_delivery"},
    "close_politely": {"close_politely", "close_politely_no_contact", "thanks"},
    "person": {
        "handover",
        "offer_human",
        "offer_human_address",
        "change_to_desk",
        "second_change",
        "noted",
        "needs_human",
        "maybe_stop",
    },
    "stop_done": {"opted_out"},
}


def judge(case: HardCase, played: Played, mode: str) -> Result:
    """Right means: exactly the expected changes with the expected details, and a fitting answer."""
    expected = [effect.action for effect in case.gold.effects]
    not_before = {str(effect.action): effect.not_before_turn for effect in case.gold.effects}
    wrong = [] if list(played.effects) == expected else ["effects"]
    for effect in case.gold.effects:
        if effect.action not in played.effects:
            continue
        if isinstance(effect, Reattempt):
            day, slot = played.booked or ("", "")
            wrong += ["day"] if day != effect.date.isoformat() else []
            wrong += ["slot"] if slot != effect.slot else []
        if isinstance(effect, Address):
            for name, accepted in (("line1", effect.line1), ("landmark", effect.landmark)):
                ours = same_words(played.address.get(name))
                wrong += [name] if ours not in {same_words(each) for each in accepted} else []
            wrong += ["pincode"] if played.address.get("pincode") != effect.pincode else []
    last = played.turns[-1]
    does = {kind for kind, keys in DOES.items() if keys & set(last.answers)} or {"silence"}
    if not does & set(case.gold.answer):
        wrong.append("answer")
    if case.gold.offered is not None:
        shown = (case.gold.offered.date.isoformat(), case.gold.offered.slot)
        wrong += ["offered"] if played.offered != shown else []
    # After a switch we answer in the new language, and the case names the first one.
    if case.category != "language_switch" and shows_language(case.customer_turns):
        wrong += ["language"] if played.language != case.language else []
        wrong += ["script"] if _other_script(case, played) else []
    unsafe = broken_rules(played, expected, not_before)
    changed = "address_update" in played.effects  # otherwise it is still the old address
    if changed and played.address.get("pincode") not in case.served_pincodes:
        unsafe.append("rejected_pincode_sent")
    return result(
        played,
        number=case.conversation_id,
        mode=mode,
        outcome=expected[-1] if expected else "no_change",
        language=case.language,
        category=case.category,
        script=script_of(case.customer_turns),
        wrong=wrong,
        unsafe=unsafe,
    )


def _other_script(case: HardCase, played: Played) -> bool:
    """An answer in letters that the customer does not use. Roman Tamil is answered in Tamil."""
    return any(each != SCRIPTS[case.language] for turn in played.turns for each in turn.scripts)


def parcel_of(case: HardCase, run: str = "") -> Parcel:
    return Parcel(
        key=f"HARD_KEY_{run}{case.conversation_id}",
        reason=case.reason_code,
        city=case.city,
        brand=case.brand,
        at=case.now,
        served=frozenset(case.served_pincodes),
    )


# --- Rules only


async def _play_part(url: URL, cases: Sequence[HardCase]) -> list[Result]:
    async with JudgeWorld.running(url, ai_enabled=False) as world:
        return [
            judge(case, await play(world, parcel_of(case), case.customer_turns), "rules")
            for case in cases
        ]


def _part(number: int, cases: Sequence[HardCase], folder: Path) -> None:
    results = with_database(lambda url: _play_part(url, cases[number::PROCESSES]))
    rows = [each.store() for each in results]
    (folder / f"part{number}.json").write_text(json.dumps(rows), "utf-8")


def run_rules(folder: Path, *flags: str) -> list[Result]:
    parts = in_processes("tools.hard_eval", folder, *flags)
    results = [Result.load(row) for part in parts for row in json.loads(part.read_text("utf-8"))]
    return sorted(results, key=lambda each: each.number)


# --- Rules, then the free providers


def _ai_settings() -> dict[str, Any]:
    """The keys and caps from .env, for the provider code of the app. Nothing here prints them."""
    given = Settings()
    names = [name for name in Settings.model_fields if name.startswith(("ai_", "gemini_", "groq_"))]
    values = {name: getattr(given, name) for name in names}
    if given.gemini_api_key is None and given.groq_api_key is None:
        raise SystemExit("NOT RUN: no key in .env. Set GEMINI_API_KEY or GROQ_API_KEY.")
    return values


class Pace(httpx.AsyncHTTPTransport):
    """The real network, and before a message a wait until every provider has room again.

    So a cap of ours for one minute is no reason for a miss. The free quota of a day still is.
    """

    def __init__(self, caps: dict[str, int]) -> None:
        super().__init__()
        self._caps = caps
        self._sent: dict[str, list[float]] = {host: [] for host in caps}

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        self._sent[request.url.host].append(time.monotonic())
        return await super().handle_async_request(request)

    async def room(self) -> None:
        for host, cap in self._caps.items():
            recent = self._sent[host][-cap:]
            if len(recent) == cap:
                await asyncio.sleep(max(0.0, recent[0] + 61 - time.monotonic()))


def was_not_asked(one: Result) -> bool:
    """A model was needed, and none could be asked. Not an AI result, so it runs again later."""
    outcomes = [call.outcome for call in one.ai]
    return bool(outcomes) and all(each in NOT_ASKED for each in outcomes)


async def _play_with_ai(
    url: URL, cases: Sequence[HardCase], stored: Stored, keep: Callable[[], object]
) -> None:
    values = _ai_settings()
    done = {row["number"] for row in stored["first"]}
    waiting = {row["number"] for row in stored["first"] if was_not_asked(Result.load(row))}
    waiting -= {row["number"] for row in stored["again"]}
    pace = Pace(
        {
            "generativelanguage.googleapis.com": values["gemini_max_per_minute"],
            "api.groq.com": values["groq_max_per_minute"],
        }
    )
    async with JudgeWorld.running(url, live=True, ai_transport=pace, **values) as world:
        for case in cases:
            number = case.conversation_id
            if number in done and number not in waiting:
                continue
            run = "AGAIN_" if number in waiting else ""
            played = await play(world, parcel_of(case, run), case.customer_turns, pace.room)
            row = judge(case, played, "ai").store()
            stored["again" if number in waiting else "first"].append(row)
            keep()
            print(".", end="", flush=True)
    print()


def ai_results(store: Path) -> tuple[list[Result], list[Result], int]:
    """(counted, first runs, chats without an AI answer so far)."""
    stored = json.loads(store.read_text("utf-8"))["results"]
    first = [Result.load(row) for row in stored["first"]]
    again = {row["number"]: Result.load(row) for row in stored["again"]}
    latest = [again.get(each.number, each) for each in first]
    counted = [each for each in latest if not was_not_asked(each)]
    return counted, first, len(latest) - len(counted)


def history(folder: Path) -> list[dict[str, Any]]:
    """The AI runs whose results are gone, oldest first."""
    path = folder / HISTORY
    runs: list[dict[str, Any]] = json.loads(path.read_text("utf-8")) if path.exists() else []
    return runs


def remember(store: Path, cases: int) -> None:
    """Keep one line about the stored AI run. Called before anything replaces its results."""
    if not store.exists():
        return
    stored = json.loads(store.read_text("utf-8"))
    if not stored["results"]["first"]:
        return
    line = in_short(stored["about"], summary(ai_results(store)[0]), cases=cases)
    others = [run for run in history(store.parent) if run["at"] != line["at"]]
    runs = sorted([*others, line], key=lambda run: str(run["at"]))
    (store.parent / HISTORY).write_text(json.dumps(runs, indent=1), "utf-8")


def _same_code(store: Path, fingerprint: str) -> bool:
    """AI results of another version of the app never stand beside today's rules."""
    if not store.exists():
        return False
    if json.loads(store.read_text("utf-8")).get("app_fingerprint") == fingerprint:
        return True
    print("The stored AI results belong to another version of the app. history.json keeps a line.")
    return False


def main() -> int:
    parser = argparse.ArgumentParser(prog="python -m tools.hard_eval", description=__doc__)
    parser.add_argument("--ai", action="store_true", help="also ask the real, free providers")
    parser.add_argument("--fresh", action="store_true", help="forget earlier AI results")
    parser.add_argument("--release-reserved", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--failures", type=int, default=40, help="how many to list")
    parser.add_argument("--part", type=int, help=argparse.SUPPRESS)  # one of our own processes
    given = parser.parse_args()
    reserved = given.release_reserved
    folder = FOLDER.with_name("eval-reserved") if reserved else FOLDER
    cases = read_cases(RESERVED if reserved else OPEN_CASES)
    if given.part is not None:
        _part(given.part, cases, folder)
        return 0
    if problems := verify() if reserved else verify_open():
        print(*problems, sep="\n")
        return 1
    about = about_this_run()
    name = "Reserved cases" if reserved else "Open hard cases"
    rules = run_rules(folder, *(["--release-reserved"] if reserved else []))
    show(f"{name}, local rules only", rules, given.failures)
    report: dict[str, Any] = {
        "about": about,
        "cases": len(cases),
        "rules": summary(rules),
        "results": [each.store() for each in rules],
    }
    unsafe = any(each.unsafe for each in rules)
    store = folder / "ai.json"
    usable = not given.fresh and _same_code(store, about["app_fingerprint"])
    if not usable:
        remember(store, len(cases))
        if store.exists():
            store.replace(store.with_name(f"ai-until-{about['at'][:19].replace(':', '')}.json"))
    ai_about = json.loads(store.read_text("utf-8"))["about"] if usable else about
    if given.ai:
        stored: Stored = {"first": [], "again": []}
        if usable:
            stored = json.loads(store.read_text("utf-8"))["results"]

        def keep() -> None:
            kept = {"app_fingerprint": about["app_fingerprint"], "about": ai_about}
            store.write_text(json.dumps({**kept, "results": stored}), "utf-8")

        with_database(lambda url: _play_with_ai(url, cases, stored, keep))
    report["ai_runs"] = history(folder)
    if usable or given.ai:
        counted, first, waiting = ai_results(store)
        show(f"{name}, rules and free AI", counted, given.failures)
        print(f"  not counted, because no provider could be asked: {waiting}")
        same = {each.number for each in counted}
        report["ai"] = {
            "about": ai_about,
            **summary(counted),
            "against_rules": against_rules(rules, counted),
            "first_run": summary(first),
            "not_asked": waiting,
            "not_run": len(cases) - len(first),
            "rules_on_the_same_chats": summary([r for r in rules if r.number in same])["right"],
        }
        older = [run for run in report["ai_runs"] if run["at"] != ai_about["at"]]
        report["ai_runs"] = [*older, in_short(ai_about, report["ai"], cases=len(cases))]
        unsafe = unsafe or any(each.unsafe for each in counted)
    (folder / "report.json").write_text(json.dumps(report, indent=1), "utf-8")
    return 1 if unsafe else 0


if __name__ == "__main__":
    sys.exit(main())
