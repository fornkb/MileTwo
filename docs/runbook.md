# Runbook

Every command also works as `make <target>`.

## Run locally

Needs Python 3.12, uv, Node 22.12 or newer, and Docker.

```powershell
python -m tools.tasks setup
```

```powershell
python -m tools.tasks dev
```

`dev` starts Postgres on port 55432, migrates it and serves http://127.0.0.1:8000. Run `npm run build` in `web/` first to see the page.

## Is it healthy?

| Check | Meaning | If it fails |
|---|---|---|
| `/healthz` 200 | The process answers. Nothing else is checked | Restart, then read the logs |
| `/readyz` database `not_configured` | `DATABASE_URL` is empty | Set it |
| `/readyz` database `unavailable` | No answer within 2.5 s | Check the provider. The app recovers by itself |
| `/readyz` schema `mismatch` | Migrations are behind or ahead of this build | Run `migrate`, or redeploy the matching version |
| `/readyz` worker `stale` | No live leader lease for up to 30 s | Look for `worker_tick_failed` in the logs |

## Writes, STOP and reading

Nothing here needs customer data. Run the queries against `DATABASE_URL`.

| Question | Where to look |
|---|---|
| Is a write stuck? | `select state, action, count(*) from recovery.outbox group by 1, 2`. `UNCERTAIN` resolves by itself. `REVIEW` needs a person. It blocks a second booking, and no button lifts that |
| What to do with `REVIEW` | Verify it first: `POST /api/desk/writes/{id}/verify` reads the parcel once. `proven` ends the write as done, and the person tells the customer. Any other finding changes nothing: compare the parcel in the TMS with the confirmed offer and act there. Never send the write again by hand |
| Did the TMS get every STOP? | `opt_out` rows that are not `SUCCEEDED`, and the event `opt_out_sync_alert`. The customer is already silent on our side |
| Are new failures found in time? | `select completed_at, last_total, worst_lag_seconds, missed_targets, worst_pass_seconds from recovery.tms_scans` |
| Who uses the call budget? | `recovery.tms_call_counts`, per hour and lane, with the longest wait |
| Did a finished booking change later? | The event `drift_found`. We report it and do not repair it |
| Was the host asleep? | The event `job_late` with `late_seconds` |
| Is a timer stuck? | The event `job_stuck`, stored when the 12th try in a row starts, with the job `kind`. See below |
| Does the TMS send rows we cannot read? | The event `ndr_rows_unreadable` with a `count` for one page of the walk. See below |

**`job_stuck`.** A reminder, handover or evidence check keeps failing. It is not lost: it is tried again every hour. Find the cause in the logs under `job_failed`, which gives the kind and `error_type`, and fix that. The job then finishes by itself, so do not delete or change its row. Until then, look after that parcel by hand.

**`ndr_rows_unreadable`.** The other rows of the page were stored, but the parcels in the skipped rows are not, so nobody contacts those customers. The event gives only a count. Compare the open NDRs in the TMS with our parcels, handle the missing ones by hand, and report the rows to the TMS team. The same row is counted again on every walk while it is open, about every 20 minutes, so do not add the counts up.

Reading starts by itself when `TMS_API_KEY` and the storage secrets are set. Without them the service stores no customer data.

**Webhook.** Set `WEBHOOK_SECRET`, then register `https://YOUR-SERVICE/hooks/tms/<secret>` at the TMS. Our logs show only the route pattern. The host's own request log may still show the full path, so treat the secret as replaceable: change it, then register again.

**Key change.** Changing `TMS_API_KEY` creates a new tenant. STOP records of the old one do not carry over, so finish that move with the owner first.

## Judge test hooks

`EVAL_HOOKS_ENABLED=true` opens two routes. Anything else answers 404. They need `DATABASE_URL` and the storage secrets, not `TMS_API_KEY`: every caller brings an own sandbox key.

