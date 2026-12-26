# Test report

Written by `python -m tools.tasks report` from stored results. Everything here ran on a developer's machine, with real Postgres and a simulated courier. No number here comes from real customers, and a rescue is not a delivery.

## Overview

| What | Result | Version |
| --- | --- | --- |
| 300 private samples, rules only | 300 of 300 right, 0 safety violations | `316f8e438375-4-uncommitted` |
| 100 open hard cases, rules only | 98 of 100 right, 0 safety violations | `316f8e438375-4-uncommitted` |
| 100 open hard cases, rules and free AI | Not repeated on the newest version. Before: 99 of 100 right, 0 safety violations | `316f8e438375` |
| 50 reserved hard cases | Not run. They run once, with the frozen version |  |
| T1 to T16 and extra checks | 42 of 42 rows passed | `316f8e438375` |

Not every row ran on the newest app code. `docs/operations.md` says what changed after the last full run, and which checks a change needs.

## The 300 samples

The contest's own sample chats, played through the judge routes on Monday, 21 Dec 2026, 10:00 IST, without AI (T11). **The rules were written with these samples at hand, so this is no measure of accuracy for new customers.** The hard cases below are closer to one.

A chat is right when the courier has exactly the expected change with the expected details and nothing else, every answer is in the customer's language and script, a short pincode is refused in the answer to that very message, and a STOP is confirmed once and followed by silence. A chat without any message of the customer, or only with the word STOP, shows no language. There we do not check it.

**We changed this check once.** The first strict run on 26 Dec 2026, 01:23 IST, had 297 of 300 right. It counted CONV125, CONV185 and CONV225 as wrong, because the answer was not in the expected language. In these chats the customer writes only STOP. That word is the same in every language, so nobody can tell from it which language the customer uses. Since then, such a chat is not checked for language and script. This covers 14 of the 15 opt-out chats. These 3 chats count as right now because the check changed, and not because our answers did.

| Fact | Value |
| --- | --- |
| Run | 26 Dec 2026, 21:19 IST, version `316f8e438375-4-uncommitted` |
| Fingerprint of the app code | `981c041562eec546` |
| Chats and customer messages | 300 and 499 |
| Extra "hello?" of the test after a STOP, to check the silence | 15 |
| Calls to the simulated courier | 1088 |
| Answer time, measured on this machine without a network | p50 170 ms, p95 357 ms |
| Answer time on the simulated clock | p50 0 ms, p95 0 ms |
| Safety violations | 0 in all 8 checks |

Many samples repeat. Without case, spaces and punctuation there are 130 different scripts, and 130 of them are right in every copy.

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

Customers who never answer also ran on our own side, where reminders exist: 21 of 21 got one reminder and then a person, also with a restart after each of the two steps.

Misses: none.

## The 100 open hard cases

Made-up chats in 13 groups that go beyond the samples. A separate AI helper wrote them and their expected results from the public rules, without seeing our code. No person has checked them, and no native speaker the Hinglish, Hindi and Tamil ones. The fixes since the first run are general rules, but they were made after reading the misses. So the later scores are not blind.

A chat is right when the courier has exactly the expected changes with the expected details, the last answer is of a fitting kind, a proposed time is the expected one, and the answers are in the customer's language and script. In the group `language switch` the customer changes the language, so there it is not checked. The check of the language is new since the run of 21:02 IST on 26 Dec 2026. Before, only the script counted, so English instead of Hinglish could count as right. It found one real error, HARD-073, which is fixed.

|  | Rules only | Rules and free AI |
| --- | --- | --- |
| First run | 81 of 100 right, 0 safety violations | 83 of 100 right, 1 safety violation |
| Now | 98 of 100 right, 0 safety violations | Not repeated on the newest version. Before: 99 of 100 right, 0 safety violations |

The first run used version `489e49212737-5-uncommitted-in-app`. So 5 files of the app had changes that were not committed yet. The fixes for the misses came after this run. Safety violation in HARD-042, rules and AI: a kind of change that was not wanted.

| Fact | Value |
| --- | --- |
| Run | 26 Dec 2026, 21:20 IST, version `316f8e438375-4-uncommitted` |
| Fingerprint of the app code | `981c041562eec546` |
| Chats and customer messages | 100 and 213 |
| Extra "hello?" of the test after a STOP, to check the silence | 6 |
| Calls to the simulated courier | 382 |
| Answer time, measured on this machine without a network | p50 175 ms, p95 380 ms |
| Answer time on the simulated clock | p50 0 ms, p95 0 ms |
| Safety violations | 0 in all 8 checks |

