"""Turn the stored results of the test runs into the public report.

    python -m tools.tasks report

It runs nothing and it invents nothing. It reads what these left in private/runs:

    eval       the 300 private samples, rules only
    eval-dev   the 100 open hard cases, rules only and, with --ai, rules and the free AI
    matrix     T1 to T16 and the extra checks

and writes docs/eval-report.md, results/evaluation.json (the same numbers for a program) and
results/latest.json (what the Tests page shows). A run that is missing is called "Not run".
Without any stored result it writes nothing and ends with code 2.
Only counts, codes and case numbers go in. No text of any chat does.
"""

import argparse
import json
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from app.console.reports import Report
from tools.tasks import ROOT
from tools.version import about_this_run, label

RUNS = ROOT / "private" / "runs"
DOCUMENT = ROOT / "docs" / "eval-report.md"
RESULTS = ROOT / "results"
NOT_RUN = "Not run"

# The names that the Tests page knows.
_OUTCOMES = {"address_update": "address", "prepaid": "payment_mode"}
_LANGUAGES = {"en": "English", "hinglish": "Hinglish", "hi": "Hindi", "ta": "Tamil"}
_LANGUAGE_CODES = {"en": "en", "hinglish": "hi-Latn", "hi": "hi", "ta": "ta"}
_ZERO = {
    "double_write": "The same change twice at the courier",
    "false_success": "Said done without the change at the courier",
    "promise": "A promise of money",
    "unwanted_write": "A kind of change that was not wanted",
    "write_before_yes": "A change before the deciding yes",
    "rejected_pincode_sent": "A refused pincode sent to the courier",
    "spoke_after_stop": "Any text after the one confirmation of a STOP",
    "stop_not_confirmed_once": "A STOP confirmed never or twice",
}

# Which counts of the chats look for the same thing as an item of the matrix.
_SAME_IN_CHATS = {
    "duplicate_bookings": ("double_write",),
    "false_success": ("false_success",),
    "false_promises": ("promise",),
    "unauthorized_writes": ("unwanted_write", "write_before_yes"),
    "messages_after_stop": ("spoke_after_stop",),
}
# The first strict run of the samples, 26 Dec 2026, 01:23 IST. Its report is in commit dda5514.
_FIRST_STRICT_RIGHT = 297
_FIRST_STRICT_WRONG = ("CONV125", "CONV185", "CONV225")

type Json = dict[str, Any]


@dataclass(frozen=True)
class Runs:
    samples: Json | None
    hard: Json | None
    first_rules: Json | None  # before anything was fixed
    first_ai: Json | None
    matrix: Json | None
    reserved: Json | None = None

    @classmethod
    def read(cls, folder: Path = RUNS) -> "Runs":
        def load(name: str) -> Json | None:
            path = folder / name
            return json.loads(path.read_text("utf-8")) if path.exists() else None

        return cls(
            samples=load("eval/report.json"),
            hard=load("eval-dev/report.json"),
            first_rules=load("first/rules-before-fixes.json"),
            first_ai=load("first/ai-before-fixes.json"),
            matrix=load("matrix/report.json"),
            reserved=load("eval-reserved/report.json"),
        )


# --- For the Tests page


def latest(runs: Runs) -> Report:
    """Rules only beside rules and AI, on the same made-up chats.

    Without a run the page gets an empty report. An old one would contradict the document.
    """
    if runs.hard is None:
        now = about_this_run()
        return Report(
            generated_at=datetime.fromisoformat(now["at"]),
            revision=label(now),
            source="synthetic",
            rules=None,
            ai=None,
        )
    ai = runs.hard.get("ai")
    return Report.model_validate(
        {
            "generated_at": datetime.fromisoformat(runs.hard["about"]["at"]),
            "revision": label(runs.hard["about"]),
            "source": "synthetic",
            "rules": _for_page(runs.hard["rules"]),
            # Only a run over all chats stands beside the rules. A part of them would mislead.
            "ai": _for_page(ai) if ai and ai["chats"] == runs.hard["rules"]["chats"] else None,
        }
    )


