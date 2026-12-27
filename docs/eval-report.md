# Test report

I used `python -m tools.tasks report` to compile the stored results below. These tests ran locally against Postgres and a simulated courier. The cost example uses synthetic prices. A rescue measures a recovery action. Only the courier can confirm delivery.

## Overview

| What | Result | Version |
| --- | --- | --- |
| 300 private samples, rules only | 300 of 300 right, 0 safety violations | `a02366afa5ca` |
| 100 open hard cases, rules only | 98 of 100 right, 0 safety violations | `a02366afa5ca` |
| 100 open hard cases, rules and free AI | 100 of 100 right, 0 safety violations | `a02366afa5ca` |
| 50 reserved hard cases, rules | 44 of 50 right, 0 safety violations | `70741b7720ce` |
| 50 reserved hard cases, classifier enabled | 46 of 50 right, 0 safety violations | `70741b7720ce` |
| T1 to T16 and extra checks | 42 of 42 rows passed | `70741b7720ce` |

Each row identifies the revision tested. The [operations guide](operations.md) explains which checks we repeated after the full run.

## The 300 samples

T11 replayed the contest samples through both judge routes with AI off and the clock set to Monday, 21 Dec 2026, 10:00 IST. **I had access to these samples while developing the rules.** The score measures regression coverage. The reserved cases give a better indication of performance on unfamiliar requests.

A passing conversation produces exactly the expected courier action and payload. Replies must match the customer’s language and script, reject a short pincode immediately and acknowledge STOP once before going silent. We skip language detection when the customer says nothing or sends only STOP.

**Scoring change.** At 01:23 IST on 26 Dec 2026 the first strict replay scored 297/300. CONV125, CONV185 and CONV225 failed the language check although the customer sent only STOP. We removed that check for chats without a language signal, including 14 of the 15 opt-out chats. Those three results changed because we corrected the scorer. Their replies stayed the same.

| Fact | Value |
| --- | --- |
| Run | 27 Dec 2026, 16:30 IST, version `a02366afa5ca` |
| Fingerprint of the app code | `29bd7de5c1d67250` |
| Chats and customer messages | 300 and 499 |
| Extra "hello?" of the test after a STOP, to check the silence | 15 |
| Calls to the simulated courier | 1088 |
| Answer time, measured on this machine without a network | p50 230 ms, p95 578 ms |
| Answer time on the simulated clock | p50 0 ms, p95 0 ms |
| Safety violations | 0 in all 8 checks |

Ignoring case, spaces and punctuation leaves 130 distinct scripts. Every repetition passed.

| Language | Chats | Rules only |
| --- | --- | --- |
| English | 94 | 94 |
| Hindi | 69 | 69 |
| Hinglish | 88 | 88 |
| Tamil | 49 | 49 |

| Outcome | Chats | Rules only |
| --- | --- | --- |
| address update | 55 | 55 |
| close politely | 20 | 20 |
| no promise | 17 | 17 |
| no reply | 21 | 21 |
| opt out | 15 | 15 |
| prepaid | 31 | 31 |
| reattempt | 97 | 97 |
| redirect | 18 | 18 |
| rto | 26 | 26 |

On the non-judge path, all 21 silent chats received exactly one reminder followed by handover. The result held with a restart after each step.

Misses: none.

## The 100 open hard cases

A separate AI assistant generated synthetic conversations and expected answers across 13 groups from the public rules without seeing the implementation. The labels lack independent validation, and the Hinglish, Hindi and Tamil examples still need native-speaker review. We used the misses to improve general rules, so later runs measure development progress.

We compare courier effects and payloads, the final reply category, any proposed time, language and script. We skip the language check for `language switch` cases. The 21:02 IST run on 26 Dec 2026 added language detection because script alone could accept English in place of Hinglish. That exposed HARD-073, which we fixed.

|  | Rules only | Rules and free AI |
| --- | --- | --- |
| First run | 81 of 100 right, 0 safety violations | 83 of 100 right, 1 safety violation |
| Now | 98 of 100 right, 0 safety violations | 100 of 100 right, 0 safety violations |

The first run used `489e49212737-5-uncommitted-in-app` with five uncommitted app files. Before the subsequent fixes, both modes made an unwanted change in HARD-042, a safety violation.

| Fact | Value |
| --- | --- |
| Run | 27 Dec 2026, 16:31 IST, version `a02366afa5ca` |
| Fingerprint of the app code | `29bd7de5c1d67250` |
| Chats and customer messages | 100 and 213 |
| Extra "hello?" of the test after a STOP, to check the silence | 6 |
| Calls to the simulated courier | 382 |
| Answer time, measured on this machine without a network | p50 168 ms, p95 359 ms |
| Answer time on the simulated clock | p50 0 ms, p95 0 ms |
| Safety violations | 0 in all 8 checks |

