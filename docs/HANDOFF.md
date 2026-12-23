# Handoff

Newest first.

```text
Phase 2 | 23 Dec 2026 IST | PARTIAL: local gate, Linux run and sandbox write check pass, no live deployment | fe57ba7 on branch phase-2-durable-writes, not pushed
Scope: tenants, encrypted cases, contacts, one STOP resolver, outbox with verification and reconciliation, TMS client, shared call limiter, NDR walk, tail check, webhook, durable jobs, wake recovery, pincode cache, faulty fake TMS. Files: app/{core,safety,outbox,ingest,jobs,tms}, app/services.py, app/worker.py, fake_tms, tests, tests/faults, tools/write_check.py.
Schema: revision 0003. 0002 adds 18 tables, 0003 gives each parcel one owning tenant per TMS key. Config: no new names. WEBHOOK_SECRET and TMS_API_KEY are now used. Without APP_ENCRYPTION_KEY, PHONE_HASH_SECRET and TENANT_HASH_SECRET nothing is stored.
Interfaces: app/outbox/enqueue.py enqueue_confirmed(engine, keyring, clock, Confirmation, gate). app/outbox/dispatch.py Dispatcher.run(id, lane, seconds) -> Settlement. app/outbox/settle.py take_outcome. app/safety/suppression.py is_suppressed, record_stop. app/core/proposals.py put_proposal. app/jobs/silence.py opener_delivered, cancel_silence_jobs. app/services.py builds them all. tests/world.py shows a full flow.
Checks: check ok | test 420 Python + 4 web passed | faults: T1 1,000 bookings in four parts, about 1,200 faults, 0 duplicates, 1,000 messages, and the same with all 1,000 in one database (FAULT_KEYS=4, 4 minutes). T2 1 booking, 1 message. T4 at most 28 calls in 60 s. Real clock at most 15.1 s | migrate ok, twice, on an empty database | build ok, 67 app files, no private files | smoke 21 of 21, 78 MiB used | the same tests plus T2 and T4 pass on Linux in python:3.12-slim-bookworm. The one-database T1 and the second sandbox check ran on 6d85bfc. Since then only the webhook hint code changed.
Sandbox: write-check on 23 Dec 02:28 IST (23 calls) and again after the fixes at 10:42 IST (21 calls), 4 synthetic NDRs each. Booking, booking with a lost reply, prepaid, STOP and return all settled. First receipt: re-attempt 24 Dec evening, one REATTEMPT_SCHEDULED in the timeline. Table in docs/tms-findings.md.
Live: none. Blocker: no Render or Supabase account. So staging migration, readiness and proxy log redaction are unrun.
Not run: E5 Sunday inside the window (possible from Thu 24 Dec), E11 natural 429 (none seen), E13 webhook payload (needs a public HTTPS endpoint). CI has not seen this branch.
Open risks: a second NDR for one AWB was never seen on the sandbox, so its shape is assumed. The webhook payload is assumed. A new TMS_API_KEY makes a new tenant and does not carry STOP records over. There is no key rotation. Demo and judge tenants spread STOP by customer ID only.
Deferred: routes for Sync now and public demo refresh, because neither staff login nor demo sessions exist yet. The functions exist and refuse other tenants. Openers are queued only for opted-in tenants, and phase 4 sends them.
For phase 3: callers of record_stop must retry on a deadlock or lock timeout. A demo parcel must be imported right after it is created, or the pilot walk may take it.
Next session: phase 3. Gate: python -m tools.tasks check, test, faults. Read app/outbox/enqueue.py, app/outbox/dispatch.py, app/core/rules.py, app/api/eval_hooks.py, tests/world.py. Keep public eval off until its own gate passes.
Walkthrough: main decision is that after any doubt only a fresh read proves a booking. Real failures: a review showed that a STOP during the wait for a call slot did not prevent the booking. Now the slot comes first and the checks last. T1 left 2 to 21 of 1,000 bookings with a person, and we first blamed busy keys. The cause was the test: its clock ran on while the database worked. Decisions 20 to 27 tell both stories. AI wrote the code, tests and docs, with helper agents for limiter and client, fake TMS, documents and two review rounds. Owner review of all of it is still needed.
```

```text
Phase 1 | 22 Dec 2026 IST | PARTIAL: local gate passes, no live deployment | 900d2d8 on main, content id dddc432923f0112e
Scope: config, clock, logs, health and readiness, leader lease, baseline migration, judge contract stubs, status page, Docker, compose, CI file, task runner, probe CLI, pilot profiler, small fake TMS, docs.
Schema: revision 0001, table recovery.worker_leases. Names added to the given env list: APP_ENV, HOST, DISPLAY_NAME, PUBLIC_URL, APP_REVISION, MIGRATE_ON_START, TENANT_HASH_SECRET, DEMO_SESSION_SECRET.
Checks: setup ok | migrate ok, twice | check ok | test 146 Python + 4 web passed | build ok, image 305 MB, 34 app files, no private files | smoke 21 of 21, 68 MiB used | gitleaks clean | workflow lint clean. Setup, check, test, build and smoke were run from a clean copy of the publishable files. The guard first failed there on two fake URLs in tests. Fixed, then check and those tests passed.
Pilot: tools.tasks profile -> 21 of 21 published claims reproduced, 0 invalid of 2,000 events and 300 conversations.
Probes: E1-E4, E6-E10, E12, E14-E16 observed. E5 observed except a Sunday inside the window (testable from Thu 24 Dec). E11 real 429 not seen, simulated only. E13 deferred, needs an authorized HTTPS endpoint. Schema and results: docs/tms-findings.md.
Live: none. Blocker: no Render or Supabase account connected. CI run 1 on 900d2d8 passed on Linux, 23 Dec: https://github.com/fornkb/MileTwo/actions/runs/51155717225
Missing for deployment: DATABASE_URL, APP_ENCRYPTION_KEY, PHONE_HASH_SECRET, TENANT_HASH_SECRET, DEMO_SESSION_SECRET, PUBLIC_URL. Missing for later phases: TMS_API_KEY, WEBHOOK_SECRET, GEMINI_API_KEY, GROQ_API_KEY, OPS_CONTACT.
Open risks: the TMS accepts a second booking, a re-attempt after RTO and past slots today, and replays a changed body under a reused key. Our code must prevent all four. Behaviour of a write that returns 500 is unknown. Render proxy timeout not measured.
Next session: phase 2. Gate: python -m tools.tasks check, then test. Read docs/tms-findings.md, app/db/lease.py, app/worker.py, app/tms/budget.py, fake_tms/app.py. The budget is in memory and must move to Postgres. The fake has no fault injection yet.
Walkthrough: main decision is a leased single worker. Every leader-only write added later must check its fence number. Real failure: Alembic keeps global state, so a threaded migration test corrupted itself. It now uses three real processes queued on one lock. AI wrote the code and docs. Owner review of all of it is still needed.
```