| Answer | Meaning |
|---|---|
| 200 with `messages: []` | On purpose silent: after STOP, or while a person has the chat |
| 401 | The TMS refused the key, or it is one of our own keys |
| 404 | The TMS has no failed delivery for this AWB, or the conversation ID is unknown, or its chat was last started more than 14 days ago |
| 422 | The body does not fit, for example more than 1,000 characters |
| 503 with `Retry-After` | Not known yet. The booking may still complete. The same message again joins it and never books twice. A "no" takes it back if it has not left yet. This also holds when the TMS refuses to show us the parcel after a request: each new message reads once more, for up to 30 minutes, and then a person takes over |

Look at many 503 answers in this order: `/readyz`, then the longest wait in `recovery.tms_call_counts`, then `UNCERTAIN` rows in `recovery.outbox`. One key can finish about eight bookings a minute.

Check the whole path on the sandbox. It creates its own tenant and parcels, books, and opts out:

```powershell
python -m tools.tasks smoke-eval --allow-sandbox-writes
```

Without `--url` it starts the app from this folder on a throwaway database. With `--url https://YOUR-SERVICE.onrender.com` it tests the deployed one. Never use it with a judge key. It prints states, counts and seconds only.

## AI, first messages and the desk

| Question | Where to look |
|---|---|
| Is AI on? | `AI_ENABLED`, plus `GEMINI_API_KEY` or `GROQ_API_KEY`. Without a key the rules work alone. `AI_ENABLED=false` switches both off at once |
| How often was a model asked, and did it help? | `select understood_by, provider, count(*) from recovery.turn_usage group by 1, 2` |
| A provider reports 429 | We pause it for the time it names, or 60 seconds. The other one or the rules take over. Do not enable billing |
| When do we write first? | Only for tenants that opted in, once per failed delivery. `QUIET_HOURS` holds first messages and reminders back, never answers |
| How do I change a text? | `app/templates.yaml`, in all four languages, then `python -m tools.tasks test`. A wrong or missing field stops the start |

Check a build with the private sample files, which never leave this machine. Both print counts and codes only:

```powershell
python -m tools.tasks eval
```

```powershell
python -m tools.tasks leak-test
```

Without the sample files `eval` says NOT RUN and ends with exit code 2, and `leak-test` uses made-up people only.

## Demo, staff and customer links

All of it needs `DEMO_SESSION_SECRET` and the storage secrets.

| Setting | Effect |
|---|---|
| `DEMO_TMS_API_KEY` | A sandbox key only for the public demo. Without it the demo answers 503. It must differ from `TMS_API_KEY` and from any judge key |
| `STAFF_ACCESS` | `name:code,name:code`, each code at least 24 random characters. Without it nobody can sign in as staff. A new code ends the open sessions of that person |
| `CLIENT_IP_HEADER` | Name of the header in which the host reports a visitor's address. Off by default. See below before you set it |

| Route | Who |
|---|---|
| `POST /api/demo/session`, `POST /api/staff/session`, `GET /api/session`, `POST /api/session/end` | Everybody, staff with a code |
| `GET /api/desk/cases`, `/api/desk/cases/{id}`, `/api/desk/changes`, `/api/desk/metrics`, `/api/desk/tests` | Signed in |
| `POST /api/desk/chats/{id}/take-over`, `/messages`, `/offers`, `/confirm`, `/confirm-recipient`, `/give-back` | Signed in, own tenant. The body has the `version` that the screen shows. 409 means it changed meanwhile, so load the case again. `message_id_reused` means that a `client_id` was used for something else |
| `POST /api/desk/writes/{id}/verify` | Signed in, own tenant. Reads the parcel once and never sends anything. Once in ten seconds for each write |
| `GET` and `PATCH /api/desk/settings`, `POST /api/ops/sync`, `GET /api/ops/sync/{job_id}` | Signed in, own tenant |
| `POST /api/demo/cases`, `/api/demo/chats/{id}/link`, `/api/demo/chats/{id}/skip-wait`, `GET /api/demo/status` | Visitors |
| `GET /api/chat/{token}`, `POST /api/chat/{token}/messages` | Whoever has the link |

