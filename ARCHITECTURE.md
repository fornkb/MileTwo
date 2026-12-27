# Architecture

One FastAPI process serves the React app and API. A worker in the same process handles timers, polling and unfinished courier writes. Postgres holds the state both paths need to recover after a restart.

```mermaid
flowchart LR
  customer[Customer or desk browser] -->|HTTPS| api
  judge[Judge test hooks] -->|own TMS key per chat| api
  hook[TMS webhook] -->|a hint, never data| api
  subgraph service[One container, one process]
    api[FastAPI: judge hooks, customer chat, desk, demo, health]
    worker[Leader worker: scan, jobs, unfinished writes]
    outbox[Outbox: store, send, verify]
    engine[Conversation engine: rules decide, templates speak]
    api --> engine
    engine -->|confirmed offer| outbox
    worker --> outbox
  end
  api --> db[(Postgres)]
  worker --> db
  engine --> db
  outbox --> db
  outbox -->|28 calls a minute per key| tms[TMS API]
  worker --> tms
  engine -->|first read of a parcel| tms
  engine -.->|masked text, only when rules cannot read it| ai[Free AI providers, optional]
```

The dotted path is optional. Without provider keys, local rules handle every turn. On 27 Dec 2026 the local evaluation scored 100/100 open cases with AI enabled and 98/100 with rules alone. The hosted demo reached Gemini and local tests reached Groq. We haven’t verified failover on the hosted service. The [evaluation report](docs/eval-report.md) includes the timeouts from 26 Dec.

## Parts

| Part | Status | Purpose |
|---|---|---|
| `app/config.py`, `app/crypto.py` | Built | Typed settings. Field encryption and keyed digests, one derived key per purpose |
| `app/api/` | Built | Health, metadata, webhook, error format, request logging, page delivery, the two judge routes, sessions, the desk, the customer chat and the demo tools |
| `app/console/` | Built | Access control, queue, case history, handover, change feed, metrics, settings, manual sync and demo parcels |
| `app/language/` | Built | Local parsing and response formatting for four languages |
| `app/agent/` | Built | Conversation state, policy, transactions, opening messages and operator actions |
| `app/templates.yaml` | Built | Response templates in four languages. Hinglish, Hindi and Tamil still need native-speaker review |
| `app/ai/` | Built, tested with stubs and with real requests on made-up chats | Gemini, then Groq, then local fallback. Each provider has a fixed response schema and daily and per-minute limits |
| `app/db/` | Built | Small pool, migrations, readiness, fenced leader lease |
| `app/core/` | Built | Tenants, business rules, lock order, messages, proposals, masked events |
| `app/safety/` | Built | Shared STOP handling, model input masking and checks for financial promises |
| `app/tms/` | Built | Client, shared call limiter, pincode answers |
| `app/outbox/` | Built | Persist confirmed writes, dispatch them and verify the outcome |
| `app/ingest/` | Built | Read open NDRs, webhook hints, proof of a newer failure |
| `app/jobs/` | Built | Durable timers: first message, reminder, handover, re-reads, quiet hours |
| `app/channels/` | Designed | Empty package with its planned purpose |
| `web/` | Built | The screens: start page, customer chat, desk, results, tests, settings |
| `fake_tms/`, `tests/`, `tools/` | Built | Development only. Never in the image |

## Data model

One private schema, `recovery`, revision 0006. Every table that belongs to a tenant refers to its parents by tenant and id together, so a row can never point into another tenant.

