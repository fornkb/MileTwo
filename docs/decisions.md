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

### 10. One key, one budget, two sides (phase 2)

A tenant is a TMS key plus a traffic source. The call budget belongs to the key. The database refuses a key that is used on our side and by a judge, and our own key can never open a judge tenant. Judge tenants expire after 14 days.

### 11. STOP scope is stored with the tenant (phase 2, from E16)

Pilot traffic stops the parcel and the customer, by customer ID or phone. Two names on one phone are still one phone, so a collision never weakens it. Demo and judge tenants stop the parcel, and the customer only by customer ID, because the shared placeholder phone cannot be recognised by its shape. A database check forbids the narrow scope for pilot traffic. Request data never chooses it.

### 12. A write is proven, not assumed (phase 2, from E3 and E4)

We read the parcel before the first send. A matching 200 counts as proof only if nothing was ever unclear. After any doubt only a fresh read counts, and that doubt is never erased by a later 4xx. A resend uses the same key and body, and only after a read shows no change. Cost: at least one extra call per booking.

### 13. An unclear write blocks, even when a person must look (phase 2)

After 10 passes or 30 minutes the write goes to review. It still blocks a second booking on that parcel. An opt-out is different: it repeats hourly for 72 hours and raises an alert, while the customer is already silent on our side.

### 14. A second NDR needs proof (phase 2)

If a parcel has an open chat or a write, a newer NDR row alone does not reopen it. The TMS timeline must end in a failed delivery that is newer than ours and newer than our last booking request. Otherwise a late or repeated row could allow a second booking. Assumption: the real TMS reports it this way. We have not seen a second failure on the sandbox.

### 15. A constant slow walk instead of an hourly sweep (phase 2, from E12)

New NDRs come last and bookings shift pages, so page 1 says nothing. We walk all pages every 20 minutes and check the end every five. If no walk finished within the hour, or staff ask for a sync, the same walk speeds up. There is never a second reader. When rows disappear during a walk it steps back, so none is skipped.

### 16. Call lanes have ceilings (phase 2)

Of 28 calls, polling may use 14, reconciliation 20, starts 24 and customers 27. The last one is kept for STOP. Waiting work moves up one lane a minute, so nothing starves.

### 17. Two clocks (phase 2)

Only the leader lease uses database time, because two hosts must agree on it. Everything else uses the injected clock, so tests can move time.

### 18. Timers prove nothing (phase 2)

A due timer only means "look again". STOP, the latest message, the owner, the case and the mode are checked under lock before anything is sent. The handover is planned from the reminder that was really delivered, so a host that slept two hours still leaves the customer a full hour. Openers are off until a tenant opts in.

### 19. A pincode answer is kept for a day, an error never (phase 2)

Only a real yes or no from the TMS is stored, per tenant and as a digest. A failed lookup is raised as a failure, not reported as "not served".

### 20. STOP wins until the request leaves (phase 2)

A wait for a call slot can take many seconds. We used to check first and wait afterwards, so a STOP during the wait did not prevent the booking. Now we take the slot, check under the locks, and send at once. A slot pays for exactly one write. The call counts from the moment the checks end, not from when the slot was given, because slow checks once let 31 calls into one minute. If the key was paused meanwhile, the write waits for a new slot. Cost: a refused check wastes a slot. A STOP that arrives after the checks cannot recall the request. That write is checked silently.

When a read or a refusal shows that the customer opted out at the TMS, we record STOP in the same pass, even if our write is in doubt. An unsent write is cancelled. One in doubt is only verified, silently, and never sent again. A chat that was silenced through another parcel of the same customer ends as `OPTED_OUT` when its write settles.

### 21. Row locks that let events through (phase 2)

The parcel, chat and contact locks are `FOR NO KEY UPDATE`. They still exclude each other, but storing a row that points to the parcel, such as an event, no longer waits for them. With `FOR UPDATE`, STOP and the job runner could deadlock after a sleep. Open for phase 3: the inbound handler that calls `record_stop` must retry when Postgres reports a deadlock or a lock timeout. The limit in `short_transaction` is 3 seconds.

### 22. One parcel has one owner per TMS key (phase 2)

Pilot and demo tenants may share a key, and our guards against double booking work per tenant. Both could have booked the same parcel. The database now allows a parcel once per key. The first tenant that imports it owns it, and the other skips it. Cost: the demo flow must import its parcel right after creating it, or the pilot walk may take it first.

### 23. A slow read cannot reopen a booked parcel (phase 2)

A read that began before a booking still shows the older failure. The failure in the timeline must therefore also be newer than our last booking request. Six real answers without proof end the check. A read that fails on the way uses up no try. An older case that is still waiting becomes `superseded` when a newer one is active.

### 24. Work that matters is never dropped (phase 2)

Only failures in a row count against a job, and a planned postponement resets the count. Reminders, handovers and evidence checks never end by failing. They are tried once an hour, and one `job_stuck` event is stored when the 12th try starts. It is stored together with the count, so a crash cannot skip it. The exception is an evidence check of an expired judge tenant. It ends, because the key may be gone. Re-reads end after 12 failures, because a newer hint or the next walk replaces them. A re-read gives up its dedupe key when it starts, so a later hint queues a new one. If it fails, it takes the key back, or ends when a newer one is waiting. So an outage cannot pile up re-reads of one parcel. A new hint for a re-read that waits for a retry starts it within 30 seconds and gives it all its tries again.

### 25. One bad row does not hide a page (phase 2)

An NDR row that we cannot read used to block its page and every later page. Now it is skipped and counted in `ndr_rows_unreadable`, and the rest is stored. So is a row with an impossible time such as `0001-01-01`, which would count as a delay of 2,000 years. NUL characters are removed, because Postgres cannot store them. Broken characters, such as half an emoji where a remark was cut off, are replaced. If the end of the list still cannot be read, the walk goes on without it. A direct read of one parcel still fails on such a row, because leaving it out would look like "no failed delivery".

### 26. The 30 minute limit also holds after a sleep (phase 2)

A write in doubt goes to a person after 10 passes or 30 minutes, also when the host slept through that time. The first pass on wake still reads and may resend with the same key. If that pass fails too, a person decides.

Our own fault test T1 broke this limit twice and left 2 to 21 of its 1,000 bookings with a person. None was booked twice. First it started the simulated worker too late. Then its clock ran on while the database worked, so a 20 second pass was over before its first call. We first blamed retries that wait behind live customers. That was wrong: with a correct clock, T1 passes with or without a change to the lanes. The test now moves time only when nobody is working.

### 27. Retries rise one lane, not two (phase 2)

A waiting call moves up one lane a minute, but a retry pass lasts only 20 seconds and then forgets its wait. So a write older than a minute now starts in the lane of new chats. We first let it rise into the lane of live customers. In a simulated outage, a few old writes then took the calls of 6 to 12 of 27 live bookings. With this limit it is 1 of 27, and none without the rise. If live customers alone fill a key for 30 minutes, an older write goes to a person.
