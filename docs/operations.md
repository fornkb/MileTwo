# Operating and testing the service

Run commands from the repository root.

## Setup

You need Python 3.12, [uv](https://docs.astral.sh/uv/) 0.11 or newer, Node 22.12 or newer, and Docker. GNU Make is optional.

```powershell
python -m tools.tasks setup
python -m tools.tasks build
python -m tools.tasks dev
```

Open http://127.0.0.1:8000. The `dev` task starts local Postgres and applies migrations without an `.env` file. For custom settings and instructions to generate secrets, copy [.env.example](../.env.example) to `.env`.

| Command | What it does |
|---|---|
| `python -m tools.tasks check` | Lint, format, types and the private-file guard |
| `python -m tools.tasks test` | All Python and web tests, against an isolated Postgres database |
| `python -m tools.tasks e2e` | Exercise visitor, customer and operator flows in Chrome at desktop and mobile widths. Uses the app server and a simulated courier. Build `web/` first |
| `python -m tools.tasks faults` | 1,000 bookings with random faults, a killed process, real time limits. About five minutes |
| `python -m tools.tasks eval` | Replay 300 private sample chats through the judge routes, rules only. Prints counts, never text |
| `python -m tools.tasks eval-dev` | Run the 100 open hard cases, rules only. `--ai` adds real requests to the free models and keeps each result. This command excludes the 50 reserved cases |
| `python -m tools.tasks matrix` | Run T1–T16 and the additional reliability checks. Missing evidence counts as "not run" |
| `python -m tools.tasks report` | Write [eval-report.md](eval-report.md) and `results/` from stored results. Review the diff to preserve the hand-written cost example |
| `python -m tools.tasks release --ai` | From a clean commit with private samples, run lock, lint, build, image and outage checks, Python, web, simulated desk, leak, samples, open evaluation, browser and full matrix. The matrix runs the fault tests. Omit `--ai` for rules only. No push, deploy or real courier access. Logs and exit codes stay under `private/runs/release/` |
| `python -m tools.tasks eval-holdout` | Explicit one-time paired run with verified free providers. Requires the frozen commit and local reserved file. Checks the split and saves the first result under `private/runs/eval-reserved/`. Even an interrupted run counts as exposure. Use `--regression` only for a labeled repeat |
| `python -m tools.tasks leak-test` | Capture every AI request, log line and readable column and search them for personal data |
| `python -m tools.tasks migrate` | Upgrade the database in `DATABASE_URL` |
| `python -m tools.tasks smoke` | Boot the local image, disconnect the database and verify recovery |
| `python -m tools.tasks smoke --url https://...` | Read-only checks of a deployed address |
| `python -m tools.tasks probe E1` | Repeat a TMS experiment. Writes need `--allow-sandbox-writes` |
| `python -m tools.tasks write-check --allow-sandbox-writes` | Book, STOP and return on the sandbox, with parcels it creates |
| `python -m tools.tasks smoke-eval --allow-sandbox-writes` | Exercise the judge routes against the sandbox for booking, address, payment, return, STOP, errors, restart |
| `python -m tools.tasks smoke-desk --fake` | Exercise two visitors, a customer and an operator against a local simulated courier |
| `python -m tools.tasks smoke-desk --allow-sandbox-writes` | Repeat the desk scenarios against the courier sandbox |
| `python -m tools.tasks profile` | Check the pilot data claims from local files |

`eval` needs the private sample file, and the browser rows of `matrix` need the report of `e2e`. In a clean checkout both are missing, and the report says so.

Pass the browser report to `matrix` with `--e2e FILE` and the sample report with `--eval FILE`. See `python -m tools.matrix --help` for details. Run `build` before local `smoke`.

The local checks run on Windows. CI runs checks, tests, an image build and a smoke test on Linux. With GNU Make, use `make test` or pass options with `make eval-dev ARGS="--ai"`. See [release handoff](HANDOFF.md) for the deployed revision and separate live probes.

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

**Current release.** Render deployed `db99750c3aef` at 22:10 IST on 27 Dec 2026. [CI](https://github.com/fornkb/MileTwo/actions/runs/52137997254) passed 11/11. The hosted Chrome checks passed on desktop and in phone emulation. At 22:22 IST the read-only smoke check passed 14/14 and both judge routes returned 422 for empty requests. The eight hosted judge scenarios passed on `f9fbf17f9f82`. The later frontend changes left the server unchanged. See [release checks](release-checks.md) for exact coverage.

**Earlier checks.** The full local sequence on `70741b7720ce` stopped at the Python tests. We ran the remaining gates separately, including 42/42 matrix rows. After the masking change, late keypad STOP fix and test corrections, we repeated affected checks, the leak scan and the sample and open evaluations. The reserved scores still describe the frozen revision. Commit `f9fbf17f9f82` published the measured results and passed all 11 CI jobs. Commit `4916ba4` isolated two tests from background polling. The following Phase 6 numbers are historical.

`test` covers configuration, encryption, the call limit, every write failure we know, reading 2,000 events with a restart in between, a host that slept, competing workers and database outages. It plays customers through the two judge routes: corrections, a changed yes, midnight, Sundays, a refused slot, two quick messages, a change of mind, STOP in every state and during a write, wrong keys and parallel requests. About 4,600 small tests in four languages check how messages are read. `faults` runs the long cases:

The Phase 6 full run was on 316f8e4. After it, d2d0df6 changed language detection for two short replies. That revision passed check, build and 4,688 language and evaluation tests.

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

`e2e` runs Chrome at desktop and mobile widths with isolated visitors and parcels. It covers the path from the start page to the receipt, typed replies in four languages, uncertain courier results, STOP races, competing takeovers, visitor isolation and keyboard navigation. Console errors and cross-origin requests fail the local suite. Safari, Firefox, physical phones and screen readers remain untested.

### Which checks a change needs

The full suite takes about half an hour. For smaller changes, use the checks below.

| Change | Run on this computer |
|---|---|
| Documents, stored results | `check` |
| Tests or tools | `check` and the tests of that part |
| A small change in `app/`, for example words, texts or one rule | `check`, the tests of that part, and for language or decisions also `eval` and `eval-dev` |
| Bookings, the job queue, the call limit, STOP, encryption or the database schema | Also `faults`, `leak-test` and `matrix` |
| The screens | Also `e2e` |
| Before a release, or at the end of a phase | Everything, once, after all reviews are finished |

CI runs its own checks on every pull request. If a small change follows a full run, do not repeat the run. Name the version of the full run, the change after it, and what ran on the new code. Never write that a check passed on a version where it did not run.

Database tests fail if Postgres is unavailable. The latest results of the evaluation are in [eval-report.md](eval-report.md), those of each phase in [HANDOFF.md](HANDOFF.md).

## Limits

- The automated browser tests use Chrome and a simulated courier. See the [release handoff](HANDOFF.md) for hosted observations. We have no real customer results.
- Staff sign in through the API only. The approved design has no sign-in page.
- The desk hides unfamiliar words and can hide harmless words too. Check the masked preview before sharing evidence.
- One process and one worker by design. See [ARCHITECTURE.md](../ARCHITECTURE.md).
- A free host sleeps when idle, so the first request can be slow.
- The TMS allows 30 calls a minute per key. We stop at 28.
- Webhooks were tested against our fake only. The real payload has not been seen.
- Hinglish, Hindi and Tamil texts and word lists were written by AI. No native speaker has checked them yet.
- The masking hides what it recognises. A name or place that we do not know, written in lower case or in Hindi or Tamil script without a hint, can reach the AI provider. The free tier of Gemini may use inputs to improve Google's products. See [decision 41](decisions.md). `AI_ENABLED=false` sends nothing.
- There is no way yet to send a real customer their link. That needs a channel such as WhatsApp. Demo and judge chats do not need one.
- New demos are limited for everybody together. A limit for each network address is built but off, because it needs a check on the deployed host first. Until then somebody could use up the places for ten minutes.
- A demo lasts up to six hours. Explicit sign-out ends access early. Closing a tab is different from signing out. The limit is 300 messages, with STOP still honored. Expiry does not erase database records.
- An unclear message is asked about once, then a person takes over. If somebody only refuses days, we ask up to three times which day suits. The rules do not understand everything.
- If a booking may have reached the TMS and no read shows it, a person has to look there. They can have the parcel read again, but no button lifts the lock without proof. See [decision 63](decisions.md).
- A reminder does not check again whether the customer opted out at the courier meanwhile. The first message and every booking do. See [decision 37](decisions.md).
- The free AI plans can be slow, busy or used up. The rules then answer alone. Results with and without AI are in [eval-report.md](eval-report.md).
- The daily limits of the free AI providers are restored from the database a moment after a start. A message in that moment may ask a provider that is used up. It then refuses, and the rules go on alone.
- Pilot data is private and not included. Tests use synthetic data created in code.