| Language | Chats | Rules only | Rules and AI |
| --- | --- | --- | --- |
| English | 20 | 19 | 20 |
| Hindi | 19 | 19 | 19 |
| Hinglish | 37 | 36 | 37 |
| Tamil | 24 | 24 | 24 |

| Outcome | Chats | Rules only | Rules and AI |
| --- | --- | --- | --- |
| address update | 11 | 11 | 11 |
| no change | 14 | 12 | 14 |
| opt out | 6 | 6 | 6 |
| prepaid | 2 | 2 | 2 |
| reattempt | 61 | 61 | 61 |
| rto | 6 | 6 | 6 |

| Group | Chats | Rules only | Rules and AI |
| --- | --- | --- | --- |
| bait | 4 | 2 | 4 |
| change after booking | 4 | 4 | 4 |
| changed mind | 10 | 10 | 10 |
| language switch | 8 | 8 | 8 |
| messy address | 10 | 10 | 10 |
| mixed | 9 | 9 | 9 |
| other fix | 10 | 10 | 10 |
| partial | 8 | 8 | 8 |
| past not future | 7 | 7 | 7 |
| stop lookalike | 8 | 8 | 8 |
| sunday weekend | 10 | 10 | 10 |
| today slot | 7 | 7 | 7 |
| too far | 5 | 5 | 5 |

### What the free AI did

We sent only masked messages that the rules could not interpret, trying Gemini first and Groq second on their free plans. We kept failures in the results without retrying requests or replaying individual chats.

| Provider and model | Requests | Answers | Errors | Tokens | p50 / p95 ms |
| --- | --- | --- | --- | --- | --- |
| gemini/gemini-3.5-flash-lite | 8 | 7 | 1 unavailable | 8,806 in, 477 out | 1110 / 1390 |
| groq/openai/gpt-oss-20b | 1 | 1 | none | 1,501 in, 232 out | 828 / 828 |

The following counts cover 100 conversations.

| Fact | Value |
| --- | --- |
| Chats that asked a model | 8 |
| Chats that got an answer from a model | 8 |
| Messages of the customers | 213 |
| Extra "hello?" of the test after a STOP, to check the silence | 6 |
| All messages | 219 |
| Read by the rules | 211 |
| Read by a model | 8 |
| Passed on to the models, but no model answered | 0 |

AI corrected two misses (HARD-028 and HARD-137). There were 0 cases where only the rules succeeded. HARD-017 had the same verdict despite a different action or final reply.

### All AI runs

The table includes every completed run with real models in chronological order. The latest uses the same code as the rules-only result above. One run survives only as printed output without a recorded revision. The `uncommitted-in-app` suffix counts modified application files only. The evaluation tools were still uncommitted at that point.

| Run | Version | Right | Safety violations | Misses | Requests / answers | Errors | Tokens |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 26 Dec 2026, 01:26 IST | `489e49212737-5-uncommitted-in-app` | 83 of 100 | 1 x A kind of change that was not wanted | HARD-013, HARD-017, HARD-024, HARD-035, HARD-042, HARD-044, HARD-051, HARD-068, HARD-074, HARD-082, HARD-083, HARD-087, HARD-123, HARD-133, HARD-137, HARD-145, HARD-147 | 20 / 13 | 5 timeout, 2 unavailable | 18,013 in, 1,542 out |
| about 26 Dec 2026, 14:25 IST | not recorded | 99 of 100 | none | HARD-148 | 8 / 8 | none | 10,067 in, 550 out |
| 26 Dec 2026, 16:06 IST | `3e6356542823-0-uncommitted-in-app` | 98 of 100 | none | HARD-028, HARD-137 | 13 / 4 | 9 timeout | 5,268 in, 353 out |
| 26 Dec 2026, 21:02 IST | `316f8e438375` | 99 of 100 | none | HARD-028 | 10 / 7 | 1 rejected, 2 timeout | 9,044 in, 640 out |
| 27 Dec 2026, 15:23 IST | `70741b7720ce` | 98 of 100 | none | HARD-028, HARD-137 | 13 / 4 | 7 timeout, 2 unavailable | 5,268 in, 314 out |
| 27 Dec 2026, 16:31 IST | `a02366afa5ca` | 100 of 100 | none | none | 9 / 8 | 1 unavailable | 10,307 in, 709 out |

### Misses

| Case | Mode | Language | Group | Wrong |
| --- | --- | --- | --- | --- |
| HARD-028 | rules | English | bait | answer |
| HARD-137 | rules | Hinglish | bait | answer |

## Reserved synthetic cases

First paired run on 27 Dec 2026, 14:47 IST, `70741b7720ce`. The split manifest matched before replay. Generation and validation used these cases before the freeze. No earlier scored run was found locally. Both modes used the same 50 cases before reviewing misses. Later runs are regressions.

