"""Release controls with no access to the actual reserved cases."""

import json
from pathlib import Path

import httpx
import pytest

from tools import holdout, release, smoke


def test_reserved_result_survives_repeats_and_interruption(tmp_path: Path) -> None:
    folder = tmp_path / "reserved"
    about = {"at": "2026-12-27T14:00:00+05:30"}
    with pytest.raises(SystemExit, match="No prior"):
        holdout.reserve(folder, True, about)
    first = holdout.reserve(folder, False, about)
    with pytest.raises(SystemExit, match="Already opened"):
        holdout.reserve(folder, False, about)
    later = holdout.reserve(folder, True, {**about, "at": "later"})
    assert later.parent == first
    assert json.loads((first / "freeze.json").read_text("utf-8")) == about


def test_reject_changed_model(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(holdout, "freeze", lambda: {"models": {"groq": False}})
    with pytest.raises(SystemExit, match="changed"):
        holdout.check_frozen({"at": "now", "models": {"groq": True}})


def test_release_never_opens_holdout_or_publishes(tmp_path: Path) -> None:
    commands = release.steps(tmp_path, False)
    assert all(
        flag not in cmd
        for cmd in commands
        for flag in ("eval-holdout", "--ai", "--allow-sandbox-writes", "push", "deploy", "report")
    )
    assert any("matrix" in cmd and "--e2e" in cmd and "--eval" in cmd for cmd in commands)


@pytest.mark.parametrize("failure", ["stale", "unsafe", "missing", "no_model"])
def test_incomplete_gate_fails_closed(tmp_path: Path, failure: str) -> None:
    for name, size in (("eval", 300), ("eval-dev", 100), ("matrix", 0)):
        path = tmp_path / name
        path.mkdir()
        rules = {"chats": size, "zero_tolerance": {"double_write": int(failure == "unsafe")}}
        data = {
            "about": {"revision": "old" if failure == "stale" else "new", "uncommitted_files": 0},
            "rules": rules,
            "ai": {**rules, "ai": {"turns_read_by_model": failure != "no_model"}},
            "rows": [{"id": "T1", "status": "not_run" if failure == "missing" else "passed"}],
        }
        (path / "report.json").write_text(json.dumps(data), "utf-8")
    with pytest.raises(SystemExit):
        release.verify_results("new", True, tmp_path)


def test_cold_proxy_failure_is_a_failed_probe() -> None:
    report = smoke.Report()
    with httpx.Client(
        base_url="https://local.invalid",
        transport=httpx.MockTransport(lambda _: httpx.Response(502, text="wait")),
    ) as c:
        smoke.public_checks(c, report)
    assert report.failed