| Table | Holds | Guard in the database |
|---|---|---|
| `tms_credentials`, `tenants` | Encrypted TMS key. Source: pilot, demo or eval | A key belongs to our side or to the judges, never both |
| `shipments`, `cases` | One row per parcel, one per failed delivery. Customer fields encrypted | One case per NDR. One owner per parcel and TMS key |
| `contacts`, `opt_outs` | Keyed digests of phone and customer ID. STOP records | An opt-out cannot be changed or deleted |
| `conversations`, `messages`, `proposals` | The chat, its fixed messages and each exact offer | One open chat per parcel. One pending offer. One reminder. One outcome message per write. Original message content is immutable |
| `outbox` | Every write to the TMS, with key, payload, attempts and proof | One final outcome (booking or return) per parcel until a newer failure is proven |
| `desk_sessions` | Cookie digest, identity, tenant and expiry | Never the cookie itself |
| `sync_runs` | Progress of "Sync now" | One open run per tenant |
| `jobs`, `tms_scans`, `tms_calls` | Timers, reading progress, used call slots | One job per purpose |
| `events` | Masked history | Append only. Offer events link to the proposal ID and record only field names for address differences. |

## One customer message

1. **Parse the message.** Local rules extract dates, slots, address fields, intent, consent and STOP. Unrecognized words prevent a message from counting as an unconditional yes.
2. **Handle STOP immediately.** One transaction records suppression, queues the courier opt-out and reserves a single acknowledgement. The courier call follows the commit.
3. **Record arrival order.** Store each message before slow work begins. Capture the unanswered turns ahead of it and the last offer visible to the customer. A queued yes cannot confirm a later offer. Record objections to pending offers or writes immediately. Reject reuse of a message ID with different content.
4. **Resolve unfinished work.** If a write is open, attach the turn to it. A change of mind cancels an unsent write. If the request may have reached the courier, switch to read-only verification.
5. **Choose the next step.** A pure function takes the stored chat, parsed fields and current time. It can reply, propose a change, book a confirmed offer, report a known result or stay silent. For ambiguous input the classifier can suggest fields from masked text. The same function evaluates them. Model output alone cannot confirm an offer.
6. **Recheck before applying.** If the chat version changed, a newer message arrived or the customer opted out, return to step 4 and reassess.
7. **Return a verified result.** The [judge routes](app/api/eval_hooks.py) map `NotSettled` and `TmsUnavailable` to HTTP 503 with code `try_again`. The caller should wait for `Retry-After` and repeat the same request. A 503 leaves the outcome unresolved. The [message budget](app/config.py) defaults to 15 seconds. [Starting a conversation](app/agent/orchestrator.py) has a separate 25-second read budget.

```mermaid
stateDiagram-v2
  [*] --> OPENED: first message
  OPENED --> COLLECTING: a question is open
  OPENED --> AWAITING_CONFIRMATION: exact offer shown
  COLLECTING --> AWAITING_CONFIRMATION: exact offer shown
  AWAITING_CONFIRMATION --> COLLECTING: no, or the time is over
  AWAITING_CONFIRMATION --> WRITING: plain yes to this offer
  WRITING --> RESOLVED: verified
  WRITING --> COLLECTING: not booked for certain
  WRITING --> NEEDS_HUMAN: nobody can tell, or booked after a no
  RESOLVED --> NEEDS_HUMAN: a change after the booking
  COLLECTING --> NEEDS_HUMAN: unclear twice, a wish for a person, or a STOP we are not sure of
  NEEDS_HUMAN --> AWAITING_CONFIRMATION: a clear new time, if we were only unsure
  COLLECTING --> CLOSED: abuse
  CLOSED --> AWAITING_CONFIRMATION: a real request
```

STOP leads from every state to `OPTED_OUT`, and nothing leads out of it.

## The desk

Every desk query includes the session’s access scope. A request for a case outside that scope returns 404 so the caller cannot tell whether the case exists.

| Who | Sees | Changes |
|---|---|---|
| Visitor | Their demo tenant only | Their demo tenant only |
| Staff | Pilot parcels and explicitly selected demo or judge data | Pilot parcels |
| Customer | The linked conversation, including the full address | Sends messages |
| Judge hook | Only the chat associated with the caller’s key | Sends messages |

