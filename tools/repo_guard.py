"""Checks that private material cannot reach the public repository or the image.

Findings name a file and a rule. They never print the matched text.
"""

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

MUST_BE_IGNORED = (
    "START_HERE.md",
    "BUILD_REVIEW.md",
    "FREE_TIER.md",
    "AGENTS.md",
    "CLAUDE.md",
    "phase_1.md",
    "phase_2.md",
    "phase_3.md",
    "phase_4.md",
    "phase_5a.md",
    "phase_5b.md",
    "phase_6.md",
    "phase_7.md",
    "references/example.md",
    "private/pilot/example.jsonl",
    "private/design/example.html",
    "private/walkthrough.md",
    "private/submission.md",
    "docs/ui-decisions.md",
    "docs/walkthrough.md",
    "docs/submission.md",
    ".env",
    ".env.production",
    "web/node_modules/example.js",
    "web/dist/index.html",
)
MUST_NOT_BE_IGNORED = (".env.example", ".gitignore", ".dockerignore", "docs/tms-findings.md")

_FORBIDDEN_FILE = re.compile(
    r"(^|/)(START_HERE|BUILD_REVIEW|FREE_TIER|AGENTS|CLAUDE|phase_[^/]*|ui-decisions"
    r"|walkthrough|submission)\.md$"
    r"|(^|/)(references|private|node_modules|\.venv)/"
    r"|(^|/)\.env(?!\.example$)(\.|$)|\.(jsonl|zip|log|pem|key)$"
)
_SECRET_PATTERNS = {
    "private key": re.compile(rb"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    "Google API key": re.compile(rb"AIza[0-9A-Za-z_\-]{35}"),
    "Groq key": re.compile(rb"gsk_[0-9A-Za-z]{40,}"),
    "GitHub token": re.compile(rb"gh[pousr]_[0-9A-Za-z]{36,}|github_pat_[0-9A-Za-z_]{60,}"),
    "bearer token": re.compile(rb"[Bb]earer [0-9A-Za-z_\-.]{24,}"),
    "database URL with password": re.compile(
        rb"postgres(?:ql)?(?:\+psycopg)?://[^\s:/@\"']+:(?!local_only@)[^\s@\"'{<\[]{8,}@"
        rb"(?!(?:db|host|localhost|127\.0\.0\.1|[a-z.\-]*example\.(?:com|test))[:/])"
    ),
}
_SECRET_NAMES = re.compile(r"KEY|SECRET|TOKEN|PASSWORD|DATABASE_URL")


def _git(*arguments: str) -> list[str]:
    result = subprocess.run(
        ["git", *arguments], cwd=ROOT, capture_output=True, text=True, encoding="utf-8"
    )
    return [line for line in result.stdout.split("\0" if "-z" in arguments else "\n") if line]


def candidate_files() -> list[str]:
    """Everything tracked, staged, or that `git add .` would stage now."""
    return sorted(set(_git("ls-files", "-z", "--cached", "--others", "--exclude-standard")))


def local_secrets() -> list[bytes]:
    """Real values from this machine, so an exact copy is caught whatever its format."""
    found: set[str] = set()
    env_file = ROOT / ".env"
    if env_file.is_file():
        for line in env_file.read_text(encoding="utf-8").splitlines():
            name, separator, value = line.partition("=")
            if separator and _SECRET_NAMES.search(name) and len(value.strip()) >= 12:
                found.add(value.strip().strip("'\""))
    for state in (ROOT / "private" / "probe").glob("*-tenant.json"):
        found.add(json.loads(state.read_text(encoding="utf-8"))["key"])
    return [value.encode() for value in found if value]


def scan_bytes(content: bytes, secrets: list[bytes]) -> list[str]:
    findings = [rule for rule, pattern in _SECRET_PATTERNS.items() if pattern.search(content)]
    if any(secret in content for secret in secrets):
        findings.append("a real secret from this machine")
    return findings


def check_repository() -> list[str]:
    problems: list[str] = []
    ignored = set(_git("check-ignore", "--no-index", *MUST_BE_IGNORED, *MUST_NOT_BE_IGNORED))
    problems += [f"{path}: is not ignored" for path in MUST_BE_IGNORED if path not in ignored]
    problems += [f"{path}: must not be ignored" for path in MUST_NOT_BE_IGNORED if path in ignored]

    files = candidate_files()
    secrets = local_secrets()
    for name in files:
        if _FORBIDDEN_FILE.search(name):
            problems.append(f"{name}: private or generated file is tracked or stageable")
        path = ROOT / name
        if path.is_file():
            problems += [f"{name}: {rule}" for rule in scan_bytes(path.read_bytes(), secrets)]
    # Earlier commits matter too: deleting a file does not remove it from history.
    for name in set(_git("log", "--all", "--format=", "--name-only")):
        if _FORBIDDEN_FILE.search(name):
            problems.append(f"{name}: private file exists in git history")
    print(
        f"Checked {len(MUST_BE_IGNORED)} ignore rules and {len(files)} files "
        f"against {len(_SECRET_PATTERNS)} patterns and {len(secrets)} local secrets."
    )
    return problems


def check_image(image: str) -> list[str]:
    listing = subprocess.run(
        ["docker", "run", "--rm", "--network=none", "--entrypoint", "find", image]
        + ["/srv", "-path", "/srv/.venv", "-prune", "-o", "-type", "f", "-print"],
        capture_output=True,
        text=True,
    )
    metadata = subprocess.run(
        ["docker", "image", "inspect", image, "--format", "{{json .Config}}"], capture_output=True
    )
    history = subprocess.run(
        ["docker", "history", "--no-trunc", "--format", "{{.CreatedBy}}", image],
        capture_output=True,
    )
    if listing.returncode or metadata.returncode or history.returncode:
        return [f"{image}: could not inspect the image"]
    files = [line.removeprefix("/srv/") for line in listing.stdout.splitlines()]
    problems = [f"image {name}: private file" for name in files if _FORBIDDEN_FILE.search(name)]
    allowed = ("app/", "web/dist/", "entrypoint.sh", "results/latest.json")
    problems += [f"image {name}: unexpected file" for name in files if not name.startswith(allowed)]
    problems += [
        f"image metadata: {rule}"
        for rule in scan_bytes(metadata.stdout + history.stdout, local_secrets())
    ]
    print(f"Checked {len(files)} application files and the metadata of {image}.")
    return problems


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m tools.repo_guard", description=__doc__)
    parser.add_argument("--image", help="inspect a built image instead of the repository")
    options = parser.parse_args(argv)
    problems = check_image(options.image) if options.image else check_repository()
    for problem in problems:
        print(f"PROBLEM {problem}", file=sys.stderr)
    print("Repository guard: " + ("FAILED" if problems else "ok"))
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