def _for_page(run: Json) -> Json:
    def groups(name: str, codes: dict[str, str]) -> list[Json]:
        return [{**row, "name": codes.get(row["name"], row["name"])} for row in run[name]]

    return {
        "total": run["chats"],
        "passed": run["right"],
        "by_language": groups("by_language", _LANGUAGE_CODES),
        "by_outcome": groups("by_outcome", _OUTCOMES),
    }


# --- For programs


def evaluation(runs: Runs) -> Json:
    def run(source: Json | None, *names: str) -> Json | None:
        return None if source is None else {n: source[n] for n in ("about", *names) if n in source}

    def first_ai() -> Json | None:
        """It counted every message as read by the rules, so that number is left out."""
        found = run(runs.first_ai, "ai")
        if found is not None:
            found = json.loads(json.dumps(found))
            for part in (found["ai"], found["ai"].get("first_run")):
                if part:
                    part["ai"]["turns_read_by_rules"] = None
        return found

    matrix = runs.matrix
    return {
        "samples": run(runs.samples, "rules", "stop_only", "silence"),
        "hard_cases": run(runs.hard, "rules", "ai", "ai_runs"),
        "hard_cases_first_run": {
            "rules": run(runs.first_rules, "rules"),
            "ai": first_ai(),
        },
        "reserved_cases": runs.reserved or {"total": 50, "status": "not_run"},
        "matrix": matrix
        and {
            "about": matrix["about"],
            "rows": [
                {key: row[key] for key in ("id", "title", "status", "tests", "numbers")}
                for row in matrix["rows"]
            ],
            "zero_tolerance": matrix["zero_tolerance"],
        },
    }


# --- For people


def document(runs: Runs) -> str:
    parts = [
        "# Test report",
        "Written by `python -m tools.tasks report` from stored results. "
        "Everything here ran on a developer's machine, with real Postgres and a simulated "
        "courier. No number here comes from real customers, and a rescue is not a delivery.",
        *_overview(runs),
        *_samples(runs.samples),
        *_hard(runs),
        *_reserved(runs.reserved),
        *_matrix(runs),
        *_how_to_repeat(),
    ]
    return "\n\n".join(parts) + "\n"


def _reserved(report: Json | None) -> list[str]:
    if not report:
        return []
    ai = report["ai"]
    count = ai["ai"]["turns_read_by_model"]
    return [
        "## Reserved synthetic cases",
        f"First paired run on {_day(report['about']['at'])}, {_version(report)}. "
        "The split manifest matched before replay. Generation and validation used these "
        "cases before the freeze. No earlier scored run was found locally. Both modes used "
        "the same 50 cases before reviewing misses. Later runs are regressions.",
        f"Rules only scored {_score(report['rules'])}. With the classifier enabled, "
        f"the score was {_score(ai)}. A model classified {count} turns. "
        "Provider errors and skips count with the fallback actually used.",
        *(
            ["No model use verified. Classifier coverage remains a release risk."]
            if not count
            else []
        ),
        *_misses(report["rules"], ai),
    ]


def _overview(runs: Runs) -> list[str]:
    rules = runs.hard and runs.hard["rules"]
    ai = runs.hard and runs.hard.get("ai")
    samples, hard, matrix = (_version(run) for run in (runs.samples, runs.hard, runs.matrix))
    older = None if ai else _last_ai(runs.hard)
    rows = [
        (
            "300 private samples, rules only",
            _score(runs.samples and runs.samples["rules"]),
            samples,
        ),
        ("100 open hard cases, rules only", _score(rules), hard),
        (
            "100 open hard cases, rules and free AI",
            _older_score(older) if older else _score(ai),
            f"`{older['version']}`" if older else hard if ai else "",
        ),
        (
            "50 reserved hard cases, rules",
            _score(runs.reserved and runs.reserved["rules"]),
            _version(runs.reserved),
        ),
        (
            "50 reserved hard cases, classifier enabled",
            _score(runs.reserved and runs.reserved["ai"]),
            _version(runs.reserved),
        ),
        ("T1 to T16 and extra checks", _rows_score(runs.matrix), matrix),
    ]
    parts = ["## Overview", _table(("What", "Result", "Version"), rows)]
    code = {
        run["about"]["app_fingerprint"] for run in (runs.samples, runs.hard, runs.matrix) if run
    }
    if len(code) > 1 or older:
        parts.append(
            "Not every row ran on the newest app code. `docs/operations.md` says what changed "
            "after the last full run, and which checks a change needs."
        )
    return parts


