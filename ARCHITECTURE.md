# Architecture

**Built** means it runs and has tests. **Designed** means it is planned and not in the code yet.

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

Everything in the picture is built. The dotted line is optional: without AI keys the rules work alone. Both AI providers were called from a developer's machine on 26 Dec 2026, with made-up chats only. Many requests timed out. See [eval-report.md](docs/eval-report.md).

## Parts

| Part | Status | Purpose |
|---|---|---|
| `app/config.py`, `app/crypto.py` | Built | Typed settings. Field encryption and keyed digests, one derived key per purpose |
| `app/api/` | Built | Health, metadata, webhook, error format, request logging, page delivery, the two judge routes, sessions, the desk, the customer chat and the demo tools |
| `app/console/` | Built | What a person may see: access, queue, one case with its history, handover card, change feed, numbers, settings, Sync now, demo parcels |
| `app/language/` | Built | What a message means, by local rules, and every text we send, in four languages |
| `app/agent/` | Built | States, fixed decisions for every outcome, chat transactions, first messages, desk actions, and the turn from message to reply |
| `app/templates.yaml` | Built | Every text we send, in four languages. Hinglish, Hindi and Tamil still need a native speaker |
| `app/ai/` | Built, tested with stubs and with real requests on made-up chats | Classifier: Gemini, then Groq, then the rules. Fixed answer form, own daily and per-minute caps |
| `app/db/` | Built | Small pool, migrations, readiness, fenced leader lease |
| `app/core/` | Built | Tenants, business rules, lock order, messages, proposals, masked events |
| `app/safety/` | Built | The one STOP resolver, masking of all text for a model, and the check for promises of money |
| `app/tms/` | Built | Client, shared call limiter, pincode answers |
| `app/outbox/` | Built | Store a confirmed write, send it, find out what happened |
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
| `conversations`, `messages`, `proposals` | The chat, its fixed messages and each exact offer | One open chat per parcel. One pending offer. One reminder. One outcome message per write. What a message was first sent with cannot change |
| `outbox` | Every write to the TMS, with key, payload, attempts and proof | One final outcome (booking or return) per parcel until a newer failure is proven |
| `desk_sessions` | Digest of the cookie, who it is, which tenant, when it ends | Never the cookie itself |
| `sync_runs` | Progress of "Sync now" | One open run per tenant |
| `jobs`, `tms_scans`, `tms_calls` | Timers, reading progress, used call slots | One job per purpose |
| `events` | Masked history | Append only. Offer events link to the proposal ID and record only field names for address differences. |

## One customer message

1. **Understand.** Rules turn the text into fields: day, slot, yes, no, address parts, a wish, STOP. A word they cannot place is marked, and then the message is never a plain yes.
2. **STOP leaves the line here.** It is stored, the opt-out is queued and the one acknowledgement is reserved, all in one transaction. Then we call the TMS.
3. **Wait for the turn.** One message at a time per chat, in order. A message takes its place, and we count the unanswered ones before it, the moment it arrives. So a yes never means an offer that the customer had not seen yet. The message is stored before anything slow happens. If it speaks against an open offer or a write that is still open, that counts from the same transaction on. A message ID that comes again must mean the same as before, or it is refused.
4. **Look.** If a write of this chat is unfinished, this message joins it and never starts another one. A change of mind takes back a write that has not been sent. One that may have been sent is only read back from then on.
5. **Decide.** A pure function gets the stored chat, the fields and the time, and returns one step: a reply, a new offer, "book this offer", the known outcome, or silence. Only if the rules could not place the message may a model fill in the same fields, from a masked copy. The function then decides again. A yes from a model confirms nothing.
6. **Apply.** The step counts only if the chat still has the version it was decided on, nobody opted out and no newer message came. Otherwise go back to 4.
7. **Answer.** A booking is reported only with proof. If 15 seconds are over, or the parcel cannot be read after a request, the caller gets a 503 and may ask again.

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

Who may do what follows from one small object, the scope of the session. It turns into a condition of every query, so a row of somebody else is not found instead of being refused.

| Who | Sees | Changes |
|---|---|---|
| Visitor | The own demo tenant | The own demo tenant |
| Staff | Our own parcels, and demo or judge parcels if asked for | Our own parcels |
| Customer | The one chat behind the link, with the full address | Sends messages |
| Judge hook | The one chat of the caller's key | Sends messages |

**Take over.** One transaction locks the chat, compares the version, sets the owner, withdraws the open offer and drops replies that were not sent yet. Of two people who press at once, one wins and the other gets 409. A write that has already left finishes, and the person sees its result. The automation stays silent.

**A change by a person.** Offer in fixed words, delivered to the customer, then the customer's plain yes to exactly that offer, then "confirm" by the owner of the chat. From there it is the same path as below. A no or another wish in between ends the offer. A question only takes the yes back.

**Another recipient.** If the TMS shows another customer ID or phone for the same failed delivery, the chat, its link, its offer and a change that has not been sent stop in one transaction. The person who owns the chat confirms the recipient, and then everything starts with a new offer.

