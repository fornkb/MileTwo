# Failed-delivery recovery

When a cash-on-delivery parcel fails, this service talks to the customer in chat, in their language.
It can agree on a new day and slot, correct the address, switch to online payment or arrange the return, and write each of these to the courier's system.
Desk staff can follow every conversation and take over at any time.

**Status: phase 5 of 7, works locally.** Every outcome works through the two judge routes and through the screens, in English, Hinglish, Hindi and Tamil. A visitor can play the customer, then switch sides and be the operator. Fixed rules read the messages. An optional AI helps with unclear ones. That part was tested with stubs only: no real AI provider has been called yet.

**Live address:** none yet. No hosting account has been connected.

## Features

| Feature | Status |
|---|---|
| Health, readiness, safe configuration, masked logs | Built |
| Postgres migrations and a single leased worker | Built |
| Start page with "Try it as the customer", no login needed | Built |
| Judge test hooks | Built. Off by default, then every path answers 404 |
| TMS sandbox behaviour | Measured, see [findings](docs/tms-findings.md) |
| Reading NDRs: full walk, new-event check, webhook | Built |
| Safe TMS writes: one booking, verified, resumed after a crash | Built, checked on the sandbox |
| STOP: one acknowledgement, then silence. Blocks every later write, stored for good, sent to the TMS | Built. Clear phrases in four languages. A doubtful one goes to a person |
| First message, reminder and handover, with quiet hours, on a host that may sleep | Built. Only for tenants that opted in |
| Conversation: day and slot, corrections, exact offer, verified booking | Built, in English, Hinglish, Hindi and Tamil |
| New address, online payment, return | Built, each with its own exact question and a yes |
| Public demo without a login: own five parcels for each visitor, for 6 hours | Built. The server side was checked on the sandbox, the screens only against our simulated courier |
| Customer chat behind a private link, with buttons that also work when typed | Built, in four languages |
| The bill: what the customer chose, what we sent, what the courier's record shows. "Checked" appears only with proof | Built, in the chat, the queue, the case and the results |
| Desk: queue with filters and search, one case with its whole history, handover card, take-over | Built, also by keyboard and on a phone |
| Desk: every offer and why it ended, parcels that still need a slot, customers who say that nobody came | Built |
| "Check the courier again" for a change whose result is unknown. It only reads | Built |
| The chat stops when the TMS shows another recipient, until a person has checked it | Built |
| A person changes a parcel, only after the customer's own yes | Built. The server side was checked on the sandbox |
| Numbers, settings, "Sync now" | Built. Delivery and cost say "Unknown", because nothing reports them yet |
| Page for the last test report | Built. It stays empty until phase 6 stores a real report |
| No discount, refund, free order or free delivery is ever promised, also not by a person | Built. A list of words and patterns, so it is not complete |
| AI for messages the rules cannot read (Gemini, then Groq, free tier) | Built, tested with stubs. Needs a key. Without one we ask again, then hand over |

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
| `python -m tools.tasks e2e` | Play visitors, customers and operators in a real Chrome, at desktop and phone size, against the real server and our simulated courier. Needs Chrome and a build of `web/` |
| `python -m tools.tasks faults` | 1,000 bookings with random faults, a killed process, real time limits. About five minutes |
| `python -m tools.tasks eval` | Replay 300 private sample chats through the judge routes, rules only. Prints counts, never text |
| `python -m tools.tasks leak-test` | Capture every AI request, log line and readable column and search them for personal data |
| `python -m tools.tasks migrate` | Upgrade the database in `DATABASE_URL` |
| `python -m tools.tasks smoke` | Boot the image, cut the database off, check that it recovers |
| `python -m tools.tasks smoke --url https://...` | Read-only checks of a deployed address |
| `python -m tools.tasks probe E1` | Repeat a TMS experiment. Writes need `--allow-sandbox-writes` |
| `python -m tools.tasks write-check --allow-sandbox-writes` | Book, STOP and return on the sandbox, with parcels it creates |
| `python -m tools.tasks smoke-eval --allow-sandbox-writes` | Play a judge on the sandbox: booking, address, payment, return, STOP, errors, restart |
| `python -m tools.tasks smoke-desk --fake` | Play two demo visitors, a customer and a person at the desk through the real process, without a network |
| `python -m tools.tasks smoke-desk --allow-sandbox-writes` | The same on the sandbox |
| `python -m tools.tasks profile` | Check the pilot data claims from local files |

