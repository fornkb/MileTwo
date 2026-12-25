"""Platform-neutral task runner. Usage: python -m tools.tasks <target> [extra arguments]

Standard library only, because `setup` runs before the virtual environment exists.
"""

import os
import shutil
import subprocess
import sys
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WEB = ROOT / "web"
_VENV_PYTHON = ROOT / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
PYTHON = str(_VENV_PYTHON) if _VENV_PYTHON.exists() else sys.executable

LOCAL_DATABASE_URL = "postgresql://recovery:local_only@127.0.0.1:55432/recovery"
LOCAL_TEST_DATABASE_URL = "postgresql://recovery_test:local_only@127.0.0.1:55433/postgres"

TEST_PROCESSES = 8

Command = tuple[str, ...]


def _resolve(command: Command) -> list[str]:
    """Windows needs the full name of npm.cmd, which shutil.which finds."""
    program = shutil.which(command[0])
    if program is None:
        raise SystemExit(f"{command[0]} is not installed or not on PATH. See README, Setup.")
    return [program, *command[1:]]


def run(*command: str, cwd: Path = ROOT, env: dict[str, str] | None = None) -> None:
    print(f"$ {' '.join(command)}", flush=True)
    result = subprocess.run(_resolve(command), cwd=cwd, env={**os.environ, **(env or {})})
    if result.returncode != 0:
        raise SystemExit(result.returncode)


def run_together(*commands: tuple[Path, Command], env: dict[str, str] | None = None) -> None:
    """Run independent checks at once and print each result whole."""

    def capture(job: tuple[Path, Command]) -> tuple[Command, subprocess.CompletedProcess[str]]:
        cwd, command = job
        result = subprocess.run(
            _resolve(command),
            cwd=cwd,
            env={**os.environ, **(env or {})},
            text=True,
            encoding="utf-8",
            errors="replace",
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
        )
        return command, result

    with ThreadPoolExecutor() as pool:
        results = list(pool.map(capture, commands))
    for command, result in results:
        verdict = "ok" if result.returncode == 0 else f"FAILED ({result.returncode})"
        print(f"$ {' '.join(command)}\n{result.stdout.strip()}\n-> {verdict}\n", flush=True)
    if any(result.returncode != 0 for _, result in results):
        raise SystemExit(1)


def setup(_: list[str]) -> None:
    run("uv", "sync", "--frozen", "--compile-bytecode")
    run("npm", "ci", "--no-audit", "--no-fund", cwd=WEB)


def db(_: list[str]) -> None:
    run("docker", "compose", "up", "-d", "--wait", "db")
    print(f"DATABASE_URL={LOCAL_DATABASE_URL}")


def migrate(_: list[str]) -> None:
    run(PYTHON, "-m", "app.db.migrate")


def dev(_: list[str]) -> None:
    env = {"DATABASE_URL": os.environ.get("DATABASE_URL") or LOCAL_DATABASE_URL}
    if env["DATABASE_URL"] == LOCAL_DATABASE_URL:
        db([])
    run(PYTHON, "-m", "app.db.migrate", env=env)
    run(PYTHON, "-m", "app", env=env)


def check(_: list[str]) -> None:
    run_together(
        (ROOT, (PYTHON, "-m", "ruff", "check", ".")),
        (ROOT, (PYTHON, "-m", "ruff", "format", "--check", ".")),
        (ROOT, (PYTHON, "-m", "mypy")),
        (WEB, ("npm", "run", "--silent", "typecheck")),
        (ROOT, (PYTHON, "-m", "tools.repo_guard")),
    )


def _test_database() -> dict[str, str]:
    given = os.environ.get("TEST_DATABASE_URL")
    if not given:
        run("docker", "compose", "--profile", "test", "up", "-d", "--wait", "db-test")
    return {"TEST_DATABASE_URL": given or LOCAL_TEST_DATABASE_URL}


def test(extra: list[str]) -> None:
    """TEST_DATABASE_URL skips Docker, for example in CI. DATABASE_URL is never used here."""
    env = _test_database()
    if extra and extra[0].startswith("--part="):  # one CI machine of several
        part, count = (int(number) for number in extra[0].removeprefix("--part=").split("/"))
        files = _balanced(count)[part - 1]
        run(PYTHON, "-m", "pytest", "-p", "no:cacheprovider", *files, *extra[1:], env=env)
        return
    if extra:
        run(PYTHON, "-m", "pytest", *extra, env=env)
        return
    # Every test makes its own database, so whole files can run side by side.
    pytest: Command = (PYTHON, "-m", "pytest", "-p", "no:cacheprovider")
    groups = [(ROOT, (*pytest, *files)) for files in _balanced(TEST_PROCESSES)]
    run_together(*groups, (WEB, ("npm", "run", "--silent", "test")), env=env)