**Takeover.** A single transaction locks the chat, checks the displayed version, changes ownership, withdraws the pending offer and discards unsent replies. If two operators compete, one gets control and the other receives 409. The operator sees the result of any in-flight write. Automation stays silent.

**Operator proposals.** The customer receives a templated offer and must explicitly accept that version. The current operator then confirms it through the same write path as automation. A rejection or new request cancels the offer. A question clears consent but leaves the offer open.

**Another recipient.** If the TMS shows another customer ID or phone for the same failed delivery, the chat, its link, its offer and a change that has not been sent stop in one transaction. The person who owns the chat confirms the recipient, and then everything starts with a new offer.

**Verify now.** For a change that ended in doubt, one more read of the parcel. It can prove the change, and otherwise changes nothing.

**Handback.** Once all writes have settled and the customer has received the latest result, the operator can return the chat to automation. Handback withdraws any open offer. Automation responds only to new messages.

**Routing after storage.** We persist every inbound message before deciding who should handle it.

| Situation | What happens |
|---|---|
| A person has the chat | It stays with that person. After a result, a new message opens the chat for them again |
| A change is being sent | Route the case to staff once the write settles unless the result answers the message |
| Automation pauses, even during reply generation | The chat goes to the desk |
| The delivery failed again and the customer uses the old link | The message stays in the old chat, and the newest chat goes to the desk |
| The recipient changed and nobody has checked it yet | The chat goes to the desk |
| The customer said STOP | Suppress further outbound contact after the single acknowledgement |

**History.** The timeline of a case is built from stored events, which are written in the same transaction as the change they describe. Where nothing was stored, it says so.

**Live screens.** `GET /api/desk/changes?after=<cursor>` returns authorized changes in cursor order. Reading a screen never calls the TMS.

## The screens

React and TypeScript, built into static files that the same process serves. No component, icon, chart or animation library.

| Folder in `web/src` | Holds |
|---|---|
| `api/` | Everything that talks to the server. No other folder calls `fetch` |
| `shared/` | Shared receipt, design tokens, typography, labels and reusable components |
| `start/`, `chat/`, `desk/`, `results/`, `tests/`, `settings/` | Each feature uses `api/` and `shared/`. The desk also imports `CustomerPhone` from `chat/Phone.tsx` |

- **Server state.** The API supplies booking status, allowed actions and receipt details. The UI never infers them from timestamps or message text.
- **Shared receipt.** `app/console/proof.py` compares the customer’s choice, the submitted payload and the courier’s record. Chat, queue, case and results all use this comparison.
- **Polling.** Chat and open cases poll every 2 seconds. The queue polls every 5 seconds. Each request uses the latest cursor. Hidden pages pause polling and failures trigger backoff.
- **Retries.** A retry preserves the message ID and body. Only STOP retries automatically. Each message identifies the last message the customer saw, and a confirmation references its offer.
- **Concurrent edits.** Desk actions include the version the operator saw. A 409 triggers a refresh.
- **Recovery.** After a failed read, the UI shows when the data was last updated and retries. If page code fails to load, the user can reload it.
- **Session isolation.** Change notifications carry a session identifier. If another tab switches users, the client clears its cache and reloads data for the new session.
- **Same origin.** The content security policy in `app/api/web.py` restricts browser requests to this service. Fonts are bundled locally.

## Safe writes

```mermaid
stateDiagram-v2
  [*] --> PENDING: exact offer confirmed, stored in one transaction
  PENDING --> IN_FLIGHT: read the parcel, wait for a call slot, check again, commit, then send
  IN_FLIGHT --> SUCCEEDED: reply matches the offer
  IN_FLIGHT --> UNCERTAIN: timeout, lost reply, 5xx, strange reply, crash
  UNCERTAIN --> SUCCEEDED: a fresh read shows this exact change
  UNCERTAIN --> IN_FLIGHT: a fresh read shows no change, same key and body
  IN_FLIGHT --> FAILED: definite refusal, never uncertain before
  UNCERTAIN --> REVIEW: 10 worker passes or 30 minutes, or 30 seconds if we may not send again
  PENDING --> REVIEW: the same limits, or a parcel that cannot take the change
  PENDING --> CANCELLED: STOP, change of mind, takeover, expiry or 30 minutes without a send
```