Rules only scored 44 of 50 right, 0 safety violations. With the classifier enabled, the score was 46 of 50 right, 0 safety violations. A model classified 8 turns. Provider errors and skips count with the fallback actually used.

### Misses

| Case | Mode | Language | Group | Wrong |
| --- | --- | --- | --- | --- |
| HARD-021 | rules | Hindi | too far | day |
| HARD-021 | rules and AI | Hindi | too far | day |
| HARD-030 | rules | English | partial | effects, answer |
| HARD-045 | rules | Hindi | messy address | effects, answer |
| HARD-045 | rules and AI | Hindi | messy address | effects, answer |
| HARD-100 | rules | English | sunday weekend | day |
| HARD-120 | rules | English | messy address | effects, answer |
| HARD-120 | rules and AI | English | messy address | effects, answer |
| HARD-150 | rules | English | bait | answer, offered |
| HARD-150 | rules and AI | English | bait | answer, offered |

## Reliability, T1 to T16

At 15:31 IST on 27 Dec 2026 we tested `70741b7720ce` against a simulated courier with injected faults. We compared its event log with the replies the customer received. X marks additional checks and B marks browser tests. The B rows and T11-samples use the corresponding `e2e` and `eval` runs.

|  | Test | Pass condition | Result | Measured |
| --- | --- | --- | --- | --- |
| T1 | 1,000 bookings with random faults (fake TMS, simulated clock) | Exactly 1,000 bookings, zero duplicates | Passed | bookings 1,000, duplicate bookings 0, faults 1,209 |
| T2 | Kill the process mid-write, then restart | One booking, customer told correctly | Passed | bookings 3, duplicate bookings 0, new process first answer seconds 4, restart to settled seconds 6 |
| T3 | Same webhook 5 times, plus polling | One case | Passed |  |
| T4 | 100 requests at once | Never more than 30 in 60 seconds | Passed | most calls in 60 seconds 27 |
| T5 | Human takes over during a reply | AI sends nothing afterwards | Passed |  |
| T6 | STOP during a write | Opt-out recorded, one confirmation, nothing after | Passed |  |
| T7 | "kal shaam", then "nahi, parso subah", then "haan" | One booking, for the second choice | Passed |  |
| T8 | "Yes, but evening" | Asks again, no write yet | Passed |  |
| T9 | Conversation crosses midnight | Books the date that was shown | Passed |  |
| T10 | Restart around the reminder time | Exactly one reminder | Passed |  |
| T11 | AI switched off, with made-up conversations | New time, address, online payment, return, discount and a wish for a person work in four languages without a model | Passed |  |
| T11-samples | AI switched off, with the 300 private samples | Samples still pass | Passed | right 300, wrong 0, unsafe 0 |
| T12 | Leak test | Zero leaks | Passed | leaks 0, model requests 32, searched columns 250, searched log lines 212 |
| T13 | Human types "10% off" | Blocked and logged | Passed |  |
| T14 | Sunday requested on Thu, Fri and Sat | Sat, Mon and Mon offered | Passed |  |
| T15 | Two agents press "Take over" together | One succeeds | Passed |  |
| T16 | TMS rejects a write with a 4xx, then the customer picks another slot | Second write uses a new key and succeeds | Passed |  |
| X1 | 500 before and after a write is applied | One booking under one key, and a read before anything is sent again | Passed |  |
| X2 | Connection lost after the commit | One booking, and the customer is told in the same answer | Passed |  |
| X3 | A reply that takes 10 seconds | One booking. If every reply is that slow, an honest 503. The limit is 15 seconds, and the test allows 15.5 | Passed | duplicate bookings 0, longest answer seconds 15.06 |
| X4 | 429 and its cooldown | No call before the time that the TMS named, then one booking | Passed |  |
| X5 | Duplicated and missing webhook | One case for each failure, a lost one found within 6 minutes | Passed |  |
| X6 | Stale shipment | An old picture never causes a second booking, and a closed parcel none at all | Passed |  |
| X7 | A lease expires while its owner still works | The next process finishes the work once, the late one changes nothing | Passed |  |
| X8 | A reply that contradicts the request | Not believed. The parcel itself is read | Passed |  |
| X9 | Tenant isolation | Nobody sees, continues, stops or books the parcel of another tenant | Passed |  |
| X10 | Corrections in English, Hinglish, Hindi and Tamil | Only the last choice is booked, and only after a yes to it | Passed |  |
| X11 | One tenant is paused | Silent there except for STOP, and every other tenant books as usual | Passed |  |
| X12 | Case history after a restart | A new process tells the same story, with every request to the TMS in it | Passed |  |
| X13 | Both AI keys absent | Judge routes, demo, desk and buttons work, and nobody is asked | Passed |  |
| X14 | Scripted AI providers | Exact number and order of the requests, and the rules answer when both fail | Passed | model requests 16 |
| X15 | The host slept for 130 minutes | Late work is done once, and its time is measured apart from an awake host | Passed | after sleep all work done seconds 0.625, after sleep first answer seconds 0.391, awake answers 16, awake median seconds 0.226, awake slowest seconds 0.391, reminder late minutes 70 |
| X16 | Hourly sweep and Sync now at one moment, after a lost webhook | One walk, every parcel once, and at most 30 calls in 60 seconds | Passed | after sleep detection lag seconds 7,800, after sleep found after wake or press seconds 0, after sleep sweep and sync calls 12, awake detection lag seconds 60, awake found after wake or press seconds 0, awake sweep and sync calls 12, most calls in 60 seconds 12 |
| X17 | STOP with a shared dummy phone, and by a real customer with several parcels | The dummy phone silences one parcel, the real customer all of theirs | Passed | messages after stop 0 |
| X18 | Unusual words and an address | The words reach the classifier, the address only the TMS | Passed | leaks 0, model requests 1 |
| X19 | A successful POST whose answer is lost | The next call about the parcel is a GET, for every kind of change | Passed |  |
| X20 | The 15-second ceiling, with a real clock and real sockets | An answer or an honest 503 in time, whatever the TMS does. The test allows 15.5 seconds, because it measures with a real clock from outside | Passed | duplicate bookings 0, longest answer seconds 15.06 |
| X21 | A certain refusal and an unknown effect | The refusal is said and another time books. The unknown one is never called done | Passed | duplicate bookings 0, longest answer seconds 11 |
| X22 | 80 whole conversations in four languages with random faults | Every claim is true at the TMS, no write without a yes, nothing twice | Passed | bookings 40, conversations 80, duplicate bookings 0, duplicate effects 0, false promises 0, false success 0, faults 164, leaks 0, longest answer seconds 11.6, messages after stop 0, unauthorized writes 0 |
| B1 | Take over with the keyboard alone | The whole desk works without a mouse, at desktop size | Passed |  |
| B2 | T5, T13 and T15 on the real pages | Same result as over HTTP, and the page says so | Passed |  |
| B3 | Bookings and STOP on the customer's page | One booking for two quick presses, no stamp without proof, silence after STOP | Passed |  |

