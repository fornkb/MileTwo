# Handoff

I’ve reviewed the code, tests and documentation. The latest entry describes the deployed release. Earlier entries preserve the results, limitations and next steps recorded at the time.

```text
Phase 7 | 27 Dec 2026 IST | Deployed | db99750c3aef
Live https://phirse-ai.onrender.com | Render dep-dcojug0ae00c73f3limg | 22:10:18 IST | CI 52137997254 passed 11/11.
Frontend changes cover the start page, desk tickets, results and settings. No server changes since f9fbf17f9f82.
22:11–22:12 IST hosted Chrome checks passed 10/10 desktop and 6/6 phone emulation. No physical phone or native-language review.
22:22 IST smoke 14/14. Health 76 ms, readiness 148 ms. Database, schema and worker healthy. Both empty judge requests returned 422.
Local voice simulation only, no dialer or public callbacks. Release runner, first paired evaluation, masking and test fixes.
No schema or judge API changes. EVAL_HOOKS_ENABLED remains on for this service. Blueprint Auto Sync verified off.
70741b7720ce release --ai stopped at tests. Remaining checks ran separately. See docs/release-checks.md for failures and retries.
Matrix 42/42, browser 111 passed and 3 skipped, local sandbox judge 10/10. First reserved run 44/50 rules, 46/50 AI.
a02366afa5ca samples 300/300, open 98/100 rules and 100/100 AI. No safety counter hits. Two reserved cases missed dates.
Earlier f9fbf17f9f82 deployment passed 8/8 hosted judge scenarios on a fresh key during a scoped demo pause. Confirmations median 0.50 s, max 2.27 s.
Those scenarios were not repeated on db99750c3aef. The earlier partial browser probe is documented in docs/release-checks.md.
After idle, 502s preceded recovery. Warm health 78 ms and readiness 101 ms at 20:06 IST. Both empty judge requests returned 422.
First scheduled GET /healthz returned 200 in 771 ms at 20:20:12 IST. The ten-minute schedule expires 31 Jan 2027 at 23:59 IST. Check readiness and free quotas separately.
See README, ARCHITECTURE, docs/release-checks.md, docs/eval-report.md and docs/ai-usage.md. Check the working tree with git status -sb.
Walkthrough covers lost writes, wrong dates, late keypad STOP and missed name masking. Codex and Claude Code assisted.
I’ll handle publication approval, the declaration, submission and interview. No submission has been made.
```

```text
Phase 6 live verification | 27 Dec 2026 IST | PASS for Phase 7 entry | bfe1eb31dd93
https://phirse-ai.onrender.com | Render dep-dco1tbt6e07s739dtqc0 | EVAL_HOOKS_ENABLED=true
Scope: deployment verification only. README, runbook, courier findings, AI log and handoff updated.
CI 11/11. Hosted smoke-desk 27/27. Local smoke-eval 10/10. Hosted smoke-eval 8/8 with a fresh tenant.
Final smoke --hooks-enabled 14/14. Both judge routes rejected empty requests with 422. Database, schema and worker ready.
Demo: Hindi asked for a corrected pin, Tamil requested payment confirmation, Hinglish accepted a stretched yes once, English declined a discount.
Hosted Gemini used once on ambiguous text. Groq returned a valid classification locally in 906 ms. Hosted failover unverified.
Tests screen showed rules 98/100 from 9d2c70094b3b. No new full evaluation. Reserved 50 remain sealed.
Results: zero rescues showed N/A. Five contacted and one rescue had no estimate without prices. Local cost tests 22/22.
Before enabling hooks, readiness took 30.969 s after 18 min idle and 0.093 s warm. Pending handover visible 0.7 s later, one reminder, zero writes.
Probe cleanup read the wrong settings field. Its isolated demo retains AI off and a 17-minute handover until expiry. No shared defaults changed.
Risk: a Blueprint sync can disable judge routes. Recheck after changes. Cold starts may exceed the judge's timeout.
Next: Phase 7. Verify the release revision, hosting budget and model settings before freezing and opening reserved cases.
Codex configured and tested the service. At this point release verification, the walkthrough and submission were still ahead.
```

