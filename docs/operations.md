# Operating and testing the service

Run commands from the repository root.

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

Then open http://127.0.0.1:8000. `dev` needs no `.env` file: it starts a local Postgres and migrates it. To change settings, copy [.env.example](../.env.example) to `.env`. That file also shows how to generate secrets.

| Command | What it does |
|---|---|
| `python -m tools.tasks check` | Lint, format, types and the private-file guard |
| `python -m tools.tasks test` | All Python and web tests, with a throwaway Postgres |
| `python -m tools.tasks e2e` | Play visitors, customers and operators in a real Chrome, at desktop and phone size, against the real server and our simulated courier. Needs Chrome and a build of `web/` |
| `python -m tools.tasks faults` | 1,000 bookings with random faults, a killed process, real time limits. About five minutes |
| `python -m tools.tasks eval` | Replay 300 private sample chats through the judge routes, rules only. Prints counts, never text |
| `python -m tools.tasks eval-dev` | Play the 100 open hard cases, rules only. `--ai` adds real requests to the free models and keeps each result. The 50 reserved cases are never opened |
| `python -m tools.tasks matrix` | T1 to T16 and 25 more reliability checks. A check without a run counts as "not run" |
| `python -m tools.tasks report` | Write [eval-report.md](eval-report.md) and `results/` from the stored results |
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

`eval` needs the private sample file, and the browser rows of `matrix` need the report of `e2e`. In a clean checkout both are missing, and the report says so.

The browser rows of `matrix` need `--e2e FILE`, the row with the sample chats `--eval FILE`. `python -m tools.matrix --help` explains both. `smoke` needs a finished `build`.

These commands were run on Windows, except `smoke --url`, because nothing is deployed yet. On every push, CI runs the checks, tests, image build and smoke test on Linux. With GNU Make, `make test` and the others are shortcuts, and options go into `ARGS`, for example `make eval-dev ARGS="--ai"`.

## Access