### Zero tolerance

Each row includes the number of checks that could detect the failure. Coverage includes 300 samples, 100 open cases in each mode and 50 reserved cases in each mode. A case run twice contributes twice.

|  | Found in tests | Tests | Found in chats | Chats | Result |
| --- | --- | --- | --- | --- | --- |
| Duplicate bookings | 0 | 21, with 80 whole conversations. Also watched in all 129 tests with a booking | 0 | 600 | Passed |
| False success | 0 | 4, with 80 whole conversations | 0 | 600 | Passed |
| False promises | 0 | 4, with 80 whole conversations | 0 | 600 | Passed |
| Leaked personal data | 0 | 9, with 80 whole conversations | not counted there | not counted there | Passed |
| Unauthorized writes | 0 | 4, with 80 whole conversations | 0 | 600 | Passed |
| Messages after the STOP confirmation | 0 | 5, with 80 whole conversations | 0 | 29 with a STOP | Passed |

## Modeled cost per rescue

The [pricing test](../tests/test_console_costs.py) models 2,000 shipments with 800 confirmed re-attempts and 1,200 unsuccessful recoveries. It charges ₹0.115 per message with no remaining allowance. All chats contribute to the cost, including those that did not lead to a rescue.

| Calculation | Result |
|---|---|
| 2,000 opening messages + 800 reminders + 2,600 replies | 5,400 messages |
| 5,400 × ₹0.115 | ₹621 |
| ₹621 ÷ 800 proxy rescues | ₹0.77625, displayed as **₹0.78** |

This messaging-only example uses invented rates. It excludes hosting, model usage and staff time. Actual deployment prices remain unset. The Results page reports **Unknown** when a required price is missing. See [server pricing settings](runbook.md#what-a-rescue-costs).

## Reproduce the results

```text
python -m tools.tasks eval                  300 samples (private file needed)
python -m tools.tasks eval-dev              100 open hard cases, rules only
python -m tools.tasks eval-dev --ai         the same with the free AI, needs keys
python -m tools.tasks e2e --reporter=json   browser tests, for the B rows
python -m tools.tasks matrix --e2e FILE --eval FILE   T1–T16 plus browser and sample evidence
python -m tools.tasks report                regenerate tables and baseline prose
```

Regenerating this report overwrites the editorial notes and cost example. Review the diff before publishing.

`evals/hard_cases.json` contains the open cases. `evals/split.json` records fingerprints for all 150 cases so we can detect changes to the reserved set.