```text
Phase 6 deployment | 27 Dec 2026 IST | PARTIAL
Render refused the initial PUBLIC_URL at startup on 8701b68. The Blueprint now sets the HTTPS origin and names the service phirse-ai.
Display name defaults to PhirSe in the app and browser. No schema or API changes.
Local checks passed, including 59 configuration tests, 199 web tests and the web build.
Next, verify Render's assigned URL, one active service, readiness, demo, evaluation and cost display before Phase 7.
Live deployment unverified. Codex prepared the configuration.
```

```text
Phase 6 CI follow-up | 26 Dec 2026 IST | PARTIAL, deployment pending | app fingerprint 03b835207b5a13bf
Fixed address history after courier refresh and corrected the AI attribution test. See decision 91.
Scope: app/agent/{desk,records,store}, app/console/{case,timeline}, app/core/events, console case and offer tests.
Contract: offer events use correlation_id and changed_parts. No migration, public route or config change.
Checks: check passed, local Postgres suite for console cases, changes, offers, operator offers and agent model passed 110 tests.
Follow-up CI exposed a race in test_console_needs_slot. A courier refresh overwrote a test-only database edit.
The test now reads pending and paid states from the simulated courier. All 36 needs-slot and queue tests passed locally.
Full run remains on 316f8e4. Latest rules replays were on 9d2c700. See docs/eval-report.md for exact revisions.
Live: no deployment in this follow-up. Verify deployed console, report and costs before Phase 7.
Risk: legacy offers lack the comparison at proposal time. We cannot reconstruct old differences after a sync.
Next: see docs/runbook.md for deployment and the Phase 7 entry gate. Reserved set remains unopened in this follow-up.
Walkthrough: forced refresh reproduced the race. The offer now retains field names only. Rejected model replies keep local attribution.
Codex wrote and tested the changes.
```

```text
Phase 6 review | 26 Dec 2026 IST | PARTIAL, deployment pending | app 9d2c700, fingerprint 1340bffb82b93bad
Standalone stretched replies, rejected slots and Groq defaults. See decisions 89-90.
Changed app/language, app/agent, app/config.py, .env.example, tests, README and reports. No schema or API change.
GROQ_MAX_PER_MINUTE now defaults to 4. Existing overrides take precedence. Courier limits unchanged.
Targeted local checks on this code passed. 4,946 tests covered language, policy, AI providers and configuration.
eval 300/300, no-reply 21/21. eval-dev 98/100 rules only. Zero safety violations in both replays.
HARD-028 and HARD-137 still clarify instead of redirecting. Neither changes a shipment.
Full checks including 42/42 matrix and free AI 99/100 belong to 316f8e4. See docs/eval-report.md.
Live deployment and console verification pending. GitHub checks on 92ea7ef passed before this patch.
Next: finish the deployment checks in docs/runbook.md, then verify Phase 7 entry and freeze the candidate. Keep the 50 reserved cases sealed.
Walkthrough: a model supplied the same slot after a no. Compare the completed proposal with the refused time before using it.
Codex implemented and tested the changes. Native-language examples still need a fluent reviewer.
```

