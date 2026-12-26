"""When a run started and with which code. The same label is used in every result and report.

Read it when a run starts. At the end, a commit or an edit may already have changed the answer.
"""

import hashlib
import subprocess
from datetime import datetime
from typing import Any

from app.clock import IST
from tools.tasks import ROOT

# What decides a result: the app, the tools that score it, the cases and the simulated courier.
FOLDERS = ("app", "tools", "evals", "fake_tms")


def about_this_run() -> dict[str, Any]:
    """The fingerprint changes with any file of the app that decides an answer."""

    def git(*words: str) -> str:
        done = subprocess.run(["git", *words], cwd=ROOT, capture_output=True, text=True)
        return done.stdout.strip()

    digest = hashlib.sha256()
    for path in sorted((ROOT / "app").rglob("*")):
        if path.suffix in (".py", ".yaml") and path.is_file():
            digest.update(path.relative_to(ROOT).as_posix().encode() + path.read_bytes())
    changed = git("status", "--porcelain", "--untracked-files=all", "--", *FOLDERS)
    return {
        "at": datetime.now(IST).isoformat(timespec="seconds"),
        "revision": git("rev-parse", "--short=12", "HEAD") or "unknown",
        "uncommitted_files": len(changed.splitlines()),
        "app_fingerprint": digest.hexdigest()[:16],
    }


def label(about: dict[str, Any]) -> str:
    """For example 3e6356542823 or 3e6356542823-2-uncommitted. No spaces, so the page takes it.

    The first runs counted uncommitted files in app/ only, and their label says so.
    """
    revision = str(about["revision"])
    if "uncommitted_files" in about:
        changed = about["uncommitted_files"]
        return f"{revision}-{changed}-uncommitted" if changed else revision
    if "uncommitted_app_files" in about:
        return f"{revision}-{about['uncommitted_app_files']}-uncommitted-in-app"
    return revision
