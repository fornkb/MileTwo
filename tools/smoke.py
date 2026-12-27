"""Boot the real image and check what a visitor and a host would see.

With --url it runs only the read-only checks against a deployed address. It never injects
faults there.
"""

import argparse
import json
import os
import re
import subprocess
import sys
import time
from collections.abc import Callable
from urllib.parse import urlsplit

import httpx

from tools.tasks import ROOT

PROJECT = "recovery-smoke"
APP_PORT, DB_PORT, NO_DB_PORT = "18080", "55434", "18081"
IMAGE = "delivery-recovery:local"


class Report:
    def __init__(self) -> None:
        self.failed = 0

    def expect(self, name: str, passed: bool, observed: object = "") -> None:
        self.failed += not passed
        print(f"{'PASS' if passed else 'FAIL'} {name} {observed}".rstrip(), flush=True)


def compose(*arguments: str, check: bool = True) -> str:
    environment = {"APP_PORT": APP_PORT, "DB_PORT": DB_PORT}
    return _run(["docker", "compose", "-p", PROJECT, *arguments], environment, check)


def _run(command: list[str], environment: dict[str, str] | None = None, check: bool = True) -> str:
    result = subprocess.run(
        command,
        cwd=ROOT,
        env={**os.environ, **(environment or {})},
        text=True,
        encoding="utf-8",
        errors="replace",
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
    )
    if check and result.returncode != 0:
        raise SystemExit(f"{' '.join(command)} failed:\n{result.stdout[-2000:]}")
    return result.stdout


def status_of(http: httpx.Client, path: str) -> int:
    try:
        return http.get(path).status_code
    except httpx.TransportError:
        return 0


def wait_for(probe: Callable[[], bool], seconds: float) -> float | None:
    """Seconds taken, or None on timeout."""
    started = time.monotonic()
    while (elapsed := time.monotonic() - started) < seconds:
        if probe():
            return round(elapsed, 1)
        time.sleep(0.5)
    return None


def public_checks(
    http: httpx.Client,
    report: Report,
    *,
    hooks_enabled: bool = False,
    without_secrets: bool = False,
) -> None:
    health = http.get("/healthz")
    report.expect("GET /healthz", health.status_code == 200 and health.json() == {"status": "ok"})
    ready = http.get("/readyz")
    if ready.status_code != 200:
        report.expect("GET /readyz", False, f"HTTP {ready.status_code}")
        return
    report.expect("GET /readyz", True, ready.json().get("checks"))

    page = http.get("/")
    scripts = re.findall(r'src="(/assets/[^"]+\.js)"', page.text)
    report.expect("status page is HTML", page.headers["content-type"].startswith("text/html"))
    asset = http.get(scripts[0]) if scripts else None
    report.expect(
        "web asset is JavaScript",
        asset is not None and "javascript" in asset.headers["content-type"],
    )
    for path in ("/api/unknown", "/hooks/unknown", "/assets/unknown.js", "/healthz/extra"):
        reply = http.get(path)
        is_json = reply.headers["content-type"].startswith("application/json")
        report.expect(f"{path} is a JSON 404", reply.status_code == 404 and is_json)
    for path in ("/api/session", "/api/desk/cases", "/api/desk/metrics", "/api/ops/sync"):
        report.expect(f"{path} needs a session", http.get(path).status_code == 401)
    link = http.get("/chat/not-a-real-link")
    report.expect(
        "a chat page tells no other site about its link",
        link.status_code == 200 and link.headers.get("referrer-policy") == "no-referrer",
    )
    opened = http.get("/api/chat/not-a-real-link")
    refusal = (opened.status_code, opened.json()["error"]["code"])
    # The local container has no secrets on purpose, so there it cannot know any link.
    expected = (503, "try_again") if without_secrets else (404, "unknown_chat")
    report.expect("a wrong chat link opens nothing", refusal == expected, refusal)
    if not hooks_enabled:
        for body in (b'{"awb":"X","tms_api_key":"not-a-key"}', b"{not json"):
            reply = http.post("/api/eval/conversations", content=body)
            report.expect("eval hook is 404 when off", reply.status_code == 404)