```text
Phase 6, evaluation | 26 Dec 2026 IST | PARTIAL: every local gate passed on 316f8e4. NOT deployed, so the deployed console is not checked | branch phase-6-evaluation
Scope: tasks eval-dev, matrix and report, 100 open and 50 reserved hard cases, a stricter replay, cost of a rescue, deployment guide, and fixes from four review rounds. Files: tools/{hard_eval,matrix,eval_report,play,score,version,replay}.py, evals/, app/{language,agent,console}, docs/runbook.md ("Deploy"), results/.
Schema: unchanged. Config: COST_ASSUMPTIONS, Gemini 3.5 Flash-Lite with the least thinking, region singapore in render.yaml. Decisions 82 to 88.
Checks on 316f8e4: check, build ok | test 7,925 Python and 199 web passed | faults ok, T1 1,000 bookings, 0 duplicates, T4 at most 27 calls in 60 s | leak-test 0 leaks | smoke ok | smoke-desk --fake 28 of 28 | e2e 111 passed, 3 skipped on the phone | matrix 42 of 42 rows.
After it, d2d0df6 changed two words in app/ ("hmm" and "ah" show no language). On that code: check, build, 4,688 tests of language and evaluation tools, eval 300 of 300, eval-dev 98 of 100 with a stricter check. The full run was not repeated, as requested.
Evaluation: 300 of 300 private samples (tuned on them, so no accuracy). Open hard cases 98 of 100 with rules only, 99 of 100 with real free AI (on 316f8e4), first run 81 and 83, there with one unwanted change by the AI path (fixed). All six zero-tolerance counts are 0. docs/eval-report.md, results/evaluation.json.
Misses left: HARD-028, and HARD-137 without AI. Two bait messages get "I did not understand" instead of our redirect. Nothing is booked.
Reserved 50 cases: never shown, scored or run. In two early runs eval-dev read the file only to compare fingerprints, now it cannot (decision 83). Run them ONCE in phase 7: python -m tools.hard_eval --release-reserved (add --ai for real models). Never tune on the result.
Frozen candidate: app/ of d2d0df6, fingerprint 981c041562eec546. After a change in app/, run what docs/operations.md, "Which checks a change needs", names, then report. No full run for small changes.
I left prices unset, so Results shows "Unknown". Numerator and denominator are checked against a known fixture in tests/test_console_costs.py.
CI: not run on GitHub yet for this branch. The two causes of the red run 51834332264 are fixed: made-up keys are listed in .gitleaksignore, and the unstable test of group 5/5 no longer depends on the speed of the machine.
NOT RUN LIVE: deployment, report and costs in the deployed console, this version on the sandbox, which pincodes the sandbox serves, a real sleep of the host, detection lag there. Also not run: Safari, Firefox, real phones, screen readers.
Open risks: free AI is slow (one run had 9 of 13 requests time out), the rules carry the result. No native speaker has checked Hindi, Hinglish or Tamil. AI wrote the hard cases and their expected answers, and no person has checked them.
Next: the owner creates the Render and Supabase accounts, then docs/runbook.md, "Deploy" (ask first). Then phase 7, first command: python -m tools.tasks check. Read docs/eval-report.md, tools/hard_eval.py, app/language/understand.py.
Walkthrough — An unfamiliar word can help identify intent without establishing consent (decision 88). A review caught a regression where “ok, waiting for it” triggered a return. The automated tests had missed it. AI helped write code, cases, tests and docs.
```

```text
Phase 5B integration | 25 Dec 2026 IST | PASS locally | source tree 8100b6e
Combined phases 2 through 5B onto main. Only documentation differs from the phase tip.
README covers the product. Operating notes and AI history moved to docs/operations.md and docs/ai-usage.md.
No runtime, schema or config changes.
Checks: python -m tools.tasks check and build passed, image guard checked 173 files.
Prior test and browser results below. No new deployment or live verification.
Publication: squash excludes unpublished ancestors containing coincident sample phrases.
Keep the original branches local. Start phase 6 from main, not a historical branch.
Next: python -m tools.tasks check, then test, build and e2e. See the screen handoff below.
Codex handled integration and documentation.
```

