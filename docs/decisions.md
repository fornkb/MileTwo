# Decisions

Newest last. Each entry says what was chosen, why, and what it costs.

### 1. One process, one replica, a leased worker (phase 1)

The web server and background worker share one process, because the target host gives us one free service. Rolling deploys can briefly run two copies, so a Postgres lease picks one leader. Postgres time decides expiry. Each takeover raises a fence number, and leader-only work checks that number inside its own transaction, so a paused old leader fails instead of writing. Cost: up to 30 seconds without a leader after a crash. A clean shutdown releases the lease at once.

### 2. Liveness and readiness are separate (phase 1)

`/healthz` never touches the database, so uptime pings are free and an outage does not cause restarts. `/readyz` checks database, schema and worker lease. The app starts without a database, reports 503 on `/readyz`, and recovers by itself. A broken migration is different: it stops the process so a bad deploy cannot go live.

### 3. Tables live in a private schema (phase 1)

Supabase publishes the `public` schema through its data API. Our tables are in `recovery`, which that API does not expose by default. Check that setting when the project is created.

### 4. Production is the default inside the image (phase 1)

The image sets `APP_ENV=production`. A missing or weak secret, a non-TLS or local database, or the transaction pooler port stops the process with a message that names the variable and never the value. If the connection string has no `sslmode`, `require` is added. That encrypts the connection but does not verify the server certificate. `verify-full` is accepted when a root certificate is configured.

### 5. Logs carry event names, not messages (phase 1)

Database and HTTP errors often quote values, hosts and URLs. We log the exception type and code location only, and route patterns instead of real paths. Cost: some failures need local reproduction.

### 6. Disabled judge hooks do not exist (phase 1)

With `EVAL_HOOKS_ENABLED=false` the routes are not mounted, so every request gets the same 404 as an unknown path. When enabled in phase 1 they return 503. There is no fake success.

### 7. No automatic change to a confirmed booking (phase 1, from E3 and E4)

The TMS accepts a second booking and records two scheduled events. The client says couriers are penalised for double booking. A request to change a confirmed booking therefore goes to the desk. Owner question: does the TMS team treat the second call as a replacement or a duplicate?

### 8. STOP scope depends on the traffic source (phase 1, from E16)

See `docs/tms-findings.md`. Always (tenant, AWB). Real traffic also covers the customer. The narrower scope exists only for isolated sandbox and evaluation tenants with the proven shared placeholder phone.

### 9. RTO, slot cut-offs and note length are enforced by us (phase 1, from E5, E8 and E14)

The TMS allows a re-attempt after RTO, books slots that have already passed and silently cuts notes at 200 characters. Phase 2 must check all three before writing.
