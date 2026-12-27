"""Explicit release-only run. Both modes finish before we describe any misses."""

import argparse
import json
import subprocess
import sys
from pathlib import Path
from typing import Any

from app.config import Settings
from tools.hard_cases import RESERVED, read_cases, verify
from tools.hard_eval import Stored, _play_part, _play_with_ai
from tools.replay import with_database
from tools.score import Result, summary
from tools.tasks import ROOT
from tools.version import about_this_run

FOLDER = ROOT / "private" / "runs" / "eval-reserved"


def freeze() -> dict[str, Any]:
    about = about_this_run()
    dirty = subprocess.check_output(["git", "status", "--porcelain"], cwd=ROOT)
    if dirty or about["revision"] == "unknown" or about["uncommitted_files"]:
        raise SystemExit("NOT RUN: commit the candidate before opening the reserved cases.")
    settings = Settings()
    if not settings.ai_enabled or not (settings.gemini_api_key or settings.groq_api_key):
        raise SystemExit("NOT RUN: paired run needs at least one verified free provider.")
    # Only non-secret fields. Snapshot them before reading either side of the split.
    names = (
        "ai_provider",
        "ai_fallback",
        "gemini_model",
        "groq_model",
        "ai_timeout_seconds",
        "ai_max_concurrent",
        "gemini_max_per_minute",
        "gemini_max_per_day",
        "groq_max_per_minute",
        "groq_max_per_day",
        "free_tier_only",
    )
    return {
        **about,
        "models": {
            **settings.model_dump(mode="json", include=set(names)),
            "gemini": bool(settings.gemini_api_key),
            "groq": bool(settings.groq_api_key),
        },
    }


def reserve(folder: Path, regression: bool, about: dict[str, Any]) -> Path:
    """An interrupted first run also counts as exposure. Never replace it."""
    if regression:
        if not folder.exists():
            raise SystemExit("No prior reserved run here.")
        target = folder / ("regression-" + str(about["at"]).replace(":", ""))
    else:
        target = folder
    try:
        target.mkdir(parents=True, exist_ok=False)
    except FileExistsError:
        raise SystemExit("Already opened. Use --regression to keep the first result.") from None
    (target / "freeze.json").write_text(json.dumps(about, indent=2), "utf-8")
    return target


def check_frozen(about: dict[str, Any]) -> None:
    current = freeze()
    if {**current, "at": about["at"]} != about:
        raise SystemExit("Candidate or model settings changed. Run invalid.")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--regression", action="store_true")
    options = parser.parse_args()
    if not RESERVED.is_file():
        raise SystemExit("NOT RUN: reserved input absent.")
    about = freeze()
    target = reserve(FOLDER, options.regression, about)
    if verify():
        raise SystemExit("Split manifest or case validation failed.")
    cases = read_cases(RESERVED)
    if len(cases) != 50:
        raise SystemExit("Expected 50 reserved cases.")
    rules = with_database(lambda url: _play_part(url, cases))
    (target / "rules.json").write_text(json.dumps([r.store() for r in rules]), "utf-8")
    check_frozen(about)
    stored: Stored = {"first": [], "again": []}

    def keep() -> None:
        temp = target / "partial.tmp"
        temp.write_text(json.dumps(stored), "utf-8")
        temp.replace(target / "ai.json")

    with_database(lambda url: _play_with_ai(url, cases, stored, keep))
    check_frozen(about)
    ai = [Result.load(row) for row in stored["first"]]
    ids = [case.conversation_id for case in cases]
    if any([r.number for r in rows] != ids for rows in (rules, ai)):
        raise SystemExit("Incomplete pair.")
    report: dict[str, Any] = {
        "about": about,
        "status": "regression" if options.regression else "first",
        "total": len(cases),
        "rules": summary(rules),
        "ai": summary(ai),
    }
    (target / "report.json").write_text(json.dumps(report, indent=1), "utf-8")
    for mode in ("rules", "ai"):
        result = report[mode]
        print(
            mode,
            result["right"],
            "of",
            len(cases),
            "right",
            sum(result["zero_tolerance"].values()),
            "violations",
            result["ai"]["turns_read_by_model"],
            "turns read by model",
        )
    return int(any(r.unsafe for r in rules + ai) or not report["ai"]["ai"]["turns_read_by_model"])


if __name__ == "__main__":
    sys.exit(main())