`/api/desk/cases`, `/api/desk/changes` and `/api/desk/metrics` show our own parcels to staff. Add `source=demo` or `source=eval` for the others.

**Before you rely on `CLIENT_IP_HEADER`:** it must be a header that a visitor cannot write. Set it on the deployed service. Then open four demos from one computer within ten minutes, each time in a new private window and with a different made-up value for that header. The fourth one must be refused. If it opens, a visitor can avoid the limit or use up the places of somebody else, so clear the setting again.

| Question | Answer |
|---|---|
| The demo parcels do not appear | `GET /api/demo/status` counts prepared, pending, retrying and failed ones. Many visitors at once wait for free calls |
| A visitor cannot start a demo (429) | 60 are open, or 12 started within 10 minutes, or 3 from one address if that limit is on. It frees itself |
| A demo answers `demo_limit` | It has 300 stored messages. STOP still works. Leave it and start a new one |
| `wrote_in_old_chat` | The delivery failed again, and the customer wrote through the link of the older chat. `earlier` in the case names the older cases, and the message is there |
| `recipient_changed` | The TMS shows another customer ID or phone. Take the chat over, find out who gets the parcel, then `/confirm-recipient`. Old offers and the old link stay dead |
| A change ended with `too_old` | It could not be sent for 30 minutes, for example because the host slept. Nothing was booked. Ask the customer again |
| Stop the automation for a while | `PATCH /api/desk/settings {"mode": "paused"}`. STOP, checks of running writes and people go on. Judge chats never pause |
| A person left with chats open | Another person cannot take them over. Remove the name from `STAFF_ACCESS` only after the chats were given back |
| Two people see different data | Compare the cursor of `/api/desk/changes`. A long transaction on the database server delays the feed |

Check everything through the real process, first without a network, then on the sandbox (it creates its own tenant):

```powershell
python -m tools.tasks smoke-desk --fake
```

```powershell
python -m tools.tasks smoke-desk --allow-sandbox-writes
```

With `--url https://YOUR-SERVICE.onrender.com` the second one tests the deployed service, with the demo key that is set there.

## Deploy (Render Free and Supabase Free)

Not done yet. The owner creates both accounts and enters every secret. Do not enable billing. Turn the judge hooks on last, after `smoke-eval` passed on the deployed address.

1. Supabase: copy the **session pooler** string, port 5432. Confirm that `recovery` is not among the exposed API schemas.
2. Render: create a Blueprint from `render.yaml`. Health check path `/healthz`, plan Free, one instance.
3. Enter the values marked `sync: false`. `PUBLIC_URL` is the `https://...onrender.com` address Render shows for the service. Generation commands are in `.env.example`.
4. Migrations run before traffic is accepted. Check the result, read-only:

```powershell
python -m tools.tasks smoke --url https://YOUR-SERVICE.onrender.com
```

Record the URL, revision, `/readyz` result and observed proxy timeout in `docs/HANDOFF.md`.

An uptime monitor may call `/healthz` every 10 minutes during judging. First check the current host terms and remaining free hours, and set an end date.

## Database

`python -m tools.tasks migrate` upgrades the database in `DATABASE_URL`. Starters queue on a lock, so running it twice is safe. Tests use only `TEST_DATABASE_URL` and refuse servers on other machines.

## Secrets

- Real values live in `.env`, the host dashboard, or `private/`. All are ignored by Git and Docker.
- Before every commit: `python -m tools.tasks guard`. It also searches for exact copies of this machine's secrets.
- If a secret leaks, replace it at the provider first, then clean up.
- `APP_ENCRYPTION_KEY`, `PHONE_HASH_SECRET` and `TENANT_HASH_SECRET` protect stored data. Changing them makes old records unreadable or unmatched, and STOP records would no longer match. There is no key rotation yet.

## Sandbox probes

Reads need no flag. Writes need `--allow-sandbox-writes` and touch only NDRs that the tool creates. `write-check` sends our real write code through the same disposable tenant and prints states and counts only. Never point it at a judge or production key.