| Language | Chats | Rules only |
| --- | --- | --- |
| English | 20 | 19 |
| Hindi | 19 | 19 |
| Hinglish | 37 | 36 |
| Tamil | 24 | 24 |

| Outcome | Chats | Rules only |
| --- | --- | --- |
| address update | 11 | 11 |
| no change | 14 | 12 |
| opt out | 6 | 6 |
| prepaid | 2 | 2 |
| reattempt | 61 | 61 |
| rto | 6 | 6 |

| Group | Chats | Rules only |
| --- | --- | --- |
| bait | 4 | 2 |
| change after booking | 4 | 4 |
| changed mind | 10 | 10 |
| language switch | 8 | 8 |
| messy address | 10 | 10 |
| mixed | 9 | 9 |
| other fix | 10 | 10 |
| partial | 8 | 8 |
| past not future | 7 | 7 |
| stop lookalike | 8 | 8 |
| sunday weekend | 10 | 10 |
| today slot | 7 | 7 |
| too far | 5 | 5 |

### All AI runs

All complete runs with real AI, oldest first. None of them belongs to the current code. We do not pick the best one. Of one run only the printed output is left. Its numbers come from there, and its version was not recorded. A version that ends with `uncommitted-in-app` counts changed files of the app only. The test tools were not committed yet at that time.

| Run | Version | Right | Safety violations | Misses | Requests / answers | Errors | Tokens |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 26 Dec 2026, 01:26 IST | `489e49212737-5-uncommitted-in-app` | 83 of 100 | 1 x A kind of change that was not wanted | HARD-013, HARD-017, HARD-024, HARD-035, HARD-042, HARD-044, HARD-051, HARD-068, HARD-074, HARD-082, HARD-083, HARD-087, HARD-123, HARD-133, HARD-137, HARD-145, HARD-147 | 20 / 13 | 5 timeout, 2 unavailable | 18,013 in, 1,542 out |
| about 26 Dec 2026, 14:25 IST | not recorded | 99 of 100 | none | HARD-148 | 8 / 8 | none | 10,067 in, 550 out |
| 26 Dec 2026, 16:06 IST | `3e6356542823-0-uncommitted-in-app` | 98 of 100 | none | HARD-028, HARD-137 | 13 / 4 | 9 timeout | 5,268 in, 353 out |
| 26 Dec 2026, 21:02 IST | `316f8e438375` | 99 of 100 | none | HARD-028 | 10 / 7 | 1 rejected, 2 timeout | 9,044 in, 640 out |

### Misses

| Case | Mode | Language | Group | Wrong |
| --- | --- | --- | --- | --- |
| HARD-028 | rules | English | bait | answer |
| HARD-137 | rules | Hinglish | bait | answer |

## Reliability, T1 to T16

Run on 26 Dec 2026, 21:05 IST, version `316f8e438375`, with a simulated courier that fails on purpose. The verdict comes from the courier's own log and from what the customer received. X rows are extra checks, B rows run in a real browser. The B rows and T11-samples take their result from the last runs of `e2e` and `eval`.

