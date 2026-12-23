# Failed-delivery recovery

When a cash-on-delivery parcel fails, this service will reach the customer in chat, in their language.
It will fix what can be fixed, such as the slot, address or payment, and write the confirmed outcome to the courier's system.
Desk staff will be able to see every conversation and take over at any time.

**Status: phase 2 of 7.** The service reads failed deliveries and can make one safe, verified booking in the courier's system. There are no customer conversations yet, so nothing starts a booking outside tests.

**Live address:** none yet. No hosting account has been connected.

## Features

| Feature | Status |
|---|---|
| Health, readiness, safe configuration, masked logs | Built |
| Postgres migrations and a single leased worker | Built |
| Plain status page | Built |
| Judge test hooks | Contract only. 404 when off, 503 when on |
| TMS sandbox behaviour | Measured, see [findings](docs/tms-findings.md) |
| Reading NDRs: full walk, new-event check, webhook | Built |
| Safe TMS writes: one booking, verified, resumed after a crash | Built, checked on the sandbox |
| STOP: blocks every later write, stored for good, sent to the TMS | Built. The words customers use come in phase 4 |
| Reminder and handover timers that survive a sleeping host | Built. Openers are off by default |
| Conversation and booking | Phase 3 |
| Four languages, AI fallback, STOP wording | Phase 4 |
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
| `python -m tools.tasks faults` | 1,000 bookings with random faults, a killed process, real time limits. One to two minutes |
| `python -m tools.tasks migrate` | Upgrade the database in `DATABASE_URL` |
| `python -m tools.tasks smoke` | Boot the image, cut the database off, check that it recovers |
| `python -m tools.tasks smoke --url https://...` | Read-only checks of a deployed address |
| `python -m tools.tasks probe E1` | Repeat a TMS experiment. Writes need `--allow-sandbox-writes` |
| `python -m tools.tasks write-check --allow-sandbox-writes` | Book, STOP and return on the sandbox, with parcels it creates |
| `python -m tools.tasks profile` | Check the pilot data claims from local files |

The commands above were run on Windows. On every push, CI runs the checks, tests, image build and smoke test on Linux. With GNU Make, `make test` and the others are shortcuts.

## Access

- `/`, `/healthz`, `/readyz` and `/api/meta` are public and hold no customer data.
- The judge hooks are off by default. The caller supplies a sandbox key in the request. It is never logged.
- `POST /hooks/tms/<secret>` exists only when `WEBHOOK_SECRET` is set. Its body is never stored.
- There is no demo login yet.

## Tests

`test` covers configuration, encryption, the call limit, every write failure we know, STOP during a write, reading 2,000 events with a restart in between, a host that slept, competing workers and database outages. `faults` runs the long cases:

| Test | Result on 23 Dec 2026, local, fake TMS |
|---|---|
| T1: 1,000 bookings in four parts, about 1,200 injected faults, simulated time | 1,000 bookings, 0 duplicates, 1,000 messages |
| T1 again, all 1,000 in one database, about 1,150 faults | The same |
| T2: the real process killed in mid-write, then started again | 1 booking, 1 message, whether the TMS had saved it or not |
| T4: 100 requests at once for each of two keys | At most 28 in any 60 seconds. The TMS allows 30 |
| Time limit with a real clock | An answer or an honest "unknown" within 15.1 seconds |

 Database tests need a real Postgres. If it is missing they fail, they do not skip. Current results are in [docs/HANDOFF.md](docs/HANDOFF.md).

## Limits

- One process and one worker by design. See [ARCHITECTURE.md](ARCHITECTURE.md).
- A free host sleeps when idle, so the first request can be slow.
- The TMS allows 30 calls a minute per key. We stop at 28.
- Webhooks were tested against our fake only. The real payload has not been seen.
- Pilot data is private and not included. Tests use synthetic data created in code.

## AI usage log

| Date | Tool | What it did | Checked by | Human review |
|---|---|---|---|---|
| 22 Dec 2026 | Claude Code (Opus 5.6), with one helper agent for the pilot profiler and discovery draft | Wrote the phase 1 code, tests, tooling and documents, and ran the sandbox probes | Automated tests, type checks, image smoke test and live probe output | **Pending.** The owner has not reviewed this code yet |
| 23 Dec 2026 | Claude Code (Opus 5.6), with helper agents for the call limiter and client, the fake TMS, documents, and two rounds of read-only code review | Wrote the phase 2 code, migration, tests, fault runs and documents, and ran the sandbox write check | Automated tests on real Postgres (Windows and Linux), fault runs, image smoke test, sandbox read-back. Each review finding was reproduced before it was fixed | **Pending.** The owner has not reviewed this code yet |

The running service does not use AI yet.

## More

[Architecture](ARCHITECTURE.md) · [Discovery](docs/discovery.md) · [Decisions](docs/decisions.md) · [TMS findings](docs/tms-findings.md) · [Runbook](docs/runbook.md) · [Handoff](docs/HANDOFF.md)