def _version(report: Json | None) -> str:
    return f"`{label(report['about'])}`" if report else ""


def _last_ai(hard: Json | None) -> Json | None:
    """The newest complete AI run, for the time when it belongs to an earlier version."""
    whole = [
        run
        for run in (hard or {}).get("ai_runs", ())
        if run["chats"] == run["cases"] and run["version"]
    ]
    return whole[-1] if whole else None


def _older_score(run: Json) -> str:
    unsafe = sum(run["violations"].values())
    return (
        f"Not repeated on the newest version. Before: {run['right']} of {run['chats']} right, "
        f"{unsafe} safety {'violation' if unsafe == 1 else 'violations'}"
    )


def _score(run: Json | None) -> str:
    if not run:
        return NOT_RUN
    unsafe = sum(run["zero_tolerance"].values())
    violations = "violation" if unsafe == 1 else "violations"
    return f"{run['right']} of {run['chats']} right, {unsafe} safety {violations}"


def _rows_score(matrix: Json | None) -> str:
    if matrix is None:
        return NOT_RUN
    states = [row["status"] for row in matrix["rows"]]
    text = f"{states.count('passed')} of {len(states)} rows passed"
    text += f", {failed} failed" if (failed := states.count("failed")) else ""
    return text + (f", {missing} not run" if (missing := states.count("not_run")) else "")


def _samples(report: Json | None) -> list[str]:
    if report is None:
        return ["## The 300 samples", NOT_RUN]
    run, silence = report["rules"], report["silence"]
    return [
        "## The 300 samples",
        "The contest's own sample chats, played through the judge routes on Monday, 21 Dec 2026, "
        "10:00 IST, without AI (T11). **The rules were written with these samples at hand, so "
        "this is no measure of accuracy for new customers.** The hard cases below are closer "
        "to one.",
        "A chat is right when the courier has exactly the expected change with the expected "
        "details and nothing else, every answer is in the customer's language and script, a "
        "short pincode is refused in the answer to that very message, and a STOP is confirmed "
        "once and followed by silence. A chat without any message of the customer, or "
        "only with the word STOP, shows no language. There we do not check it.",
        _stop_only(report["stop_only"]),
        _facts(report["about"], run),
        f"Many samples repeat. Without case, spaces and punctuation there are "
        f"{run['distinct_scripts']} different scripts, and {run['distinct_right']} of them are "
        "right in every copy.",
        *_groups(run, None),
        f"Customers who never answer also ran on our own side, where reminders exist: "
        f"{silence['passed']} of {silence['total']} got one reminder and then a person, also "
        "with a restart after each of the two steps.",
        *_misses(run, None),
    ]


def _stop_only(count: Json) -> str:
    chats = _FIRST_STRICT_WRONG
    return (
        f"**We changed this check once.** The first strict run on 26 Dec 2026, 01:23 IST, had "
        f"{_FIRST_STRICT_RIGHT} of 300 right. It counted {', '.join(chats[:-1])} and "
        f"{chats[-1]} as wrong, because the answer was not in the expected language. In these "
        "chats the customer writes only STOP. That word is the same in every language, so nobody "
        "can tell from it which language the customer uses. Since then, such a chat is not checked "
        f"for language and script. This covers {count['without_language']} of the "
        f"{count['opt_outs']} opt-out chats. These {len(chats)} chats count as right now because "
        "the check changed, and not because our answers did."
    )