The commands above were run on Windows. On every push, CI runs the checks, tests, image build and smoke test on Linux. With GNU Make, `make test` and the others are shortcuts.

## Access

- `/`, `/healthz`, `/readyz` and `/api/meta` are public and hold no customer data.
- The judge hooks are off by default. The caller supplies a sandbox key in the request. It is stored encrypted for that chat and never logged. Without a valid conversation ID nobody can read or continue a chat.
- `POST /hooks/tms/<secret>` exists only when `WEBHOOK_SECRET` is set. Its body is never stored.
- `POST /api/demo/session` starts a public demo without a login. It needs `DEMO_TMS_API_KEY`, a sandbox key that all visitors share. Each visitor has an own tenant and gets 404 for everything else.
- `POST /api/staff/session` needs a personal code from `STAFF_ACCESS`. Staff see our own parcels, and demo or judge parcels only when they ask for them. They can act only on our own ones.
- Both use a cookie that scripts cannot read. Every change also needs a token and a request from our own page.
- A customer's chat opens with a random link. We store only a digest of it, and a new link ends the old one. Staff cannot make such a link, so nobody at the desk can answer as the customer.
- Routes and rights: [runbook](docs/runbook.md#demo-staff-and-customer-links).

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
| Private sample conversations, rules only | 300 of 300 right, 0 safety violations. The rules were tuned on these samples, so this is a development score and no independent accuracy |
| Leak test | 0 leaks in 786 AI requests to stand-ins, 2,774 log lines and 250 readable columns (25 Dec) |

`e2e` plays the screens in a real Chrome at desktop and phone size, each test with its own people and its own parcels: the way from the start page to the stamp, four languages by typing only, a courier that gives no clear answer, STOP in bad moments, two operators who take over at the same time, two visitors who must not see each other's parcels, and every page by keyboard. Any error in the console and any request to another server fails the test. Safari, Firefox, real phones and screen readers have not been tried.

Database tests need a real Postgres. If it is missing they fail, they do not skip. Current results are in [docs/HANDOFF.md](docs/HANDOFF.md).

## Limits

- The screens were checked in Chrome on one computer, against our simulated courier. They have not been used with the sandbox, on a deployed host or by a customer yet.
- Staff sign in through the API only. The approved design has no sign-in page.
- The desk covers every word that it does not know, so that no name or address can slip out. A harmless new word is covered too.
- One process and one worker by design. See [ARCHITECTURE.md](ARCHITECTURE.md).
- A free host sleeps when idle, so the first request can be slow.
- The TMS allows 30 calls a minute per key. We stop at 28.
- Webhooks were tested against our fake only. The real payload has not been seen.
- Hinglish, Hindi and Tamil texts and word lists were written by AI. No native speaker has checked them yet.
- The masking hides what it recognises. A name or place that we do not know, written in lower case or in Hindi or Tamil script without a hint, can reach the AI provider. The free tier of Gemini may use inputs to improve Google's products. See [decision 41](docs/decisions.md). `AI_ENABLED=false` sends nothing.
- There is no way yet to send a real customer their link. That needs a channel such as WhatsApp. Demo and judge chats do not need one.
- New demos are limited for everybody together. A limit for each network address is built but off, because it needs a check on the deployed host first. Until then somebody could use up the places for ten minutes.
- A demo ends when its visitor leaves. It stores at most 300 messages.
- An unclear message is asked about once, then a person takes over. The rules do not understand everything.
- If a booking may have reached the TMS and no read shows it, a person has to look there. They can have the parcel read again, but no button lifts the lock without proof. See [decision 63](docs/decisions.md).
- A reminder does not check again whether the customer opted out at the courier meanwhile. The first message and every booking do. See [decision 37](docs/decisions.md).
- The daily limits of the free AI providers are restored from the database a moment after a start. A message in that moment may ask a provider that is used up. It then refuses, and the rules go on alone.
- Pilot data is private and not included. Tests use synthetic data created in code.

## AI usage log

| Date | Tool | What it did | Checked by | Human review |
|---|---|---|---|---|
| 22 Dec 2026 | Claude Code (Opus 5.6), with one helper agent for the pilot profiler and discovery draft | Wrote the phase 1 code, tests, tooling and documents, and ran the sandbox probes | Automated tests, type checks, image smoke test and live probe output | **Pending.** The owner has not reviewed this code yet |
| 23 Dec 2026 | Claude Code (Opus 5.6), with helper agents for the call limiter and client, the fake TMS, documents, and two rounds of read-only code review | Wrote the phase 2 code, migration, tests, fault runs and documents, and ran the sandbox write check | Automated tests on real Postgres (Windows and Linux), fault runs, image smoke test, sandbox read-back. Each review finding was reproduced before it was fixed | **Pending.** The owner has not reviewed this code yet |
| 23 Dec 2026 | Claude Code (Opus 5.6), with helper agents for the language rules, the judge tests, the sandbox check and two read-only reviews | Wrote the phase 3 code, texts, tests and documents, and ran the fault runs and the sandbox check | Automated tests on real Postgres (Windows and Linux), fault runs, image smoke test, sandbox read-back. The reviews found 13 defects. Each was reproduced, then fixed with a test | **Pending.** The owner has not reviewed this code yet |
| 24 Dec 2026 | Claude Code (Opus 5.6), with helper agents for the templates, masking and promise guard, address reader and two read-only reviews | Wrote the phase 4 code, texts, tests and documents, and ran the fault runs and the sandbox check | Automated tests, type checks, leak test, sample replay, sandbox check | **Pending** |
| 24 Dec 2026 | Claude Code (Opus 5.6), with three helper agents for the queue and case view, the numbers, settings and sync, and the customer chat and demo parcels, and two read-only reviews (access and privacy, handover between automation and people) | Wrote the phase 5 server code, migration 0004, tests, the desk check and documents. No screens, because no design is approved | Automated tests on real Postgres, fault runs, leak test, image smoke test, desk check on the sandbox. The reviews found 15 defects. Each was fixed with a test | **Pending.** The owner has not reviewed this code yet |
| 25 Dec 2026 | Claude Code (Opus 5.6), without helper agents. The owner supplied an audit of phases 1 to 4. Which tool wrote it is for the owner to add here | Checked the audit against the code. Fixed the five groups that the owner chose: STOP wording, a yes with something else in it, doubtful bookings, money promises, privacy (decision 61) | Automated tests on real Postgres, the audit's own tests, fault runs, leak test, sample replay, image smoke test | **Pending.** The owner chose what to fix and has not reviewed the code |
| 25 Dec 2026 | Claude Code (Opus 5.6), with three helper agents (consent, recipient and opt-outs, desk views) and three reviewers. The owner supplied a second audit, of the phase 5 server side. Which tool wrote it is for the owner to add here | Checked the audit against the code, fixed its findings, added the offer history, "Still needs a slot", "Verify now" and the note that nobody came (decisions 62 to 64) | Automated tests on real Postgres, the audit's own tests, fault runs, leak test, sample replay, image smoke test, desk check. The reviews found 18 different defects. 17 were fixed with tests, one is a documented limit (decision 64) | **Pending.** The owner has not reviewed this code yet |
| 25 Dec 2026 | Claude Code (Opus 5.6), with six helper agents (start page, chat, desk, results and settings, browser tests, comparison with the approved pictures) and three read-only reviewers | Built the screens of phase 5 from the design that the owner approved, four additions to the server, browser tests and documents (decisions 65 to 81) | Automated tests on real Postgres, browser tests in Chrome at two sizes against a simulated courier, comparison with the approved pictures. The reviews found 44 points and the comparison 23 differences. They were fixed, or are listed as open in the handoff | **Pending.** The owner approved the design and has not reviewed this code yet |

The running service may use AI in one place: a masked, unclear customer message can go to Gemini or Groq, which only fills in a form with fixed choices. No key has been set so far, so no message was ever sent.

## More

[Architecture](ARCHITECTURE.md) · [Discovery](docs/discovery.md) · [Decisions](docs/decisions.md) · [TMS findings](docs/tms-findings.md) · [Runbook](docs/runbook.md) · [Handoff](docs/HANDOFF.md)
