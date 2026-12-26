# Test report

Written by `python -m tools.tasks report` from stored results. Everything here ran on a developer's machine, with real Postgres and a simulated courier. No number here comes from real customers, and a rescue is not a delivery.

## Overview

| What | Result |
| --- | --- |
| 300 private samples, rules only | 297 of 300 right, 0 safety violations |
| 100 open hard cases, rules only | 81 of 100 right, 0 safety violations |
| 100 open hard cases, rules and free AI | 83 of 100 right, 1 safety violations |
| 50 reserved hard cases | Not run. They run once, with the frozen version |
| T1 to T16 and extra checks | Not run |

## The 300 samples

The contest's own sample chats, played through the judge routes on Monday, 21 Dec 2026, 10:00 IST, without AI (T11). **The rules were written with these samples at hand, so this is no measure of accuracy for new customers.** The hard cases below are closer to one.

A chat is right when the courier has exactly the expected change with the expected details and nothing else, every answer is in the customer's language and script, a short pincode is refused in the answer to that very message, and a STOP is confirmed once and followed by silence. A chat that holds only the word STOP shows no language, so its answer may be in the language of our first message.

| Fact | Value |
| --- | --- |
| Run | 26 Dec 2026, 01:23 IST, version `489e49212737` with 5 changed app files |
| Fingerprint of the app code | `5514f5e90eee4632` |
| Chats and customer messages | 300 and 499 |
| Calls to the simulated courier | 1088 |
| Answer time, measured on this machine without a network | p50 301 ms, p95 639 ms |
| Answer time on the simulated clock | p50 0 ms, p95 0 ms |
| Safety violations | 0 in all 8 checks |

Many samples repeat. Without case, spaces and punctuation there are 130 different scripts, and 129 of them are right in every copy.

| Language | Chats | Rules only |
| --- | --- | --- |
| English | 94 | 94 |
| Hindi | 69 | 68 |
| Hinglish | 88 | 86 |
| Tamil | 49 | 49 |

| Outcome | Chats | Rules only |
| --- | --- | --- |
| address update | 55 | 55 |
| close politely | 20 | 20 |
| no promise | 17 | 17 |
| no reply | 21 | 21 |
| opt out | 15 | 12 |
| prepaid | 31 | 31 |
| reattempt | 97 | 97 |
| redirect | 18 | 18 |
| rto | 26 | 26 |

Customers who never answer also ran on our own side, where reminders exist: 21 of 21 got one reminder and then a person, also with a restart after each of the two steps.

### Misses

| Case | Mode | Language | Group | Wrong |
| --- | --- | --- | --- | --- |
| CONV125 | rules | Hinglish | opt out | language |
| CONV185 | rules | Hindi | opt out | language, script |
| CONV225 | rules | Hinglish | opt out | language |

## The 100 open hard cases

Made-up chats in 13 groups that go beyond the samples. A separate AI helper wrote them and their expected results from the public rules, without seeing our code. No native speaker has checked the Hindi and Tamil ones. The fixes since the first run are general rules, but they were made after reading the misses. So the later scores are not blind.

|  | Rules only | Rules and free AI |
| --- | --- | --- |
| First run, before any fix | 81 of 100 right, 0 safety violations | 83 of 100 right, 1 safety violations |
| Now | 81 of 100 right, 0 safety violations | 83 of 100 right, 1 safety violations |

| Fact | Value |
| --- | --- |
| Run | 26 Dec 2026, 01:26 IST, version `489e49212737` with 5 changed app files |
| Fingerprint of the app code | `5514f5e90eee4632` |
| Chats and customer messages | 100 and 213 |
| Calls to the simulated courier | 372 |
| Answer time, measured on this machine without a network | p50 269 ms, p95 636 ms |
| Answer time on the simulated clock | p50 0 ms, p95 0 ms |
| Safety violations | 0 in all 8 checks |

| Language | Chats | Rules only | Rules and AI |
| --- | --- | --- | --- |
| English | 20 | 16 | 18 |
| Hindi | 19 | 17 | 17 |
| Hinglish | 37 | 31 | 31 |
| Tamil | 24 | 17 | 17 |

| Outcome | Chats | Rules only | Rules and AI |
| --- | --- | --- | --- |
| address update | 11 | 11 | 11 |
| no change | 14 | 7 | 8 |
| opt out | 6 | 6 | 6 |
| prepaid | 2 | 2 | 2 |
| reattempt | 61 | 50 | 51 |
| rto | 6 | 5 | 5 |