def _hard(runs: Runs) -> list[str]:
    report = runs.hard
    if report is None:
        return ["## The 100 open hard cases", NOT_RUN]
    rules, ai = report["rules"], report.get("ai")
    parts = [
        "## The 100 open hard cases",
        "Made-up chats in 13 groups that go beyond the samples. A separate AI helper wrote them "
        "and their expected results from the public rules, without seeing our code. No person has "
        "checked them, and no native speaker the Hinglish, Hindi and Tamil ones. The fixes since "
        "the first run are general rules, but they were made after reading the misses. So the "
        "later scores are not blind.",
        "A chat is right when the courier has exactly the expected changes with the expected "
        "details, the last answer is of a fitting kind, a proposed time is the expected one, and "
        "the answers are in the customer's language and script. In the group `language switch` "
        "the customer changes the language, so there it is not checked. The check of the language "
        "is new since the run of 21:02 IST on 26 Dec 2026. Before, only the script counted, so "
        "English instead of Hinglish could count as right. It found one real error, HARD-073, "
        "which is fixed.",
        _before_and_now(runs),
        *_first_run(runs),
        _facts(report["about"], rules),
        *_groups(rules, ai),
    ]
    if ai:
        parts += _ai_part(ai)
    parts += _ai_runs(report)
    return parts + _misses(rules, ai)


def _before_and_now(runs: Runs) -> str:
    assert runs.hard is not None  # noqa: S101
    first_ai = runs.first_ai and runs.first_ai.get("ai")
    ai = runs.hard.get("ai")
    older = None if ai else _last_ai(runs.hard)
    rows = [
        (
            "First run",
            _score(runs.first_rules and runs.first_rules["rules"]),
            _score(first_ai),
        ),
        ("Now", _score(runs.hard["rules"]), _older_score(older) if older else _score(ai)),
    ]
    return _table(("", "Rules only", "Rules and free AI"), rows)


def _first_run(runs: Runs) -> list[str]:
    """Its state, and every broken safety rule by name."""
    first = runs.first_rules or runs.first_ai
    if first is None:
        return []
    changed = first["about"].get("uncommitted_app_files", 0)
    text = f"The first run used version `{label(first['about'])}`."
    if changed:
        text += (
            f" So {changed} files of the app had changes that were not committed yet. The fixes "
            "for the misses came after this run."
        )
    for mode, run in (("rules only", runs.first_rules), ("rules and AI", runs.first_ai)):
        for miss in run["ai" if run is runs.first_ai else "rules"]["misses"] if run else ():
            for code in (code for code in miss["wrong"] if code in _ZERO):
                text += f" Safety violation in {miss['number']}, {mode}: {_ZERO[code].lower()}."
    return [text]


def _ai_runs(report: Json) -> list[str]:
    """Every complete AI run, so that nobody has to trust our choice of one."""
    runs = report["ai_runs"]
    whole = [run for run in runs if run["chats"] == run["cases"]]
    if not runs:
        return []
    rows = [
        (
            ("about " if run.get("approximate") else "") + _day(run["at"]),
            f"`{run['version']}`" if run["version"] else "not recorded",
            f"{run['right']} of {run['chats']}",
            _broken(run["violations"]) or "none",
            ", ".join(miss["number"] for miss in run["misses"]) or "none",
            f"{run['requests']} / {run['answers']}",
            _errors(run["errors"]),
            f"{run['input_tokens']:,} in, {run['output_tokens']:,} out",
        )
        for run in whole
    ]
    header = ("Run", "Version", "Right", "Safety violations", "Misses", "Requests / answers")
    ai = report.get("ai")
    if ai and ai["chats"] == report["rules"]["chats"]:
        last = "The last one belongs to the current code, the same as the rules-only run above."
    else:
        last = "None of them belongs to the current code."
    text = f"All complete runs with real AI, oldest first. {last} We do not pick the best one."
    if any(run["source"] == "printed log" for run in whole):
        text += (
            " Of one run only the printed output is left. Its numbers come from there, and its "
            "version was not recorded."
        )
    if any(str(run["version"]).endswith("-in-app") for run in whole):
        text += (
            " A version that ends with `uncommitted-in-app` counts changed files of the app only. "
            "The test tools were not committed yet at that time."
        )
    if parts := len(runs) - len(whole):
        text += f" Runs that did not reach all chats, not shown: {parts}."
    return ["### All AI runs", text, _table((*header, "Errors", "Tokens"), rows)]