def local_checks(report: Report) -> None:
    compose("down", "-v", "--remove-orphans")
    try:
        compose("up", "-d", "--no-build")
        with httpx.Client(base_url=f"http://127.0.0.1:{APP_PORT}", timeout=5) as http:
            took = wait_for(lambda: status_of(http, "/readyz") == 200, 40)
            report.expect("fresh database migrates and becomes ready", took is not None, f"{took}s")
            public_checks(http, report, without_secrets=True)
            memory_check(report)
            database_outage(http, report)
            graceful_stop(report)
    finally:
        compose("down", "-v", "--remove-orphans", check=False)
    without_database(report)
    refuses_unsafe_production(report)


def memory_check(report: Report) -> None:
    container = compose("ps", "-q", "app").strip()
    usage = _run(["docker", "stats", "--no-stream", "--format", "{{json .}}", container])
    used = json.loads(usage)["MemUsage"]
    report.expect("runs inside the 512 MiB limit", "512MiB" in used, used)


def database_outage(http: httpx.Client, report: Report) -> None:
    compose("stop", "-t", "2", "db")
    down = http.get("/readyz")
    report.expect("/readyz is 503 without the database", down.status_code == 503, down.json())
    alive = [http.get("/healthz").status_code for _ in range(20)]
    report.expect("/healthz stays 200 for 20 calls", set(alive) == {200})
    compose("start", "db")
    took = wait_for(lambda: status_of(http, "/readyz") == 200, 60)
    report.expect("/readyz recovers without a restart", took is not None, f"{took}s")


def graceful_stop(report: Report) -> None:
    started = time.monotonic()
    compose("stop", "app")
    took = round(time.monotonic() - started, 1)
    logs = compose("logs", "app", "--no-log-prefix")
    holder = compose(
        "exec", "-T", "db", "psql", "-U", "recovery", "-tAc",
        "SELECT holder IS NULL FROM recovery.worker_leases",
    ).strip()  # fmt: skip
    report.expect("SIGTERM stops cleanly", '"event": "stopped"' in logs, f"{took}s")
    report.expect("the lease was released on shutdown", holder == "t")
    report.expect("logs contain no credentials", "local_only" not in logs)


def without_database(report: Report) -> None:
    name = f"{PROJECT}-no-db"
    _run(["docker", "rm", "-f", name], check=False)
    unreachable = "postgresql://user:local_only@127.0.0.1:1/none"
    _run(
        ["docker", "run", "-d", "--name", name, "--memory=512m", "--read-only"]
        + ["-p", f"127.0.0.1:{NO_DB_PORT}:9099", "-e", "PORT=9099", "-e", "APP_ENV=development"]
        + ["-e", f"DATABASE_URL={unreachable}", IMAGE]
    )
    try:
        with httpx.Client(base_url=f"http://127.0.0.1:{NO_DB_PORT}", timeout=5) as http:
            took = wait_for(lambda: status_of(http, "/healthz") == 200, 30)
            report.expect("boots on another port without a database", took is not None, f"{took}s")
            report.expect("and reports not ready", status_of(http, "/readyz") == 503)
    finally:
        _run(["docker", "rm", "-f", name], check=False)


def refuses_unsafe_production(report: Report) -> None:
    result = subprocess.run(
        ["docker", "run", "--rm", "-e", "DATABASE_URL=postgresql://u:hunter2secret@localhost/x"]
        + [IMAGE],
        capture_output=True,
        text=True,
    )
    output = result.stdout + result.stderr
    refused = result.returncode == 2 and "Configuration refused" in output
    report.expect("refuses unsafe production settings", refused and "hunter2" not in output)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m tools.smoke", description=__doc__)
    parser.add_argument("--url", help="deployed https address")
    parser.add_argument(
        "--hooks-enabled", action="store_true", help="eval hooks are meant to be on"
    )
    options = parser.parse_args(argv)
    report = Report()
    if options.url:
        parts = urlsplit(options.url)
        if parts.scheme != "https" or not parts.hostname:
            parser.error("--url must be an https address")
        with httpx.Client(base_url=options.url, timeout=70) as http:
            public_checks(http, report, hooks_enabled=options.hooks_enabled)
    else:
        local_checks(report)
    print(f"Smoke: {'FAILED' if report.failed else 'ok'}")
    return 1 if report.failed else 0


if __name__ == "__main__":
    sys.exit(main())