```text
Phase 5B, the screens | 25 Dec 2026 IST | PASS locally in a real browser against our simulated courier. NOT deployed, and the screens have not run against the sandbox | 24dcba4 on branch phase-5b-desk-backend, not pushed
Scope: start page, customer's side and own page, queue, case, results, tests page, settings, from the approved revision r2 (both checksums right). Files: web/src/{api,app,shared,start,chat,desk,results,tests,settings}, web/e2e, app/console/proof.py, app/language/ordinary.py, changes in app/{agent,api,console,ingest,jobs,language,outbox,safety}.
Schema: 0006_english_beside. Config: unchanged. API: proof, handed_over, why_code, mark, turn_on and turn_off are new fields. New task `e2e`, new CI job for it. Packages exactly as approved, plus @playwright/test for development. Decisions 65 to 81.
Checks on 24dcba4: check ok | build ok, 173 app files | e2e 111 passed, 3 skipped on the phone because the desktop run covers them | smoke ok | smoke-desk --fake 28 of 28 | leak-test 0 leaks | eval 300 of 300 private samples (tuned on them, so no accuracy), 0 safety violations | faults ok: T1 1,000 bookings, 0 duplicates, T4 at most 27 calls in 60 s, real clock at most 15.1 s. test: 7,300 Python and 198 web passed on a2e9f6b. After that only pages and documents changed.
T5, T6, T13, T15: tests/test_desk_races.py. In the browser too: T5, T13 and T15 in web/e2e/desk.spec.ts, STOP during a booking in chat.spec.ts.
Reviewer path: / -> "Try it as the customer" -> type "kal shaam ko" -> yes -> stamp -> "Operator desk". Two visitors never meet, staff see our own parcels only. Metric fixture: tests/test_console_metrics.py.
Measured: first chat of one visitor after 4.6 to 6.8 s, of three in the same moment 9 to 14 s. JavaScript of the start page 322 kB (104 kB with gzip), fonts 385 kB there. Our server does not compress.
Reviews: three reviewers found 44 points, the comparison with the pictures 23 differences. Left on purpose: a screen reader may read "Yes No" twice, chat bubbles have the line height of the preview, two extra time rows and counts on Results, 44 px touch sizes.
NOT RUN: deployment and live checks, the screens on the sandbox, real AI providers, the CI job for the browser, Safari, Firefox, real phones, screen readers, a page left open over midnight or through a computer's sleep.
Open risks: check on the host whether it compresses files. Staff sign in through the API only, r2 has no page for it. Hindi, Hinglish and Tamil words need a native speaker, also those added now. The courier's own answer to a booking can bring the stamp without a second read (decision 65).
History check at this revision found three synthetic phrases matching private sample turns in unpublished commits.
Next session: phase 6. Gate: this entry, then python -m tools.tasks check, test, build, e2e. It needs results/latest.json for the Tests page (app/console/reports.py). Read app/console/proof.py, web/src/api/desk.ts, web/e2e/world.ts.
Walkthrough — A single function determines what each receipt shows. A review caught a STOP on one parcel incorrectly marking another receipt CHECKED. I approved the design. AI assisted with implementation, tests and docs.
```

```text
Second audit, phase 5 server side | 25 Dec 2026 IST | PASS locally and on the sandbox. Phase 5B stays PARTIAL: no approved design, no screens, no live deployment | 106f309 on branch phase-5b-desk-backend, not pushed
Fixed: a refused or changed offer of a person can no longer be executed. A changed customer ID or phone suspends chat, link, offer and an unsent change until a person confirms the recipient. A message ID stands for its first content (409). Yes and No buttons carry their offer. Opt-outs that only the TMS knows are read before the first message. A change unsent for 30 minutes is cancelled. Judge chats end 14 days after their own last start. A yes in a language that the brand does not serve does not book. 503 while a result cannot be read. Drift checks have a time limit. CI runs the tests in five parts.
Added: "Verify now" for a doubtful change (reads only), history of all offers with a receipt, "Still needs a slot", customers who say that nobody came. The paired AI-on/off comparison belongs to phase 6 and was not built.
Schema: 0005_bound_consent. Config: unchanged. New routes: POST /api/desk/writes/{id}/verify, POST /api/desk/chats/{id}/confirm-recipient. New files: app/outbox/recheck.py, app/ingest/recipient.py. Decisions 62 to 64, changes in 32, 37, 54, 61.
For the screens: send offer_id with No as well as Yes, and `after` with a typed text. Show check_recipient, can_verify, needs_slot, attempt_disputed. payment_mode of a change is now "payment_link".
Checks on 106f309: test 7,207 of 7,208 Python passed in six groups side by side. The failed one is test_tms_limiter.py::test_real_time_window. Its group then passed twice (2,089 each time), but the test alone failed once more in ten runs. 4 web tests passed on 452dd27 | build ok, 132 app files | smoke ok | smoke-desk --fake 28 of 28 | faults ok: T1 1,000 bookings, 0 duplicates, T4 at most 28 calls in 60 s, real clock at most 15.1 s. On 452dd27, before one more text for the desk: check ok, leak-test 0 leaks, eval 300 of 300 private samples (tuned on them, so no accuracy), 0 safety violations.
Audit tests: 53 of its 57 pass. The other four: a second bare yes on the text-only judge route, our own address followed by a new failure (we disagree), a reused ID (now refused, the test does not expect the error), a 503 (we now read again at once and return the verified receipt).
Sandbox on 106f309, 18:38 IST: smoke-eval 10 of 10, 30 own calls. smoke-desk was only run against the fake.
Final review: three reviewers found 18 defects, all but one fixed with tests. The open one: a claim that nobody came can be missed when a question stands in the same sentence.
Open risks: test_real_time_window fails now and then on a busy machine (6 calls seen in 0.9 s, 5 allowed). Limiter and test are unchanged since 44f079d. In 238 measured rounds the limiter never counted more than 5, and none failed. A database answer that comes 0.2 s late gives the same picture, so that is the likely cause, not a proven one. The test was left as it is. A reminder does not check the TMS for an opt-out. A newer failure with another recipient suspends the old chat only after the evidence check. If a doubtful booking worked and that delivery failed too, only the TMS can sort it out. Everything open from phase 5B below still holds.
History check at this revision found three synthetic phrases matching private sample turns in unpublished commits.
Next session: 5A, the design conversation, then the screens of 5B. First command: python -m tools.tasks check, test. Read app/api/desk.py, desk_actions.py, chat.py.
Walkthrough — Consent binds one offer to one message and recipient. A review found that a queued refusal could arrive before dispatch yet fail to stop a booking. AI assisted with code, tests and docs.
```

