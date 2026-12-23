# Architecture

**Built** means it runs and has tests. **Designed** means it is planned and not in the code yet.

```mermaid
flowchart LR
  customer[Customer or desk browser] -->|HTTPS| api
  judge[Evaluation hooks] -.->|phase 3| api
  hook[TMS webhook] -->|a hint, never data| api
  subgraph service[One container, one process]
    api[FastAPI: health, webhook, web page]
    worker[Leader worker: scan, jobs, unfinished writes]
    outbox[Outbox: store, send, verify]
    engine[Conversation engine]:::planned
    api -.-> engine
    engine -.->|confirmed proposal| outbox
    worker --> outbox
  end
  api --> db[(Postgres)]
  worker --> db
  outbox --> db
  outbox -->|28 calls a minute per key| tms[TMS API]
  worker --> tms
  engine -.->|phase 4, sanitized text only| ai[Free AI providers]
  classDef planned stroke-dasharray: 5 5
```

Solid lines are built. Dotted lines are designed.

## Parts

| Part | Status | Purpose |
|---|---|---|
| `app/config.py`, `app/crypto.py` | Built | Typed settings. Field encryption and keyed digests, one derived key per purpose |
| `app/api/` | Built | Health, metadata, webhook, error format, request logging, page delivery. The judge contract still answers 503 only |
| `app/db/` | Built | Small pool, migrations, readiness, fenced leader lease |
| `app/core/` | Built | Tenants, business rules, lock order, messages, proposals, masked events |
| `app/safety/` | Built | The one STOP resolver, and masking of courier remarks |
| `app/tms/` | Built | Client, shared call limiter, pincode answers |
| `app/outbox/` | Built | Store a confirmed write, send it, find out what happened |
| `app/ingest/` | Built | Read open NDRs, webhook hints, proof of a newer failure |
| `app/jobs/` | Built | Durable timers: reminder, handover, re-reads |
| `app/{agent,language,ai,channels}/` | Designed | Empty packages with their planned purpose |
| `web/` | Built | One plain status page. Product UI waits for design approval |
| `fake_tms/`, `tests/`, `tools/` | Built | Development only. Never in the image |

## Data model

One private schema, `recovery`, revision 0003. Every table that belongs to a tenant refers to its parents by tenant and id together, so a row can never point into another tenant.

| Table | Holds | Guard in the database |
|---|---|---|
| `tms_credentials`, `tenants` | Encrypted TMS key. Source: pilot, demo or eval | A key belongs to our side or to the judges, never both |
| `shipments`, `cases` | One row per parcel, one per failed delivery. Customer fields encrypted | One case per NDR. One owner per parcel and TMS key |
| `contacts`, `opt_outs` | Keyed digests of phone and customer ID. STOP records | An opt-out cannot be changed or deleted |
| `conversations`, `messages`, `proposals` | The chat, its fixed messages and each exact offer | One open chat per parcel. One pending offer. One reminder. One outcome message per write |
| `outbox` | Every write to the TMS, with key, payload, attempts and proof | One final outcome (booking or return) per parcel until a newer failure is proven |
| `jobs`, `tms_scans`, `tms_calls` | Timers, reading progress, used call slots | One job per purpose |
| `events` | Masked history | Append only |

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
  UNCERTAIN --> REVIEW: 10 passes or 30 minutes
  PENDING --> REVIEW: the same limits, or a parcel that cannot take the change
  PENDING --> CANCELLED: STOP, takeover or expiry before sending
```

- Nothing waits for the network inside a transaction. A lease with a fence number says who works on a write.
- STOP, owner, policy, dates and the payload digest are checked again under the parcel lock right before each send. The wait for a call slot comes before these checks, so a STOP during the wait still prevents the write.
- If the TMS shows an opt-out that we did not know, we record STOP at once. A write that may have happened is then only checked, silently, and never sent again.
- REVIEW keeps blocking a second booking until a person decides.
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