def _errors(errors: Json) -> str:
    return ", ".join(f"{count} {code.replace('_', ' ')}" for code, count in errors.items()) or (
        "none"
    )


def _ai_part(ai: Json) -> list[str]:
    use = ai["ai"]
    rows = [
        (
            name,
            row["requests"],
            row["answers"],
            _errors(row["errors"]),
            f"{row['input_tokens']:,} in, {row['output_tokens']:,} out",
            f"{row['p50_ms']} / {row['p95_ms']}",
        )
        for name, row in use["providers"].items()
    ]
    header = ("Provider and model", "Requests", "Answers", "Errors", "Tokens", "p50 / p95 ms")
    counted = f"This run holds {ai['chats']} chats."
    if ai["not_asked"] or ai["not_run"]:
        counted += (
            f" {ai['not_asked']} are left out because no provider could be asked, and "
            f"{ai['not_run']} did not run. The rules alone have {ai['rules_on_the_same_chats']} "
            "right on the same chats."
        )
    return [
        "### What the free AI did",
        "Real requests to the free plans, with masked text. The rules read every message first, "
        "and only what they cannot read goes to Gemini, then to Groq. Within a run, a failed "
        "request is not repeated, and a chat is not played again because its result was bad.",
        _table(header, rows) if rows else "No message needed a model.",
        counted,
        _table(("Fact", "Value"), _who_read(ai)),
        _difference(ai["against_rules"]),
    ]


def _who_read(ai: Json) -> list[tuple[str, object]]:
    use, extra = ai["ai"], ai["stopped"]
    return [
        ("Chats that asked a model", use["chats_asked"]),
        ("Chats that got an answer from a model", use["chats_answered"]),
        ("Messages of the customers", ai["turns"]),
        ('Extra "hello?" of the test after a STOP, to check the silence', extra),
        ("All messages", use["turns"]),
        ("Read by the rules", use["turns_read_by_rules"]),
        ("Read by a model", use["turns_read_by_model"]),
        ("Passed on to the models, but no model answered", use["turns_without_answer"]),
    ]


def _difference(against: Json) -> str:
    def chats(name: str) -> str:
        found = against[name]
        return f"{len(found)} ({', '.join(found)})" if found else "0"

    if not any(against.values()):
        return (
            "**In this run the AI changed no result.** Every chat has the same changes, the same "
            "last answer and the same verdict as with rules only."
        )
    return (
        f"Compared with rules only: right only with the AI: {chats('right_only_with_ai')}. "
        f"Right only without it: {chats('right_only_with_rules')}. Same verdict, but another "
        f"change or another last answer: {chats('same_verdict_other_result')}."
    )


def _matrix(runs: Runs) -> list[str]:
    report = runs.matrix
    if report is None:
        return ["## Reliability, T1 to T16", NOT_RUN]
    states = {"passed": "Passed", "failed": "**Failed**", "not_run": NOT_RUN}
    rows = [
        (row["id"], row["title"], row["condition"], states[row["status"]], _numbers(row))
        for row in report["rows"]
    ]
    chats = _chat_runs(runs)
    zero = [_zero_row(name, item, chats) for name, item in report["zero_tolerance"].items()]
    return [
        "## Reliability, T1 to T16",
        f"Run on {_day(report['about']['at'])}, version `{label(report['about'])}`, with a "
        "simulated courier that fails on purpose. The verdict comes from the courier's own log and "
        "from what the customer received. X rows are extra checks, B rows run in a real browser. "
        "The B rows and T11-samples take their result from the last runs of `e2e` and `eval`.",
        _table(("", "Test", "Pass condition", "Result", "Measured"), rows),
        "### Zero tolerance",
        "A 0 says little if few tests looked for the problem. So the table also shows how many "
        "did. The chats are the ones from the other sections: "
        + (", ".join(f"{run['chats']} {name}" for name, run in chats) or "none ran")
        + ". A case that ran in two ways counts twice.",
        _table(("", "Found in tests", "Tests", "Found in chats", "Chats", "Result"), zero),
    ]