**Verify now.** For a change that ended in doubt, one more read of the parcel. It can prove the change, and otherwise changes nothing.

**Give back.** Possible once no change is running and the customer has heard the last result. The open offer is withdrawn and the chat starts from a clean state. The automation answers the next message and never an old one.

**Who hears a message that the automation does not answer.** Every customer message is stored first. After that:

| Situation | What happens |
|---|---|
| A person has the chat | It stays with that person. After a result, a new message opens the chat for them again |
| A change is being sent | The desk gets the chat when the change has settled, unless the result answers the message |
| The automation is paused, also when the pause begins in the middle of an answer | The chat goes to the desk |
| The delivery failed again and the customer uses the old link | The message stays in the old chat, and the newest chat goes to the desk |
| The recipient changed and nobody has checked it yet | The chat goes to the desk |
| The customer said STOP | Nobody is called and nothing is sent |

**History.** The timeline of a case is built from stored events, which are written in the same transaction as the change they describe. Where nothing was stored, it says so.

**Live screens.** `GET /api/desk/changes?after=<cursor>` gives everything after a point, in order. Reading a screen never calls the TMS.

## The screens

React and TypeScript, built into static files that the same process serves. No component, icon, chart or animation library.

| Folder in `web/src` | Holds |
|---|---|
| `api/` | Everything that talks to the server. No other folder calls `fetch` |
| `shared/` | The bill with its three copies, colours, fonts, common words and small parts |
| `start/`, `chat/`, `desk/`, `results/`, `tests/`, `settings/` | One area each. They use `api/` and `shared/`, and only the desk borrows the phone from `chat/` |

- **The server decides, the page draws.** Whether something is booked, what may be pressed and how the three copies stand comes as data. The page never works it out from texts or times.
- **The three copies.** `app/console/proof.py` is the only place that says what the customer chose, what we sent and what the courier's record shows. Chat, queue, case and results use its answer.
- **Updates by asking.** The chat asks every 2 seconds, an open case every 2, the queue every 5, always from the last number seen. Hidden pages do not ask. After errors the pause grows.
- **Nothing is said twice.** A message keeps its own ID and its content when it is sent again. Only a STOP is repeated without being asked. A yes carries its offer, and every message carries the last one that the customer saw.
- **Two people at the desk.** Every action carries the version that was on the screen. A 409 shows that somebody was faster, and the case is read again.
- **Never blank, never silently old.** A read that failed repeats itself, and the page says from when its picture is. If the code of a page does not load, the page offers to load again.
- **One browser, one person.** Every session has a mark, which the news also carry. If another tab enters as somebody else, the page empties itself and reads everything again.
- **No other server.** A content policy in `app/api/web.py` lets the browser load from our address only. Fonts are our own files.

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

- Nothing waits for the network inside a transaction. A lease with a fence number says who works on a write.
- STOP, owner, policy, dates and the payload digest are checked again under the parcel lock right before each send. The wait for a call slot comes before these checks, so a STOP during the wait still prevents the write.
- If the TMS shows an opt-out that we did not know, we record STOP at once. A write that may have happened is then only checked, silently, and never sent again.
- REVIEW keeps blocking a second booking. Only proof from a later read ends it, never the time or a click.
- A change that has not left after 30 minutes is cancelled, because the yes is too old.
- Every read of a parcel, whatever it was for, also records an opt-out that only the TMS knew.
- The caller waits at most 15 seconds. If the truth is still unknown then, it gets "unknown", not a guess, and the worker continues.

The read is needed because the sandbox answers 200 with the old booking when a key is reused with a changed body, and accepts a second booking under a new key.

## Reading NDRs

A walk over all pages finishes within 20 minutes at 2,000 open NDRs and uses about 3 calls a minute. New NDRs appear on the last page, so a second check reads the end of the list every five minutes and finds events whose webhook was lost. A webhook only names a parcel. The record itself is always read from the TMS. A hint that arrives during that read queues another one. Only our own tenant is read in bulk. A row we cannot read is skipped and counted, and the rest of its page is stored.

## Why one replica

The TMS allows 30 calls a minute per key and penalises double booking. One leader keeps the write order simple. The leader lease, the call window and the write leases are all rows in Postgres, so two copies that overlap during a deploy are safe. The limit is throughput: about 28 calls a minute per key, or roughly 8 bookings, however many replicas run.

## Trade-offs

- A crash leaves up to 30 seconds without a worker, and up to two minutes before its unfinished write is picked up.
- Every booking costs at least one extra read. That is the price of proof.
- After an unclear reply we may wait although nothing was booked. We prefer a late answer to a wrong one.
- A free host sleeps when idle. Timers are stored and caught up on wake, but late work is late. Each case is recorded as `job_late`. A write still in doubt after more than 30 minutes of sleep gets one more pass. If that does not settle it, a person decides.
- Library log messages are withheld, which protects customers and slows some debugging.