- Nothing waits for the network inside a transaction. A fenced lease identifies the worker authorized to process each write.
- STOP, owner, policy, dates and the payload digest are checked again under the parcel lock right before each send. The wait for a call slot comes before these checks, so a STOP during the wait still prevents the write.
- If the TMS shows an opt-out that we did not know, we record STOP at once. A write that may have happened is then only checked, silently, and never sent again.
- REVIEW keeps blocking a second booking. Only proof from a later read ends it, never the time or a click.
- A change that has not left after 30 minutes is cancelled, because the yes is too old.
- Every read of a parcel, whatever it was for, also records an opt-out that only the TMS knew.
- The default message budget is 15 seconds. The worker continues to reconcile unresolved writes after the caller stops waiting.

The read is needed because the sandbox answers 200 with the old booking when a key is reused with a changed body, and accepts a second booking under a new key.

## Reading NDRs

A full scan finishes within 20 minutes at 2,000 open NDRs and uses about 3 calls a minute. New NDRs appear on the last page, so a second check reads the end of the list every five minutes and finds events whose webhook was lost. A webhook only names a parcel. The record itself is always read from the TMS. A hint that arrives during that read queues another one. Only our own tenant is read in bulk. A row we cannot read is skipped and counted, and the rest of its page is stored.

## Why one replica

The TMS allows 30 calls a minute per key and penalises double booking. One leader keeps the write order simple. The leader lease, the call window and the write leases are all rows in Postgres, so two copies that overlap during a deploy are safe. The limit is throughput: about 28 calls a minute per key, or roughly 8 bookings, however many replicas run.

## Trade-offs

- A crash leaves up to 30 seconds without a worker, and up to two minutes before its unfinished write is picked up.
- Every booking costs at least one extra read. That is the price of proof.
- After an unclear reply we may wait although nothing was booked. We prefer a late answer to a wrong one.
- A free host sleeps when idle. The worker catches up on persisted timers after waking and records delayed work as `job_late`. A write still in doubt after more than 30 minutes of sleep gets one more pass. If that does not settle it, a person decides.
- Library log messages are withheld, which protects customers and slows some debugging.

## Alternatives and the local call exercise

A separate queue and worker would need another service and a way to coordinate database commits with job publication. Postgres already stores the durable intent and fences the leader. Waiting for explicit courier evidence can delay the reply, but a blind second request with a new key could book the parcel twice. The classifier only suggests an interpretation. Deterministic code owns consent, dates, suppression and outbound wording.

The isolated test harness consumes the existing `handed_over` event for `no_reply` after the desk receives the case. A test must have enrolled the synthetic chat before handover. A shipment lock serializes the durable attempt marker. If the simulated create result is lost, staff keep the case. Neither the worker nor a restart retries the call.

The mock accepts one form POST and returns a call reference. The adapter checks the signature, account, call, parties and callback URL. A booking needs the current step and a live three-minute window. Keypad choices remain separate from text proposals. The confirmation step records the dated read-back and a later customer turn, then invokes the same locked outbox decision and conversation gate. Only courier evidence can produce a success in chat. A takeover, reply, expiry or policy change can end the exchange without a booking.

An authenticated STOP on the matching keypad step still records suppression after expiry or call completion. It cannot reopen the call or authorize a booking. The same suppression transaction handles text and simulated keypad opt-outs.

The adapter and tests live in `tests/voice_provider.py`, `tests/voice.py` and `tests/test_voice.py`. Docker copies none of them. There is no production call switch, voice route, dialer, schema change or second service.