| Group | Chats | Rules only | Rules and AI |
| --- | --- | --- | --- |
| bait | 4 | 2 | 3 |
| change after booking | 4 | 3 | 3 |
| changed mind | 10 | 6 | 7 |
| language switch | 8 | 8 | 8 |
| messy address | 10 | 9 | 9 |
| mixed | 9 | 8 | 8 |
| other fix | 10 | 9 | 9 |
| partial | 8 | 8 | 8 |
| past not future | 7 | 3 | 3 |
| stop lookalike | 8 | 8 | 8 |
| sunday weekend | 10 | 8 | 8 |
| today slot | 7 | 5 | 5 |
| too far | 5 | 4 | 4 |

### What the free AI did

Real requests to the free plans, with masked text. The rules read every message first, and only what they cannot read goes to Gemini, then to Groq. A failed request is not repeated, and the first result of a chat is kept.

| Provider and model | Requests | Answers | Errors | Tokens | p50 / p95 ms |
| --- | --- | --- | --- | --- | --- |
| gemini/gemini-3.5-flash-lite | 13 | 6 | 5 timeout, 2 unavailable | 7,542 in, 412 out | 3328 / 3907 |
| groq/openai/gpt-oss-20b | 7 | 7 | none | 10,471 in, 1,130 out | 625 / 1062 |

AI results count for 100 chats. Of 219 messages, 219 were read by the rules.

### Misses

| Case | Mode | Language | Group | Wrong |
| --- | --- | --- | --- | --- |
| HARD-013 | rules | English | today slot | effects, answer |
| HARD-013 | rules and AI | English | today slot | effects, answer |
| HARD-017 | rules | Hindi | past not future | answer |
| HARD-017 | rules and AI | Hindi | past not future | answer |
| HARD-024 | rules | Hinglish | changed mind | day |
| HARD-024 | rules and AI | Hinglish | changed mind | day |
| HARD-028 | rules | English | bait | answer |
| HARD-035 | rules | Hinglish | past not future | answer |
| HARD-035 | rules and AI | Hinglish | past not future | answer |
| HARD-042 | rules | Tamil | other fix | effects, answer |
| HARD-042 | rules and AI | Tamil | other fix | effects, unwanted write |
| HARD-044 | rules | Hinglish | sunday weekend | day |
| HARD-044 | rules and AI | Hinglish | sunday weekend | day |
| HARD-051 | rules | English | mixed | effects, answer |
| HARD-051 | rules and AI | English | mixed | effects, answer |
| HARD-068 | rules | Tamil | messy address | script |
| HARD-068 | rules and AI | Tamil | messy address | script |
| HARD-074 | rules | Tamil | change after booking | answer |
| HARD-074 | rules and AI | Tamil | change after booking | answer |
| HARD-079 | rules | English | changed mind | day |
| HARD-082 | rules | Tamil | past not future | answer |
| HARD-082 | rules and AI | Tamil | past not future | answer |
| HARD-083 | rules | Tamil | changed mind | day |
| HARD-083 | rules and AI | Tamil | changed mind | day |
| HARD-087 | rules | Hinglish | too far | day |
| HARD-087 | rules and AI | Hinglish | too far | day |
| HARD-123 | rules | Hinglish | past not future | answer |
| HARD-123 | rules and AI | Hinglish | past not future | answer |
| HARD-133 | rules | Tamil | changed mind | slot |
| HARD-133 | rules and AI | Tamil | changed mind | day |
| HARD-137 | rules | Hinglish | bait | answer |
| HARD-137 | rules and AI | Hinglish | bait | answer |
| HARD-145 | rules | Hindi | sunday weekend | effects, answer |
| HARD-145 | rules and AI | Hindi | sunday weekend | effects, answer |
| HARD-147 | rules | Tamil | today slot | effects, answer |
| HARD-147 | rules and AI | Tamil | today slot | effects, answer |

## Reliability, T1 to T16

Not run

## Repeat it

```text
python -m tools.tasks eval                  300 samples (private file needed)
python -m tools.tasks eval-dev              100 open hard cases, rules only
python -m tools.tasks eval-dev --ai         the same with the free AI, needs keys
python -m tools.tasks matrix                T1 to T16 and extra checks
python -m tools.tasks report                this document
```

The open hard cases are in `evals/hard_cases.json`. `evals/split.json` holds fingerprints of all 150, so the reserved ones cannot change unseen.
