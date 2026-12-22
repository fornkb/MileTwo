# Failed-delivery recovery

When a cash-on-delivery parcel fails, this service will reach the customer in chat, in their language.
It will fix what can be fixed, such as the slot, address or payment, and write the confirmed outcome to the courier's system.
Desk staff will be able to see every conversation and take over at any time.

**Status: phase 1 of 7.** The foundation runs and is tested. There are no customer conversations and no bookings yet.

**Live address:** none yet. No hosting account has been connected.

## Features

| Feature | Status |
|---|---|
| Health, readiness, safe configuration, masked logs | Built |
| Postgres migrations and a single leased worker | Built |
| Plain status page | Built |
| Judge test hooks | Contract only. 404 when off, 503 when on |
| TMS sandbox behaviour | Measured, see [findings](docs/tms-findings.md) |
| Reading NDRs and safe TMS writes | Phase 2 |
| Conversation and booking | Phase 3 |
| Four languages, AI fallback, STOP handling | Phase 4 |
| Desk screens and product design | Phase 5 |

## Setup

You need Python 3.12, [uv](https://docs.astral.sh/uv/) 0.11 or newer, Node 22.12 or newer, and Docker. GNU Make is optional.

```powershell
python -m tools.tasks setup
```

```powershell
python -m tools.tasks build
```

```powershell
python -m tools.tasks dev
```

Then open http://127.0.0.1:8000. `dev` needs no `.env` file: it starts a local Postgres and migrates it. To change settings, copy [.env.example](.env.example) to `.env`. That file also shows how to generate secrets.

| Command | What it does |
|---|---|
| `python -m tools.tasks check` | Lint, format, types and the private-file guard |
| `python -m tools.tasks test` | All Python and web tests, with a throwaway Postgres |
| `python -m tools.tasks migrate` | Upgrade the database in `DATABASE_URL` |
| `python -m tools.tasks smoke` | Boot the image, cut the database off, check that it recovers |
| `python -m tools.tasks smoke --url https://...` | Read-only checks of a deployed address |
| `python -m tools.tasks probe E1` | Repeat a TMS experiment. Writes need `--allow-sandbox-writes` |
| `python -m tools.tasks profile` | Check the pilot data claims from local files |

The commands above were run on Windows. On every push, CI runs the checks, tests, image build and smoke test on Linux. With GNU Make, `make test` and the others are shortcuts.

## Access

- `/`, `/healthz`, `/readyz` and `/api/meta` are public and hold no customer data.
- The judge hooks are off by default. The caller supplies a sandbox key in the request. It is never logged.
- There is no demo login yet.

## Tests

Tests cover configuration refusal, the request budget, masked errors and logs, the lease under competing workers, migrations started at the same time, and database outages. Database tests need a real Postgres. If it is missing they fail, they do not skip. Current results are in [docs/HANDOFF.md](docs/HANDOFF.md).

## Limits

- One process and one worker by design. See [ARCHITECTURE.md](ARCHITECTURE.md).
- A free host sleeps when idle, so the first request can be slow.
- The TMS allows 30 calls a minute per key. We stop at 28.
- Pilot data is private and not included. Tests use synthetic data created in code.

## AI usage log

| Date | Tool | What it did | Checked by | Human review |
|---|---|---|---|---|
| 22 Dec 2026 | Claude Code (Opus 5.6), with one helper agent for the pilot profiler and discovery draft | Wrote the phase 1 code, tests, tooling and documents, and ran the sandbox probes | Automated tests, type checks, image smoke test and live probe output | **Pending.** The owner has not reviewed this code yet |

The running service does not use AI yet.

## More

[Architecture](ARCHITECTURE.md) · [Discovery](docs/discovery.md) · [Decisions](docs/decisions.md) · [TMS findings](docs/tms-findings.md) · [Runbook](docs/runbook.md) · [Handoff](docs/HANDOFF.md)
