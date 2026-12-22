# Architecture

**Built** means it runs and has tests. **Designed** means it is planned and not in the code yet.

```mermaid
flowchart LR
  customer[Customer or desk browser] -->|HTTPS| api
  judge[Evaluation hooks] -.->|phase 3| api
  subgraph service[One container, one process]
    api[FastAPI: health, API, web page]
    worker[Leader worker: lease heartbeat]
    engine[Conversation engine]:::planned
    api -.-> engine
  end
  api --> db[(Postgres)]
  worker --> db
  worker -.->|phase 2| tms[TMS API]
  engine -.->|phase 4, sanitized text only| ai[Free AI providers]
  classDef planned stroke-dasharray: 5 5
```

Solid lines are built. Dotted lines are designed.

## Parts

| Part | Status | Purpose |
|---|---|---|
| `app/config.py` | Built | Typed settings. Refuses unsafe production values |
| `app/api/` | Built | Health, metadata, error format, request logging, page delivery, frozen judge contract (503 only) |
| `app/db/` | Built | Connection URL, small pool, migrations, readiness, fenced lease |
| `app/worker.py` | Built | Holds the leader lease. Has no jobs yet |
| `app/tms/` | Partly built | Permitted origin and request budget. No client yet |
| `app/{agent,language,ai,safety,channels}/` | Designed | Empty packages with their planned purpose |
| `web/` | Built | One plain status page. Product UI waits for design approval |
| `fake_tms/`, `tools/` | Built | Development only. Never in the image |

## Data model

Built: `recovery.worker_leases` (name, holder, fence, acquired, heartbeat and expiry times).

Designed for phase 2: tenants, shipments, NDR cases, conversations, messages, proposals, outbox, opt-outs, jobs and masked events.

## Why one replica

The TMS allows 30 calls a minute per key and penalises double booking. One leader keeps the budget and the write order simple. The lease makes this safe when two copies overlap during a deploy. The limit is throughput: about 28 TMS calls a minute per key, however many replicas run.

## Safe writes (designed, phase 2)

1. The customer confirms an exact proposal.
2. One transaction stores the outcome and an outbox row with a fixed idempotency key.
3. The leader sends it. A retry reuses the same key and body.
4. After any reply, or none, the shipment is read back and compared with the proposal.
5. Only a match lets us tell the customer it is done. Anything else stays unresolved for the desk.

Step 4 is needed because the sandbox answers 200 with the old booking when a key is reused with a changed body.

## Trade-offs

- A crash leaves up to 30 seconds without a worker. In exchange, no connection is held open and no extra service is needed.
- Library log messages are withheld, which protects customers and slows some debugging.
- A free host sleeps when idle. Durable jobs with catch-up on wake are designed for phase 2, not built.
