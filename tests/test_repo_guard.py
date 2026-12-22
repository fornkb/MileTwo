import subprocess
from pathlib import Path

import pytest

from tools import repo_guard

# Assembled here so that this file does not trip the guard itself.
FAKE_GROQ_KEY = "gsk_" + "a1B2" * 12
FAKE_DATABASE_URL = "postgresql://owner:" + "Str0ngPassw0rd" + "@db.real.net/app"


@pytest.fixture
def repository(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    subprocess.run(["git", "init", "--quiet", str(tmp_path)], check=True)
    rules = (repo_guard.ROOT / ".gitignore").read_text(encoding="utf-8")
    (tmp_path / ".gitignore").write_text(rules, encoding="utf-8")
    monkeypatch.setattr(repo_guard, "ROOT", tmp_path)
    return tmp_path


def add_forced(repository: Path, name: str, content: str = "x") -> None:
    path = repository / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    subprocess.run(["git", "add", "--force", name], cwd=repository, check=True)


def test_shipped_ignore_rules_cover_every_private_path(repository: Path) -> None:
    assert repo_guard.check_repository() == []


def test_a_weakened_ignore_file_is_caught(repository: Path) -> None:
    (repository / ".gitignore").write_text("/private/\n", encoding="utf-8")
    problems = repo_guard.check_repository()
    assert "docs/ui-decisions.md: is not ignored" in problems
    assert ".env: is not ignored" in problems


@pytest.mark.parametrize(
    "name", ["phase_3.md", "private/pilot/ndr_events.jsonl", ".env", "docs/ui-decisions.md"]
)
def test_force_added_private_files_are_caught(repository: Path, name: str) -> None:
    add_forced(repository, name)
    assert any(problem.startswith(f"{name}:") for problem in repo_guard.check_repository())


def test_secrets_are_reported_without_being_printed(
    repository: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (repository / ".env").write_text("TMS_API_KEY=my-own-sandbox-value\n", encoding="utf-8")
    add_forced(repository, "app/a.py", f'KEY = "{FAKE_GROQ_KEY}"')
    add_forced(repository, "app/b.py", 'x = "my-own-sandbox-value"')
    add_forced(repository, "app/c.py", f'u = "{FAKE_DATABASE_URL}"')
    assert repo_guard.main([]) == 1
    printed = "".join(capsys.readouterr())
    assert "app/a.py: Groq key" in printed
    assert "app/b.py: a real secret from this machine" in printed
    assert "app/c.py: database URL with password" in printed
    for secret in (FAKE_GROQ_KEY, "my-own-sandbox-value", "Str0ngPassw0rd"):
        assert secret not in printed


def test_private_file_left_in_history_is_caught(repository: Path) -> None:
    git = ["git", "-c", "user.name=t", "-c", "user.email=t@example.test"]
    add_forced(repository, "references/brief.md")
    subprocess.run([*git, "commit", "--quiet", "-m", "one"], cwd=repository, check=True)
    subprocess.run(["git", "rm", "--quiet", "references/brief.md"], cwd=repository, check=True)
    subprocess.run([*git, "commit", "--quiet", "-m", "two"], cwd=repository, check=True)
    assert "references/brief.md: private file exists in git history" in (
        repo_guard.check_repository()
    )


def test_docker_context_excludes_what_git_ignores() -> None:
    """Docker patterns are rooted, so a folder rule must also have its **/ form."""
    docker = (repo_guard.ROOT / ".dockerignore").read_text(encoding="utf-8").splitlines()
    git = (repo_guard.ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()
    for rule in git:
        if rule and not rule.startswith("#") and rule not in {".coverage", ".DS_Store"}:
            assert rule in docker or f"**/{rule}" in docker, rule
