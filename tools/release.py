"""Local release gate. Never publishes, deploys, opens the holdout or calls the real TMS."""

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

from tools.tasks import PYTHON, ROOT, _test_database
from tools.version import about_this_run

RUNS = ROOT / "private" / "runs"


def steps(folder: Path, ai: bool) -> list[list[str]]:
    task = [PYTHON, "-m", "tools.tasks"]
    # The matrix runs every faults node, including all four T1 parts, with measurements.
    # Run it once with fresh evidence from this browser and sample run.
    return [
        ["uv", "lock", "--check"],
        [*task, "check"],
        [*task, "build"],
        [*task, "smoke"],
        [*task, "test"],
        [*task, "smoke-desk", "--fake"],
        [*task, "leak-test"],
        [*task, "eval"],
        [*task, "eval-dev", *(["--ai", "--fresh"] if ai else ["--fresh"])],
        [*task, "e2e", "--reporter=json"],
        [
            *task,
            "matrix",
            "--e2e",
            str(folder / "browser.json"),
            "--eval",
            str(RUNS / "eval" / "report.json"),
        ],
    ]


def verify_results(revision: str, ai: bool, runs: Path = RUNS) -> None:
    def read(name: str) -> dict[str, Any]:
        result: dict[str, Any] = json.loads((runs / name / "report.json").read_text("utf-8"))
        return result

    for name, size in (("eval", 300), ("eval-dev", 100), ("matrix", 0)):
        data = read(name)
        about = data["about"]
        if (
            not isinstance(about, dict)
            or about["revision"] != revision
            or about["uncommitted_files"]
        ):
            raise SystemExit(f"{name}: wrong revision")
        if name == "matrix":
            from tools.matrix import ROWS

            rows = data["rows"]
            if {row["id"] for row in rows} != {row.id for row in ROWS}:
                raise SystemExit("matrix: missing rows")
            if not isinstance(rows, list) or not rows or any(r["status"] != "passed" for r in rows):
                raise SystemExit("matrix: failed or missing evidence")
            continue
        for mode in ["rules", "ai"] if ai and name == "eval-dev" else ["rules"]:
            run = data[mode]
            if (
                not isinstance(run, dict)
                or run["chats"] != size
                or any(run["zero_tolerance"].values())
            ):
                raise SystemExit(f"{name} {mode}: incomplete or unsafe")
            if mode == "ai" and not run["ai"]["turns_read_by_model"]:
                raise SystemExit("No model turn verified")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ai", action="store_true", help="allow free providers for open cases")
    ai = parser.parse_args().ai
    about = about_this_run()
    if about["revision"] == "unknown" or subprocess.check_output(
        ["git", "status", "--porcelain"], cwd=ROOT
    ):
        raise SystemExit("Commit the candidate first.")
    folder = RUNS / "release" / about["at"].replace(":", "")
    folder.mkdir(parents=True)
    print(folder.relative_to(ROOT), about["revision"], flush=True)
    env = {
        **os.environ,
        **_test_database(),
        "PYTHONUTF8": "1",
        "PLAYWRIGHT_JSON_OUTPUT_FILE": str(folder / "browser.json"),
    }
    codes = {}
    for command in steps(folder, ai):
        name = command[3] if command[0] == PYTHON else "lock"
        path = folder / f"{name}.log"
        print(name, flush=True)
        with path.open("wb") as log:
            done = subprocess.run(command, cwd=ROOT, env=env, stdout=log, stderr=log)
        codes[name] = done.returncode
        (folder / "checks.json").write_text(json.dumps({"about": about, "codes": codes}), "utf-8")
        if done.returncode:
            print(f"FAILED {name}, see {path.relative_to(ROOT)}")
            return done.returncode
    verify_results(about["revision"], ai)
    print("Local gates passed. Holdout, report, history scan and live checks are separate.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