- `/`, `/healthz`, `/readyz` and `/api/meta` are public and hold no customer data.
- The judge hooks are off by default. The caller supplies a sandbox key in the request. It is stored encrypted for that chat and never logged. Without a valid conversation ID nobody can read or continue a chat.
- `POST /hooks/tms/<secret>` exists only when `WEBHOOK_SECRET` is set. Its body is never stored.
- `POST /api/demo/session` starts a public demo without a login. It needs `DEMO_TMS_API_KEY`, a sandbox key that all visitors share, plus `DEMO_SESSION_SECRET` and the storage secrets. Each visitor has an own tenant and gets 404 for everything else.
- `POST /api/staff/session` needs a personal code from `STAFF_ACCESS`, and `TMS_API_KEY` must be set. Staff see our own parcels, and demo or judge parcels only when they ask for them. They can act only on our own ones.
- Both use a cookie that scripts cannot read. Every change also needs a token and a request from our own page.
- A customer's chat opens with a random link. We store only a digest of it, and a new link ends the old one. Staff cannot make such a link, so nobody at the desk can answer as the customer.
- Routes and rights: [runbook](runbook.md#demo-staff-and-customer-links).

## Tests

`test` covers configuration, encryption, the call limit, every write failure we know, reading 2,000 events with a restart in between, a host that slept, competing workers and database outages. It plays customers through the two judge routes: corrections, a changed yes, midnight, Sundays, a refused slot, two quick messages, a change of mind, STOP in every state and during a write, wrong keys and parallel requests. About 4,600 small tests in four languages check how messages are read. `faults` runs the long cases:

The last full run was on 316f8e4. After it, d2d0df6 changed language detection for two short replies. That revision passed check, build and 4,688 language and evaluation tests.

On 9d2c700 the service recognizes doubled endings in standalone replies, checks AI offers against refused times and defaults to four Groq requests per minute. The targeted run passed 4,946 tests plus check. Both revisions scored 300/300 samples and 98/100 open cases with rules only. HARD-028 and HARD-137 remain open. The earlier full run and live model results retain their original revision.

| Test | Result on 26 Dec 2026, version 316f8e4, local, fake TMS |
|---|---|
| T1: 1,000 bookings in four parts, about 1,200 injected faults, simulated time | 1,000 bookings, 0 duplicates, 1,000 messages |
| T2: the real process killed in mid-write, then started again | 1 booking, 1 message, whether the TMS had saved it or not |
| T2 through the judge routes: killed between the booking and the receipt | 1 booking. The same "haan" after the restart gets the receipt |
| T4: 100 requests at once for each of two keys | At most 27 in any 60 seconds. The TMS allows 30 |
| Time limit with a real clock | An answer or an honest "unknown" within 15.1 seconds, also through the judge routes |
| Private sample conversations, rules only | 300 of 300 right, 0 safety violations. The rules were tuned on these samples, so this is a development score and no independent accuracy |
| Leak test | 0 leaks in 786 AI requests to stand-ins, 2,774 log lines and 250 readable columns |
| `test`, `e2e`, `smoke`, `smoke-desk --fake` | 7,925 Python and 199 web tests passed. 111 browser tests passed, 3 left out on the phone because the desktop run covers them. Both smoke checks ok |

`e2e` plays the screens in a real Chrome at desktop and phone size, each test with its own people and its own parcels: the way from the start page to the stamp, four languages by typing only, a courier that gives no clear answer, STOP in bad moments, two operators who take over at the same time, two visitors who must not see each other's parcels, and every page by keyboard. Any error in the console and any request to another server fails the test. Safari, Firefox, real phones and screen readers have not been tried.

### Which checks a change needs

A full run of every gate takes about half an hour. So it is not the answer to every small change.

| Change | Run on this computer |
|---|---|
| Documents, stored results | `check` |
| Tests or tools | `check` and the tests of that part |
| A small change in `app/`, for example words, texts or one rule | `check`, the tests of that part, and for language or decisions also `eval` and `eval-dev` |
| Bookings, the job queue, the call limit, STOP, encryption or the database schema | Also `faults`, `leak-test` and `matrix` |
| The screens | Also `e2e` |
| Before a release, or at the end of a phase | Everything, once, after all reviews are finished |

CI runs its own checks on every pull request. If a small change follows a full run, do not repeat the run. Name the version of the full run, the change after it, and what ran on the new code. Never write that a check passed on a version where it did not run.

Database tests need a real Postgres. If it is missing they fail, they do not skip. The latest results of the evaluation are in [eval-report.md](eval-report.md), those of each phase in [HANDOFF.md](HANDOFF.md).

## Limits

- The screens were checked in Chrome on one computer, against our simulated courier. They have not been used with the sandbox, on a deployed host or by a customer yet.
- Staff sign in through the API only. The approved design has no sign-in page.
- The desk covers every word that it does not know, so that no name or address can slip out. A harmless new word is covered too.
- One process and one worker by design. See [ARCHITECTURE.md](../ARCHITECTURE.md).
- A free host sleeps when idle, so the first request can be slow.
- The TMS allows 30 calls a minute per key. We stop at 28.
- Webhooks were tested against our fake only. The real payload has not been seen.
- Hinglish, Hindi and Tamil texts and word lists were written by AI. No native speaker has checked them yet.
- The masking hides what it recognises. A name or place that we do not know, written in lower case or in Hindi or Tamil script without a hint, can reach the AI provider. The free tier of Gemini may use inputs to improve Google's products. See [decision 41](decisions.md). `AI_ENABLED=false` sends nothing.
- There is no way yet to send a real customer their link. That needs a channel such as WhatsApp. Demo and judge chats do not need one.
- New demos are limited for everybody together. A limit for each network address is built but off, because it needs a check on the deployed host first. Until then somebody could use up the places for ten minutes.
- A demo ends when its visitor leaves. It stores at most 300 messages.
- An unclear message is asked about once, then a person takes over. If somebody only refuses days, we ask up to three times which day suits. The rules do not understand everything.
- If a booking may have reached the TMS and no read shows it, a person has to look there. They can have the parcel read again, but no button lifts the lock without proof. See [decision 63](decisions.md).
- A reminder does not check again whether the customer opted out at the courier meanwhile. The first message and every booking do. See [decision 37](decisions.md).
- The free AI plans can be slow, busy or used up. The rules then answer alone. Results with and without AI are in [eval-report.md](eval-report.md).
- The daily limits of the free AI providers are restored from the database a moment after a start. A message in that moment may ask a provider that is used up. It then refuses, and the rules go on alone.
- Pilot data is private and not included. Tests use synthetic data created in code.