def faults(extra: list[str]) -> None:
    """The long fault runs, side by side. They need Postgres, and never touch the sandbox."""
    env = _test_database()
    if extra:
        run(PYTHON, "-m", "pytest", "-s", *extra, env=env)
        return
    shutil.rmtree(ROOT / "private" / "runs" / "faults", ignore_errors=True)  # our own reports
    pytest: Command = (PYTHON, "-m", "pytest", "-p", "no:cacheprovider")
    t1 = "tests/faults/test_t1_bookings.py::test_t1_bookings_with_random_faults"
    others = (
        "test_t2_kill",
        "test_eval_t2_kill",
        "test_t4_call_limit",
        "test_real_time",
        "test_eval_real_time",
    )
    run_together(
        *((ROOT, (*pytest, f"{t1}[part{part}]")) for part in range(1, 5)),
        *((ROOT, (*pytest, f"tests/faults/{name}.py")) for name in others),
        env=env,
    )
    run(PYTHON, "-m", "tests.faults.report")


def _balanced(count: int) -> list[list[str]]:
    """Spread test files over processes, longest file first onto the lightest group."""
    files = sorted(ROOT.glob("tests/test_*.py"), key=lambda path: -path.stat().st_size)
    groups: list[tuple[int, list[str]]] = [(0, []) for _ in range(count)]
    for path in files:
        index = min(range(count), key=lambda i: groups[i][0])
        size, names = groups[index]
        groups[index] = (size + path.stat().st_size, [*names, f"tests/{path.name}"])
    return [names for _, names in groups if names]


def build(_: list[str]) -> None:
    run("npm", "run", "--silent", "build", cwd=WEB)
    run("docker", "compose", "build", "app")
    run(PYTHON, "-m", "tools.repo_guard", "--image", "delivery-recovery:local")


def smoke(extra: list[str]) -> None:
    run(PYTHON, "-m", "tools.smoke", *extra)


def probe(extra: list[str]) -> None:
    run(PYTHON, "-m", "tools.probe", *extra)


def write_check(extra: list[str]) -> None:
    run(PYTHON, "-m", "tools.write_check", *extra, env=_test_database())


def evaluate(extra: list[str]) -> None:
    """Replay the private sample conversations with local rules only. Prints counts, no text."""
    run(PYTHON, "-m", "tools.replay", *extra, env=_test_database())


def leak_test(extra: list[str]) -> None:
    """Synthetic canaries always, and the private files too when they are on this machine."""
    run(PYTHON, "-m", "tools.leak_test", *extra, env=_test_database())


def smoke_eval(extra: list[str]) -> None:
    run(PYTHON, "-m", "tools.smoke_eval", *extra, env=_test_database())


def smoke_desk(extra: list[str]) -> None:
    run(PYTHON, "-m", "tools.smoke_desk", *extra, env=_test_database())


def profile(extra: list[str]) -> None:
    run(PYTHON, "-m", "tools.pilot_profile", *extra)


def guard(extra: list[str]) -> None:
    run(PYTHON, "-m", "tools.repo_guard", *extra)


TARGETS: dict[str, tuple[Callable[[list[str]], None], str]] = {
    "setup": (setup, "install locked Python and web dependencies"),
    "db": (db, "start the local Postgres and print its URL"),
    "migrate": (migrate, "upgrade the database in DATABASE_URL"),
    "dev": (dev, "migrate, then run the app on this machine"),
    "check": (check, "lint, format, types, web types and repository guard"),
    "test": (test, "Python and web tests. Extra arguments go to pytest"),
    "faults": (faults, "1,000 bookings with random faults, a killed process, real time limits"),
    "eval": (evaluate, "replay the private sample conversations with local rules only"),
    "leak-test": (leak_test, "search AI requests, logs and tables for personal data"),
    "build": (build, "web build, image build and image inspection"),
    "smoke": (smoke, "boot the image and check it, or --url for a deployed one"),
    "probe": (probe, "sandbox experiments E1 to E16"),
    "write-check": (write_check, "book, STOP and return on the sandbox, with its own parcels"),
    "smoke-eval": (smoke_eval, "play a judge on the sandbox, against a local or deployed app"),
    "smoke-desk": (smoke_desk, "play visitors, a customer and the desk on the sandbox"),
    "profile": (profile, "aggregate the local pilot data and check its claims"),
    "guard": (guard, "ignore rules, tracked files and secret scan"),
}


def main(argv: list[str]) -> int:
    if not argv or argv[0] not in TARGETS:
        print("Usage: python -m tools.tasks <target> [arguments]\n")
        for name, (_, summary) in TARGETS.items():
            print(f"  {name:<11} {summary}")
        return 0 if not argv else 2
    TARGETS[argv[0]][0](argv[1:])
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
