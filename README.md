# Failed-delivery recovery

When a cash-on-delivery parcel fails, this service talks to the customer in chat, in their language.
Today it can agree on a new day and slot and book it in the courier's system. Address, payment and return come next.
Desk staff will be able to see every conversation and take over at any time.

**Status: phase 3 of 7.** A complete conversation works through the two judge routes: first message, a correction, one exact offer, a yes, one verified booking, and STOP at any point. There is no chat page yet, and no AI: fixed rules read the messages.

**Live address:** none yet. No hosting account has been connected.

## Features

| Feature | Status |
|---|---|
| Health, readiness, safe configuration, masked logs | Built |
| Postgres migrations and a single leased worker | Built |
| Plain status page | Built |
| Judge test hooks | Built. Off by default, then every path answers 404 |
| TMS sandbox behaviour | Measured, see [findings](docs/tms-findings.md) |
| Reading NDRs: full walk, new-event check, webhook | Built |
| Safe TMS writes: one booking, verified, resumed after a crash | Built, checked on the sandbox |
| STOP: one acknowledgement, then silence. Blocks every later write, stored for good, sent to the TMS | Built. Clear phrases in four languages. Unclear wording comes in phase 4 |
| Reminder and handover timers that survive a sleeping host | Built. Openers are off by default |
| Conversation: day and slot, corrections, exact offer, verified booking | Built, in English, Hinglish, Hindi and Tamil |
| New address, online payment, return, a person | The chat says that the desk takes over. Phase 4 |
| AI for messages the rules cannot read | Phase 4. Until then we ask again, then hand over |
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
| `python -m tools.tasks faults` | 1,000 bookings with random faults, a killed process, real time limits. About five minutes |
| `python -m tools.tasks migrate` | Upgrade the database in `DATABASE_URL` |
| `python -m tools.tasks smoke` | Boot the image, cut the database off, check that it recovers |
| `python -m tools.tasks smoke --url https://...` | Read-only checks of a deployed address |
| `python -m tools.tasks probe E1` | Repeat a TMS experiment. Writes need `--allow-sandbox-writes` |
| `python -m tools.tasks write-check --allow-sandbox-writes` | Book, STOP and return on the sandbox, with parcels it creates |
| `python -m tools.tasks smoke-eval --allow-sandbox-writes` | Play a judge on the sandbox: correction, booking, STOP, errors, restart |
| `python -m tools.tasks profile` | Check the pilot data claims from local files |

The commands above were run on Windows. On every push, CI runs the checks, tests, image build and smoke test on Linux. With GNU Make, `make test` and the others are shortcuts.

## Access

- `/`, `/healthz`, `/readyz` and `/api/meta` are public and hold no customer data.
- The judge hooks are off by default. The caller supplies a sandbox key in the request. It is stored encrypted for that chat and never logged. Without a valid conversation ID nobody can read or continue a chat.
- `POST /hooks/tms/<secret>` exists only when `WEBHOOK_SECRET` is set. Its body is never stored.
- There is no demo login yet.

## Tests

`test` covers configuration, encryption, the call limit, every write failure we know, reading 2,000 events with a restart in between, a host that slept, competing workers and database outages. It plays customers through the two judge routes: corrections, a changed yes, midnight, Sundays, a refused slot, two quick messages, a change of mind, STOP in every state and during a write, wrong keys and parallel requests. About 480 tests in four languages check how messages are read. `faults` runs the long cases:

| Test | Result on 23 Dec 2026, local, fake TMS |
|---|---|
| T1: 1,000 bookings in four parts, about 1,200 injected faults, simulated time | 1,000 bookings, 0 duplicates, 1,000 messages |
| T1 again, all 1,000 in one database, about 1,150 faults | The same |
| T2: the real process killed in mid-write, then started again | 1 booking, 1 message, whether the TMS had saved it or not |
| T2 through the judge routes: killed between the booking and the receipt | 1 booking. The same "haan" after the restart gets the receipt |
| T4: 100 requests at once for each of two keys | At most 28 in any 60 seconds. The TMS allows 30 |
| Time limit with a real clock | An answer or an honest "unknown" within 15.1 seconds, also through the judge routes |

Database tests need a real Postgres. If it is missing they fail, they do not skip. Current results are in [docs/HANDOFF.md](docs/HANDOFF.md).

## Limits

- One process and one worker by design. See [ARCHITECTURE.md](ARCHITECTURE.md).
- A free host sleeps when idle, so the first request can be slow.
- The TMS allows 30 calls a minute per key. We stop at 28.
- Webhooks were tested against our fake only. The real payload has not been seen.
- Hindi and Tamil texts and word lists were written by AI. No native speaker has checked them yet.
- An unclear message is asked about once, then a person takes over. The rules do not understand everything.
- An opt-out that only the TMS knows is found when we read the parcel before a booking, not at the first message. See [decision 37](docs/decisions.md).
- Pilot data is private and not included. Tests use synthetic data created in code.

## AI usage log

| Date | Tool | What it did | Checked by | Human review |
|---|---|---|---|---|
| 22 Dec 2026 | Claude Code (Opus 5.6), with one helper agent for the pilot profiler and discovery draft | Wrote the phase 1 code, tests, tooling and documents, and ran the sandbox probes | Automated tests, type checks, image smoke test and live probe output | **Pending.** The owner has not reviewed this code yet |
| 23 Dec 2026 | Claude Code (Opus 5.6), with helper agents for the call limiter and client, the fake TMS, documents, and two rounds of read-only code review | Wrote the phase 2 code, migration, tests, fault runs and documents, and ran the sandbox write check | Automated tests on real Postgres (Windows and Linux), fault runs, image smoke test, sandbox read-back. Each review finding was reproduced before it was fixed | **Pending.** The owner has not reviewed this code yet |
| 23 Dec 2026 | Claude Code (Opus 5.6), with helper agents for the language rules, the judge tests, the sandbox check and two read-only reviews | Wrote the phase 3 code, texts, tests and documents, and ran the fault runs and the sandbox check | Automated tests on real Postgres (Windows and Linux), fault runs, image smoke test, sandbox read-back. The reviews found 13 defects. Each was reproduced, then fixed with a test | **Pending.** The owner has not reviewed this code yet |

The running service does not use AI yet.

## More

[Architecture](ARCHITECTURE.md) · [Discovery](docs/discovery.md) · [Decisions](docs/decisions.md) · [TMS findings](docs/tms-findings.md) · [Runbook](docs/runbook.md) · [Handoff](docs/HANDOFF.md)