```text
Fixes after the audit of phases 1 to 4 | 25 Dec 2026 IST | PASS locally for the five groups the owner chose. Phase 5B stays PARTIAL: no approved design, no screens, no live deployment | f98a10d on branch phase-5b-desk-backend, not pushed
Scope: (1) STOP wording in both directions, and no late answer after the acknowledgement. (2) A yes with another year, a wrong weekday, an hour outside the slot, "after 6 pm" or "but call me" shows the offer again, then a person. (3) A write that may have reached the TMS is never released by age or a later 4xx. It ends in REVIEW and stays locked. (4) The promise check stops a free order and a returned payment. (5) Spaced mail addresses, names before "mera naam hai", and phones with dots or slashes are hidden.
Files: app/language/{stop,understand,reader,dates,types}.py, app/agent/{policy,orchestrator,store,guess}.py, app/outbox/{dispatch,effects,settle}.py, app/safety/{promises,masking,outbound}.py, app/console/{queue,timeline}.py, their tests. New: tests/test_outbox_effects.py, tests/test_safety_masking.py.
Schema and config: unchanged. New reason in_doubt in the queue. Decision 61, and changes in 29, 33, 41, 42, 46.
Checks on f98a10d: check ok | test 6,976 Python + 4 web passed | faults ok: T1 1,000 bookings, 0 duplicates, T4 at most 28 calls in 60 s, real clock at most 15.1 s | leak-test 0 leaks | eval 300 of 300 private samples (tuned on them, so no accuracy), 0 safety violations | build ok, 129 app files | smoke ok | smoke-desk --fake 28 of 28. T4 failed once with a database pool timeout while the leak test ran beside it, then passed three times alone and in a complete second run.
Audit tests: 31 of its 42 failed before, 10 fail now. Seven are findings that wait, below. In three we disagree or it is by design: 503 while a result is unknown, our own address followed by a new failure, a second bare yes on the text-only judge route.
Sandbox on f98a10d, 03:04 to 03:09 IST: smoke-eval 10 of 10, 30 own calls. smoke-desk was not repeated on the sandbox, only against the fake.
Waiting, not fixed: a changed message with the same event ID, a "No" or "Yes" button without its offer or of an older one, a booking first sent after 30 minutes, judge chats after the tenant ended, brand languages, drift checks that can delay other background work, opt-outs that only the TMS knows (decision 37), a time limit for CI, one line in the runbook.
Open risks: no button lifts the lock of a doubtful booking, so the person acts on the TMS. Word lists can miss a new phrasing. Everything open from phase 5B below still holds.
History check at this revision found three synthetic phrases matching private sample turns in unpublished commits.
Next session: the waiting findings if wanted, else 5A, the design conversation, then the screens of 5B. First command: python -m tools.tasks check, test.
Walkthrough — An unchanged read may be stale, so unresolved cases go to staff. An audit test caught a privacy rule that stopped working when the stored name shared a word with “mera naam”. I selected the fixes. AI assisted with code, tests and documentation.
```

