"""Turn the stored results of the test runs into the public report.

    python -m tools.tasks report

It runs nothing and it invents nothing. It reads what these left in private/runs:

    eval       the 300 private samples, rules only
    eval-dev   the 100 open hard cases, rules only and, with --ai, rules and the free AI
    matrix     T1 to T16 and the extra checks

and writes docs/eval-report.md, results/evaluation.json (the same numbers for a program) and
results/latest.json (what the Tests page shows). A run that is missing is called "Not run".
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

type Json = dict[str, Any]


@dataclass(frozen=True)
class Runs:
    samples: Json | None
    hard: Json | None
    first_rules: Json | None  # before anything was fixed
    first_ai: Json | None
    matrix: Json | None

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
        )


# --- For the Tests page


def latest(runs: Runs) -> Report | None:
    """Rules only beside rules and AI, on the same made-up chats."""
    if runs.hard is None:
        return None
    ai = runs.hard.get("ai")
    return Report.model_validate(
        {
            "generated_at": datetime.fromisoformat(runs.hard["about"]["at"]),
            "revision": runs.hard["about"]["revision"],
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

    matrix = runs.matrix
    return {
        "samples": run(runs.samples, "rules", "silence"),
        "hard_cases": run(runs.hard, "rules", "ai"),
        "hard_cases_first_run": {
            "rules": run(runs.first_rules, "rules"),
            "ai": run(runs.first_ai, "ai"),
        },
        "reserved_cases": {"total": 50, "status": "not_run"},
        "matrix": matrix
        and {
            "started_at": matrix["started_at"],
            "revision": matrix["revision"],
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
        *_matrix(runs.matrix),
        *_how_to_repeat(),
    ]
    return "\n\n".join(parts) + "\n"


def _overview(runs: Runs) -> list[str]:
    rules = runs.hard and runs.hard["rules"]
    ai = runs.hard and runs.hard.get("ai")
    rows = [
        ("300 private samples, rules only", _score(runs.samples and runs.samples["rules"])),
        ("100 open hard cases, rules only", _score(rules)),
        ("100 open hard cases, rules and free AI", _score(ai)),
        ("50 reserved hard cases", f"{NOT_RUN}. They run once, with the frozen version"),
        ("T1 to T16 and extra checks", _rows_score(runs.matrix)),
    ]
    return ["## Overview", _table(("What", "Result"), rows)]


def _score(run: Json | None) -> str:
    if not run:
        return NOT_RUN
    unsafe = sum(run["zero_tolerance"].values())
    return f"{run['right']} of {run['chats']} right, {unsafe} safety violations"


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
        "once and followed by silence. A chat that holds only the word STOP shows no language, "
        "so its answer may be in the language of our first message.",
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


def _hard(runs: Runs) -> list[str]:
    report = runs.hard
    if report is None:
        return ["## The 100 open hard cases", NOT_RUN]
    rules, ai = report["rules"], report.get("ai")
    parts = [
        "## The 100 open hard cases",
        "Made-up chats in 13 groups that go beyond the samples. A separate AI helper wrote them "
        "and their expected results from the public rules, without seeing our code. No native "
        "speaker has checked the Hindi and Tamil ones. The fixes since the first run are general "
        "rules, but they were made after reading the misses. So the later scores are not blind.",
        _before_and_now(runs),
        _facts(report["about"], rules),
        *_groups(rules, ai),
    ]
    if ai:
        parts += _ai_part(ai)
    return parts + _misses(rules, ai)


def _before_and_now(runs: Runs) -> str:
    assert runs.hard is not None  # noqa: S101
    first_ai = runs.first_ai and runs.first_ai.get("ai")
    rows = [
        (
            "First run, before any fix",
            _score(runs.first_rules and runs.first_rules["rules"]),
            _score(first_ai),
        ),
        ("Now", _score(runs.hard["rules"]), _score(runs.hard.get("ai"))),
    ]
    return _table(("", "Rules only", "Rules and free AI"), rows)


def _ai_part(ai: Json) -> list[str]:
    use = ai["ai"]
    rows = [
        (
            name,
            row["requests"],
            row["answers"],
            ", ".join(f"{count} {code}" for code, count in row["errors"].items()) or "none",
            f"{row['input_tokens']:,} in, {row['output_tokens']:,} out",
            f"{row['p50_ms']} / {row['p95_ms']}",
        )
        for name, row in use["providers"].items()
    ]
    header = ("Provider and model", "Requests", "Answers", "Errors", "Tokens", "p50 / p95 ms")
    counted = f"AI results count for {ai['chats']} chats."
    if ai["not_asked"] or ai["not_run"]:
        counted += (
            f" {ai['not_asked']} are left out because no provider could be asked, and "
            f"{ai['not_run']} did not run. The rules alone have {ai['rules_on_the_same_chats']} "
            "right on the same chats."
        )
    return [
        "### What the free AI did",
        "Real requests to the free plans, with masked text. The rules read every message first, "
        "and only what they cannot read goes to Gemini, then to Groq. A failed request is not "
        "repeated, and the first result of a chat is kept.",
        _table(header, rows) if rows else "No message needed a model.",
        f"{counted} Of {use['turns']} messages, {use['turns_read_by_rules']} were read by the "
        "rules.",
    ]


def _matrix(report: Json | None) -> list[str]:
    if report is None:
        return ["## Reliability, T1 to T16", NOT_RUN]
    states = {"passed": "Passed", "failed": "**Failed**", "not_run": NOT_RUN}
    rows = [
        (row["id"], row["title"], row["condition"], states[row["status"]], _numbers(row))
        for row in report["rows"]
    ]
    zero = [
        (
            item["title"],
            NOT_RUN if item["count"] is None else item["count"],
            states[item["status"]],
        )
        for item in report["zero_tolerance"].values()
    ]
    return [
        "## Reliability, T1 to T16",
        f"Run on {_day(report['started_at'])}, version `{report['revision']}`, with a simulated "
        "courier that fails on purpose. The verdict comes from the courier's own log and from "
        "what the customer received. X rows are extra checks, B rows run in a real browser.",
        _table(("", "Test", "Pass condition", "Result", "Measured"), rows),
        "### Zero tolerance",
        _table(("", "Counted", "Result"), zero),
    ]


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
        "python -m tools.tasks matrix                T1 to T16 and extra checks\n"
        "python -m tools.tasks report                this document\n"
        "```",
        "The open hard cases are in `evals/hard_cases.json`. `evals/split.json` holds "
        "fingerprints of all 150, so the reserved ones cannot change unseen.",
    ]


def _facts(about: Json, run: Json) -> str:
    changed = about["uncommitted_app_files"]
    version = f"`{about['revision']}`" + (f" with {changed} changed app files" if changed else "")
    measured, simulated = run["measured_ms"], run["simulated_ms"]
    return _table(
        ("Fact", "Value"),
        [
            ("Run", f"{_day(about['at'])}, version {version}"),
            ("Fingerprint of the app code", f"`{about['app_fingerprint']}`"),
            ("Chats and customer messages", f"{run['chats']} and {run['turns']}"),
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
    found = [f"{n} x {_ZERO[code]}" for code, n in run["zero_tolerance"].items() if n]
    return "; ".join(found) or f"0 in all {len(run['zero_tolerance'])} checks"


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
    page = latest(runs)
    if page is not None:
        paths.append(results / "latest.json")
        _save(paths[2], page.model_dump_json(indent=1))
    return paths


def _save(path: Path, text: str) -> None:
    path.write_text(text + "\n", "utf-8", newline="\n")


def main() -> int:
    argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawTextHelpFormatter
    ).parse_args()
    runs = Runs.read()
    for path in write(runs):
        print(path.relative_to(ROOT).as_posix())
    missing = [name for name in ("samples", "hard", "matrix") if getattr(runs, name) is None]
    if missing:
        print(f"Not run, and shown like that: {', '.join(missing)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