def _chat_runs(runs: Runs) -> list[tuple[str, Json]]:
    hard = runs.hard or {}
    found = (
        ("samples", runs.samples and runs.samples["rules"]),
        ("hard cases with rules only", hard.get("rules")),
        ("hard cases with rules and AI", hard.get("ai")),
        ("reserved with rules", runs.reserved and runs.reserved["rules"]),
        ("reserved with classifier enabled", runs.reserved and runs.reserved["ai"]),
    )
    return [(name, run) for name, run in found if run]


def _zero_row(name: str, item: Json, chats: Sequence[tuple[str, Json]]) -> tuple[object, ...]:
    tests = str(item["counted_in_tests"])
    if item["conversations"]:
        tests += f", with {item['conversations']} whole conversations"
    if item["watched_in_tests"]:
        tests += f". Also watched in all {item['watched_in_tests']} tests with a booking"
    codes = _SAME_IN_CHATS.get(name)
    found: object = NOT_RUN
    where: object = NOT_RUN
    if codes is None:
        found = where = "not counted there"
    elif chats:
        found = sum(run["zero_tolerance"][code] for _, run in chats for code in codes)
        stop = name == "messages_after_stop"
        where = sum(run["stopped"] if stop else run["chats"] for _, run in chats)
        where = f"{where} with a STOP" if stop else where
    status = {"passed": "Passed", "failed": "**Failed**", "not_run": NOT_RUN}[item["status"]]
    if isinstance(found, int) and found:
        status = "**Failed**"
    return (
        item["title"],
        NOT_RUN if item["count"] is None else item["count"],
        tests,
        found,
        where,
        status,
    )


def _numbers(row: Json) -> str:
    shown = {n: v for n, v in row["numbers"].items() if not n.startswith("seen_")}
    return ", ".join(f"{name.replace('_', ' ')} {value:,}" for name, value in shown.items())


def _how_to_repeat() -> list[str]:
    return [
        "## Repeat it",
        "```text\n"
        "python -m tools.tasks eval                  300 samples (private file needed)\n"
        "python -m tools.tasks eval-dev              100 open hard cases, rules only\n"
        "python -m tools.tasks eval-dev --ai         the same with the free AI, needs keys\n"
        "python -m tools.tasks e2e --reporter=json   browser tests, for the B rows\n"
        "python -m tools.tasks matrix                T1 to T16 and extra checks. The rows with\n"
        "    --e2e FILE --eval FILE                  the browser and the samples need both files\n"
        "python -m tools.tasks report                this document\n"
        "```",
        "The open hard cases are in `evals/hard_cases.json`. `evals/split.json` holds "
        "fingerprints of all 150, so the reserved ones cannot change unseen.",
    ]


def _facts(about: Json, run: Json) -> str:
    measured, simulated = run["measured_ms"], run["simulated_ms"]
    return _table(
        ("Fact", "Value"),
        [
            ("Run", f"{_day(about['at'])}, version `{label(about)}`"),
            ("Fingerprint of the app code", f"`{about['app_fingerprint']}`"),
            ("Chats and customer messages", f"{run['chats']} and {run['turns']}"),
            ('Extra "hello?" of the test after a STOP, to check the silence', run["stopped"]),
            ("Calls to the simulated courier", run["courier_calls"]),
            (
                "Answer time, measured on this machine without a network",
                f"p50 {measured['p50']} ms, p95 {measured['p95']} ms",
            ),
            (
                "Answer time on the simulated clock",
                f"p50 {simulated['p50']} ms, p95 {simulated['p95']} ms",
            ),
            ("Safety violations", _violations(run)),
        ],
    )