```text
Phase 5B | 24 Dec 2026 IST | PARTIAL: server side passes locally and on the sandbox. UI BLOCKED: no approved design (docs/ui-decisions.md is missing). No live deployment | 5ab376e on branch phase-5b-desk-backend, on top of phase-4-outcomes-ai, not pushed
Scope: demo and staff sessions, customer chat API, queue, case with timeline, handover card, take-over, offers by a person, give-back, change feed, metrics, settings, Sync now, demo parcels. No screens, components or styles. Files: app/console, app/agent/{desk,store,demo_limits}.py, app/api/{session,desk,desk_actions,chat,demo,ops}.py, tools/smoke_desk.py, tests/test_{api,console,desk}_*.
Schema: 0004 (desk_sessions, sync_runs). Config: STAFF_ACCESS and DEMO_TMS_API_KEY are now used, CLIENT_IP_HEADER is new and off. Decisions 52 to 60.
Access: a visitor gets an own demo tenant for 6 hours. Staff sign in with a personal code, see our own parcels and change only those. A customer has only the link to one chat. Everything else answers 404. Judge chats stay apart. Table in ARCHITECTURE.md.
Checks on 5ab376e: check ok | test 6,644 Python + 4 web passed, in six groups side by side | faults ok: T1 1,000 bookings, 0 duplicates, T2, T4 at most 27 calls in 60 s, real clock at most 15.1 s | leak-test 0 leaks | eval 300 of 300 private samples (tuned on them, so no accuracy), 0 safety violations | build ok, 129 app files | smoke 27 of 27, 89 of 512 MiB | smoke-desk --fake 28 of 28. T5, T6, T13, T15: tests/test_desk_races.py. All five reasons by typing and by button: tests/test_api_chat.py.
Sandbox on 5ab376e, 23:45 to 23:53 IST: smoke-desk 28 of 28 (five parcels ready in 2.5 s, refresh of them 62 s because it goes last), smoke-eval 10 of 10.
Metric fixture, counted by hand in tests/test_console_metrics.py: 9 parcels, 8 contacted (88.9%), 7 of 8 replied (87.5%), 5 of 9 resolved (55.6%), 2 of 8 rearranged (25.0%), 7 of 9 contacted in 30 minutes (77.8%), median failed attempt to end 50 min. Nothing to divide by gives N/A. Deliveries and cost say unavailable.
Reviewer path, API only: POST /api/demo/session, GET /api/desk/cases?tab=all, POST /api/demo/chats/{id}/link, write in the chat, GET /api/desk/cases/{case_id}, take-over, offers, yes in the chat, confirm. smoke-desk plays all of it.
NOT RUN: deployment and live checks (no Render or Supabase account), browser and mobile tests (no screens), real model providers (no keys), CI on phases 2 to 5.
Open risks: the demo limit per address is off until its header is checked on the host. No channel yet sends a real customer their link. Rows of ended demos stay in the database. Someone who leaves with chats open blocks them for others. Button labels in hi-Latn, hi and ta need a native speaker. Short Hindi dates typed back are not understood, the buttons work.
For the screens: key messages by seq, show STOP apart from the quick replies, send offer_id with a yes, treat "confirming" as not done, reload the case on 409. Phase 6 must put results/latest.json into the image and fill the Report model in app/console/reports.py.
Owner decision before pushing: three made-up phrases from phase 4 equal private sample turns and are still in unpushed local history.
Next session: 5A, the design conversation. Then the screens of 5B. Gate: docs/ui-decisions.md is APPROVED, then python -m tools.tasks check, test. Read app/api/desk.py, desk_actions.py, chat.py, demo.py.
Walkthrough — operator proposals pass through the same confirmation gate as automated proposals. Real failures: Sync now said "1 of 5 failed" when a parcel only waited for a free call. Two reviews found 15 defects, for example a message through an old link that was lost, and silence after a give-back. AI wrote code, tests and docs with three helpers and two reviewers.
```