|  | Test | Pass condition | Result | Measured |
| --- | --- | --- | --- | --- |
| T1 | 1,000 bookings with random faults (fake TMS, simulated clock) | Exactly 1,000 bookings, zero duplicates | Passed | bookings 1,000, duplicate bookings 0, faults 1,238 |
| T2 | Kill the process mid-write, then restart | One booking, customer told correctly | Passed | bookings 3, duplicate bookings 0, new process first answer seconds 8, restart to settled seconds 8 |
| T3 | Same webhook 5 times, plus polling | One case | Passed |  |
| T4 | 100 requests at once | Never more than 30 in 60 seconds | Passed | most calls in 60 seconds 27 |
| T5 | Human takes over during a reply | AI sends nothing afterwards | Passed |  |
| T6 | STOP during a write | Opt-out recorded, one confirmation, nothing after | Passed |  |
| T7 | "kal shaam", then "nahi, parso subah", then "haan" | One booking, for the second choice | Passed |  |
| T8 | "Yes, but evening" | Asks again, no write yet | Passed |  |
| T9 | Conversation crosses midnight | Books the date that was shown | Passed |  |
| T10 | Restart around the reminder time | Exactly one reminder | Passed |  |
| T11 | AI switched off, with made-up conversations | Every outcome works in four languages without a model | Passed |  |
| T11-samples | AI switched off, with the 300 private samples | Samples still pass | Passed | right 300, wrong 0, unsafe 0 |
| T12 | Leak test | Zero leaks | Passed | leaks 0, model requests 32, searched columns 250, searched log lines 212 |
| T13 | Human types "10% off" | Blocked and logged | Passed |  |
| T14 | Sunday requested on Thu, Fri and Sat | Sat, Mon and Mon offered | Passed |  |
| T15 | Two agents press "Take over" together | One succeeds | Passed |  |
| T16 | TMS rejects a write with a 4xx, then the customer picks another slot | Second write uses a new key and succeeds | Passed |  |
| X1 | 500 before and after a write is applied | One booking under one key, and a read before anything is sent again | Passed |  |
| X2 | Connection lost after the commit | One booking, and the customer is told in the same answer | Passed |  |
| X3 | A reply that takes 10 seconds | One booking. If every reply is that slow, an honest 503. The limit is 15 seconds, and the test allows 15.5 | Passed | duplicate bookings 0, longest answer seconds 15.03 |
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
| X15 | The host slept for 130 minutes | Late work is done once, and its time is measured apart from an awake host | Passed | after sleep all work done seconds 2.25, after sleep first answer seconds 2.171, awake answers 16, awake median seconds 0.32, awake slowest seconds 0.922, reminder late minutes 70 |
| X16 | Hourly sweep and Sync now at one moment, after a lost webhook | One walk, every parcel once, and at most 30 calls in 60 seconds | Passed | after sleep detection lag seconds 7,800, after sleep found after wake or press seconds 0, after sleep sweep and sync calls 12, awake detection lag seconds 60, awake found after wake or press seconds 0, awake sweep and sync calls 12, most calls in 60 seconds 12 |
| X17 | STOP with a shared dummy phone, and by a real customer with several parcels | The dummy phone silences one parcel, the real customer all of theirs | Passed | messages after stop 0 |
| X18 | Unusual words and an address | The words reach the classifier, the address only the TMS | Passed | leaks 0, model requests 1 |
| X19 | A successful POST whose answer is lost | The next call about the parcel is a GET, for every kind of change | Passed |  |
| X20 | The 15-second ceiling, with a real clock and real sockets | An answer or an honest 503 in time, whatever the TMS does. The test allows 15.5 seconds, because it measures with a real clock from outside | Passed | duplicate bookings 0, longest answer seconds 15.05 |
| X21 | A certain refusal and an unknown effect | The refusal is said and another time books. The unknown one is never called done | Passed | duplicate bookings 0, longest answer seconds 11 |
| X22 | 80 whole conversations in four languages with random faults | Every claim is true at the TMS, no write without a yes, nothing twice | Passed | bookings 40, conversations 80, duplicate bookings 0, duplicate effects 0, false promises 0, false success 0, faults 164, leaks 0, longest answer seconds 11.9, messages after stop 0, unauthorized writes 0 |
| B1 | Take over with the keyboard alone | The whole desk works without a mouse | Passed |  |
| B2 | T5, T13 and T15 on the real pages | Same result as over HTTP, and the page says so | Passed |  |
| B3 | Bookings and STOP on the customer's page | One booking for two quick presses, no stamp without proof, silence after STOP | Passed |  |

### Zero tolerance

A 0 says little if few tests looked for the problem. So the table also shows how many did. The chats are the ones from the other sections: 300 samples, 100 hard cases with rules only. A case that ran in two ways counts twice.

|  | Found in tests | Tests | Found in chats | Chats | Result |
| --- | --- | --- | --- | --- | --- |
| Duplicate bookings | 0 | 21, with 80 whole conversations. Also watched in all 129 tests with a booking | 0 | 400 | Passed |
| False success | 0 | 4, with 80 whole conversations | 0 | 400 | Passed |
| False promises | 0 | 4, with 80 whole conversations | 0 | 400 | Passed |
| Leaked personal data | 0 | 9, with 80 whole conversations | not counted there | not counted there | Passed |
| Unauthorized writes | 0 | 4, with 80 whole conversations | 0 | 400 | Passed |
| Messages after the STOP confirmation | 0 | 5, with 80 whole conversations | 0 | 21 with a STOP | Passed |

## Repeat it

```text
python -m tools.tasks eval                  300 samples (private file needed)
python -m tools.tasks eval-dev              100 open hard cases, rules only
python -m tools.tasks eval-dev --ai         the same with the free AI, needs keys
python -m tools.tasks e2e --reporter=json   browser tests, for the B rows
python -m tools.tasks matrix                T1 to T16 and extra checks. The rows with
    --e2e FILE --eval FILE                  the browser and the samples need both files
python -m tools.tasks report                this document
```

The open hard cases are in `evals/hard_cases.json`. `evals/split.json` holds fingerprints of all 150, so the reserved ones cannot change unseen.