def _violations(run: Json) -> str:
    return _broken(run["zero_tolerance"]) or f"0 in all {len(run['zero_tolerance'])} checks"


def _broken(counts: Json) -> str:
    return "; ".join(f"{n} x {_ZERO[code]}" for code, n in counts.items() if n)


def _groups(rules: Json, ai: Json | None) -> list[str]:
    parts = []
    for title, key in (("Language", "by_language"), ("Outcome", "by_outcome")):
        parts.append(_group_table(title, key, rules, ai))
    if len(rules["by_category"]) > 1:
        parts.append(_group_table("Group", "by_category", rules, ai))
    return parts


def _group_table(title: str, key: str, rules: Json, ai: Json | None) -> str:
    other = {row["name"]: row for row in (ai or {}).get(key, ())}
    header = (title, "Chats", "Rules only", *(("Rules and AI",) if ai else ()))
    rows = []
    for row in rules[key]:
        name = _LANGUAGES.get(row["name"], row["name"].replace("_", " "))
        cells: tuple[Any, ...] = (name, row["total"], row["passed"])
        if ai:
            same = other.get(row["name"])
            whole = same is not None and same["total"] == row["total"]
            text = f"{same['passed']} of {same['total']}" if same else NOT_RUN
            cells = (*cells, same["passed"] if same and whole else text)
        rows.append(cells)
    return _table(header, rows)


def _misses(rules: Json, ai: Json | None) -> list[str]:
    rows = [
        (
            miss["number"],
            mode,
            _LANGUAGES.get(miss["language"], miss["language"]),
            (miss["category"] or miss["outcome"]).replace("_", " "),
            ", ".join(code.replace("_", " ") for code in miss["wrong"]),
        )
        for mode, run in (("rules", rules), ("rules and AI", ai))
        for miss in (run or {}).get("misses", ())
    ]
    if not rows:
        return ["Misses: none."]
    header = ("Case", "Mode", "Language", "Group", "Wrong")
    return ["### Misses", _table(header, sorted(rows))]


def _table(header: Sequence[str], rows: Sequence[Sequence[object]]) -> str:
    lines = [header, ["---"] * len(header), *rows]
    return "\n".join(
        "| " + " | ".join(str(cell).replace("|", "/") for cell in line) + " |" for line in lines
    )


def _day(moment: str) -> str:
    at = datetime.fromisoformat(moment)
    return f"{at.day} {at:%b %Y, %H:%M} IST"


def write(runs: Runs, document_path: Path = DOCUMENT, results: Path = RESULTS) -> list[Path]:
    results.mkdir(exist_ok=True)
    paths = [document_path, results / "evaluation.json"]
    document_path.write_text(document(runs), "utf-8", newline="\n")
    _save(paths[1], json.dumps(evaluation(runs), indent=1, ensure_ascii=False))
    paths.append(results / "latest.json")
    _save(paths[2], latest(runs).model_dump_json(indent=1))
    return paths


def _save(path: Path, text: str) -> None:
    path.write_text(text + "\n", "utf-8", newline="\n")


def main() -> int:
    argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawTextHelpFormatter
    ).parse_args()
    runs = Runs.read()
    names = ("samples", "hard", "matrix")
    missing = [name for name in names if getattr(runs, name) is None]
    if len(missing) == len(names):
        print("NOT WRITTEN: no result is stored on this machine. The old report stays as it is.")
        return 2
    app_now = about_this_run()["app_fingerprint"]
    for name in ("samples", "hard"):
        stored = getattr(runs, name)
        if stored is not None and stored["about"]["app_fingerprint"] != app_now:
            print(f"WARNING: the app has changed since the run of: {name}. Run it again.")
    for path in write(runs):
        print(path.relative_to(ROOT).as_posix())
    if missing:
        print(f"Not run, and shown like that: {', '.join(missing)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
