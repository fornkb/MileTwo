# Handoff

Newest first.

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