```text
Phase 4 | 24 Dec 2026 IST | PARTIAL: local gate passes, no live deployment, no real model call | 8319100 on branch phase-4-outcomes-ai, not pushed
Scope: address, prepaid, return and desk actions, first messages, quiet hours, texts in app/templates.yaml, masked classifier (Gemini, then Groq, then rules), promise guard, doubtful STOP, sample replay, leak test. Files: app/{agent,ai,language,safety,outbox,jobs}, app/templates.yaml, tools, tests.
Schema: still 0003. Decisions 38 to 51 in docs/decisions.md.
Checks on 8319100: check ok | test 6,077 Python + 4 web passed | leak-test 0 leaks (788 AI requests to stand-ins) | eval 300 of 300 private samples (en 94, hi 69, hinglish 88, ta 49), 0 safety violations, slowest turn 738 ms. The rules were tuned on these samples: a development score, not accuracy.
Faults on 8319100: all parts pass. T1 1,000 parcels, 0 duplicates, 1,000 messages. T2 killed after the booking: 1 request, 1 booking. T4 at most 26 calls in 60 s. Real clock: at most 15.1 s. An earlier run found the Friday bug below.
Sandbox on 8319100: smoke-eval 10 of 10 at 12:25 IST, 31 own calls, longest answers start 1.25 s, booking 0.81 s, first answer after a restart 6.99 s. Two bookings were for Friday. E5 observed: Sunday inside the window gives 422 SUNDAY.
Image: build, image guard (103 files) and smoke pass on 8319100, 87 of 512 MiB.
Live: none. Blocker: no Render or Supabase account. Real model comparison NOT RUN: no provider keys, so both providers were only tested against stand-ins. Not run: E11, E13. CI has not seen phases 2 to 4.
Native-speaker review remains open for hi-Latn, hi and ta. Three made-up test phrases equal private sample turns. They are gone from the files but still in unpushed local history, so decide before pushing.
Open edges: two house numbers with one pincode ("22 Rose Villa, 14 Lotus Enclave, Pune 411045") are kept as one line, shown before saving. Lower-case unknown names can reach a model (decision 51). The guard also blocks true texts such as "nothing to pay" when a person at the desk writes them.
Next session: 5A design if not approved yet, else 5B. Gate: python -m tools.tasks check, test, faults. Read app/agent/policy.py, app/agent/orchestrator.py.
Walkthrough: rules decide, a model only fills a form, a person decides on doubt. Real failures: the promise guard read "delivery Fri 25 Dec" as "free delivery" and answered 500 to every Hinglish Friday booking. Unit tests missed it because their clock starts on a Tuesday, the real-time fault test found it. A "no" could lose a race with the worker and the booking was sent again. Two reviews found 17 defects.
```

```text
Phase 3 | 23 Dec 2026 IST | PARTIAL: local gate, Linux run and sandbox judge check pass, no live deployment | 9d9acd5 on branch phase-3-booking-eval, on top of phase-2-durable-writes, not pushed
Scope: rules that read messages in four languages, exact dates, chat state machine, versioned offers, confirmation gate, receipts, two judge routes, per-chat queue, take-back of a booking, smoke-eval. Files: app/{agent,language}, app/api/{eval_hooks,errors,middleware}.py, app/outbox/{dispatch,settle}.py, app/core/tenants.py, app/tms/limiter.py, tests/eval_world.py, tests/test_{agent,eval,language}_*, tools/smoke_eval.py.
Schema: no new revision, still 0003. Config: no new names. EVAL_HOOKS_ENABLED=true opens the routes and stays off by default. OPS_CONTACT is used in one text and may be empty.
Interfaces: Orchestrator.start(tenant, awb), .receive(conversation_id, text, source=, client_event_id=). understand(text) -> Understood. decide(chat, heard, saw=, received=, now=) -> Step, pure. ChatStore.look, apply, take_back. Services.agent holds it all.
Contract seen: start -> {"conversation_id", "messages": [{"text"}]}, message -> {"messages": [{"text"}]}, silent -> {"messages": []}, errors -> {"error": {"code", "message"}} with 401, 404, 422, 503 and Retry-After.
Checks: check ok | test 1,472 Python + 4 web passed | faults: T1 1,000 bookings, 1,220 faults, 0 duplicates. T2 also through the judge routes: killed after the booking, 1 request, 1 booking, receipt 6.3 s after the restart. T4 at most 28 calls in 60 s. Real clock: normal 0.4 s, lost reply 0.5 s, TMS too slow 503 at 15.1 s, then the receipt | Linux python:3.12-slim-bookworm: the same 1,472 plus T2, T4 and the real-clock tests pass | build ok, 83 app files | smoke ok, 81 MiB | gitleaks clean, with one made-up test key in history listed in .gitleaksignore. Image and sandbox ran on e2b7f4e. After it only tests changed.
Gate tests: T2 T6 T7 T8 T9 T14 T16 pass, see tests/faults/test_eval_t2_kill.py and tests/test_eval_{booking,stop}.py. AI off and restart, pool reconnect: tests/test_eval_recovery.py.
Sandbox: smoke-eval 13:07 IST with a fresh key, real clock, AI off, local process: 7 of 7. Receipt after a correction: Fri 25 Dec morning, one REATTEMPT_SCHEDULED. STOP: opted_out true, one acknowledgement, no booking. Longest answers: start 0.36 s, booking 0.39 s, STOP 0.19 s. First judge answer 3.0 s after a restart. Table in docs/tms-findings.md.
Live: none. Blocker: no Render or Supabase account. So the deployed judge check, real cold start, proxy timeout and proxy logs are unrun. CI has not seen phases 2 and 3.
Not run: E5 Sunday inside the window (possible from Thu 24 Dec), E11 natural 429, E13 webhook payload.
Open edges: "aaj aayega kya?" counts as a wish for today. "neighbour ko de dena" and "s t o p" are not understood. An opt-out that only the TMS knows is found at the read before a booking (decision 37). A yes sent while our offer travels through the network still counts. The queue is in memory, so a second process during a deploy relies on the version check. Hindi and Tamil texts need a native speaker.
For phase 4: address, prepaid, return and human wishes go to the desk today (_FOR_THE_DESK in app/agent/policy.py). Texts are in app/language/texts.py, not templates.yaml. Openers and outcomes for opted-in tenants are queued, not sent. A classifier may only fill Understood when `unknown` is set.
Next session: phase 4. Gate: python -m tools.tasks check, test, faults. Read app/agent/policy.py, app/agent/orchestrator.py, app/language/types.py, tests/eval_world.py.
Walkthrough — only explicit confirmation of a visible offer can authorize a booking. Real failures: two reviews found 13 defects, for example a double "haan" that booked a time nobody had seen, and a refused booking that was sent again after a lost request (decisions 29 and 33). The tests also filled the memory disk of the local Postgres. It first looked like a slow computer. AI wrote the code, texts, tests and docs, with helper agents for language, judge tests, sandbox tool and reviews.
```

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
Walkthrough — after an uncertain write, only a fresh courier read can verify the booking. Real failures: a review showed that a STOP during the wait for a call slot did not prevent the booking. Now the slot comes first and the checks last. T1 left 2 to 21 of 1,000 bookings with a person, and we first blamed busy keys. The cause was the test: its clock ran on while the database worked. Decisions 20 to 27 tell both stories. AI wrote the code, tests and docs, with helper agents for limiter and client, fake TMS, documents and two review rounds.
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
Walkthrough: main decision is a leased single worker. Every leader-only write added later must check its fence number. Alembic keeps global state, so a threaded migration test corrupted itself. It now uses three real processes queued on one lock. AI wrote the code and docs.
```
