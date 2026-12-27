# Runbook

Every command also works as `make <target>`. Options go into `ARGS`, for example `make smoke ARGS="--url https://..."`.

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

## Courier writes, opt-outs and polling

Run these checks against `DATABASE_URL`. Use counts and event codes to investigate without displaying customer data.

| Question | Where to look |
|---|---|
| Is a write stuck? | `select state, action, count(*) from recovery.outbox group by 1, 2`. The worker checks `UNCERTAIN` and can move it to `REVIEW`. A person must investigate. A second booking stays blocked |
| How do I resolve `REVIEW`? | `POST /api/desk/writes/{id}/verify` reads the parcel once. A `proven` result completes the write. Staff can explain the outcome if contact is allowed. Otherwise the lock stays in place. Compare the TMS record with the confirmed offer and coordinate any correction there. Never resend the write manually. |
| Did the TMS get every STOP? | `opt_out` rows that are not `SUCCEEDED`, and the event `opt_out_sync_alert`. Outbound messages are already suppressed locally |
| Are new failures found in time? | `select completed_at, last_total, worst_lag_seconds, missed_targets, worst_pass_seconds from recovery.tms_scans` |
| Who uses the call budget? | `recovery.tms_call_counts`, per hour and lane, with the longest wait |
| Did a finished booking change later? | The event `drift_found`. We report it and do not repair it |
| Was the host asleep? | The event `job_late` with `late_seconds` |
| Is a timer stuck? | The event `job_stuck`, stored when the 12th try in a row starts, with the job `kind`. See below |
| Does the TMS send rows we cannot read? | The event `ndr_rows_unreadable` with a `count` for one page of the scan. See below |

**`job_stuck`.** A reminder, handover or evidence check keeps failing. It is not lost: it is tried again every hour. Find the cause in the logs under `job_failed`, which gives the kind and `error_type`, and fix that. The job then finishes by itself, so do not delete or change its row. Until then, look after that parcel by hand.

**`ndr_rows_unreadable`.** The scan stores valid rows and skips unreadable ones. Customers in skipped rows receive no outreach. The event contains only a count. Compare open NDRs in the TMS with local parcels, handle missing cases manually and report malformed rows to the TMS team. Each scan can count the same open row again roughly every 20 minutes. Do not sum those counts.

Bulk reading starts when `TMS_API_KEY` and the storage secrets are set. Demo and judge tenants can store chat and shipment data independently of that key.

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
| 503 with `Retry-After` | The outcome is unresolved. Wait for the specified interval and repeat the same message. It joins the existing write. A refusal can cancel an unsent write. If the courier record remains unavailable after dispatch, each new message triggers a verification read for up to 30 minutes before handover. |

For repeated 503 responses, check `/readyz`, then the longest wait in `recovery.tms_call_counts`, then `UNCERTAIN` rows in `recovery.outbox`. One key can finish about eight bookings a minute.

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
| `STAFF_ACCESS` | `name:code,name:code`, each code at least 24 random characters. Without it, or without `TMS_API_KEY`, nobody can sign in as staff. A new code ends the open sessions of that person |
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

**Before you rely on `CLIENT_IP_HEADER`:** it must be a header that a visitor cannot write. Set it on the deployed service. Then open four demos from one computer within ten minutes, each time in a new private window and with a different made-up value for that header. The fourth one must be refused. If it opens, a visitor can avoid the limit or exhaust another visitor’s quota, so clear the setting again.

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

## What a rescue costs

Results calculates **Cost for each rescue** from stored usage and server settings. Set `COST_ASSUMPTIONS` to a single JSON line with a source and date. Without the required prices the estimate stays **Unknown**. See `CostAssumptions` in [app/config.py](../app/config.py) for all fields and the [pricing example](eval-report.md#modeled-cost-per-rescue) for the arithmetic. The following configuration uses illustrative rates.

```json
{"source": "Example, not real prices", "as_of": "2026-12-26", "inr_per_opener": "0.50", "inr_per_reminder": "0.50", "inr_per_reply": "0", "allowance_left_inr": "0", "staff_minutes_per_chat": "4", "staff_inr_per_minute": "3"}
```

| Question | Answer |
|---|---|
| Which part is missing? | `GET /api/desk/metrics` names it under the cost. A missing price is unknown, never ₹0 |
| What is divided by what? | The cost of all chats, failed ones too, by the rescued parcels. A return or a change without proof is no rescue |
| Who sees the prices? | Everybody who opens the results, visitors of the demo too. Do not enter confidential ones |
| Is the free plan in it? | No. What we pay today stands beside the estimate and is not mixed into it |

## Deploy (Render Free and Supabase Free)

[PhirSe](https://phirse-ai.onrender.com) was deployed on 27 Dec 2026. See the [handoff](HANDOFF.md) for the verified revision. Keep secrets in the service environment. Do not add a payment method or accept an upgrade. Free sleep and project pausing policies were checked on 27 Dec 2026.

**Existing service.** The hosted judge routes are enabled in the Render environment. The Blueprint still defaults to `EVAL_HOOKS_ENABLED=false` for a fresh install. Check this setting after every Blueprint sync. If it changes, repeat step 12 below. The read-only smoke command with `--hooks-enabled` skips the disabled-route checks. Only the judge smoke test exercises the complete conversation and verifies the courier record.

### Free limits

| Limit | What happens at the limit | Source |
|---|---|---|
| 750 running hours per month for all free services of the Render workspace. One service that never sleeps needs 744 in a month of 31 days, so run no second one | Render stops all free web services until the next month | [Render Free](https://render.com/docs/free) |
| The service sleeps after 15 minutes without a request | Waking takes about one minute, so the first visitor waits | [Render Free](https://render.com/docs/free) |
| 5 GB outgoing traffic per month. Pages, database calls and courier calls all count | Without a payment method, the free services stop until the next month | [Bandwidth](https://render.com/docs/outbound-bandwidth) |
| 500 build minutes per month | Without a payment method, no new builds until the next month. The running version stays | [Build pipeline](https://render.com/docs/build-pipeline) |
| Unusually high traffic that the service itself starts. Render names no number | Render may suspend the service, and only a paid plan restores it. It may also restart a free service at any time | [Render Free](https://render.com/docs/free) |
| Supabase: 500 MB per database, 5 GB outgoing traffic, two free projects | Not read. Look at the usage page of Supabase before judging starts | [Supabase billing](https://supabase.com/docs/guides/platform/billing-on-supabase) |
| Supabase: 7 days with little database use | It pauses the project. A warning comes by email about a week before. Use **Resume project** within one year | [Project pausing](https://supabase.com/docs/guides/platform/free-project-pausing) |
| 15 connections through the session pooler. One copy of the app keeps at most 5, and two copies run for a short time during a deploy | New connections fail | [Compute](https://supabase.com/docs/guides/platform/compute-and-disk) |

### First deployment

**1. Push the branch.** Render builds the revision on GitHub. Verify the branch and commit before deploying.

- Check: the branch on GitHub shows `render.yaml`, `Dockerfile` and `results/latest.json`, and its newest commit is the one you tested.

**2. Create the database.** In the [Supabase dashboard](https://supabase.com/dashboard), create an organization on the Free plan and a project in it.

- Region: the same place as the Render service, which `render.yaml` puts in [Singapore](https://render.com/docs/regions). Choose the specific region [Southeast Asia (Singapore), `ap-southeast-1`](https://supabase.com/docs/guides/platform/regions). Neither host can change the region later.
- Database password: a long one with letters and digits only. Other characters may need [percent-encoding](https://supabase.com/docs/guides/database/connecting-to-postgres) in the address. Save it at once, because Supabase does not show it again.
- Check: the project is ready and its page opens without an error.

**3. Close the Supabase web API.** The app does not use it. Open the [Data API settings](https://supabase.com/dashboard/project/_/integrations/data_api/settings) and turn **Enable Data API** [off](https://supabase.com/docs/guides/api/securing-your-api).

- If you leave it on, `recovery` must never be in the list **Exposed schemas**. By default only `public` [is in it](https://supabase.com/docs/guides/api/using-custom-schemas).

**4. Copy the database address.** Click **Connect** at the top of the project, choose **Session pooler** and copy the address. Put the password from step 2 in the place of the placeholder. It looks like this:

```text
postgresql://postgres.<project>:<password>@<something>.pooler.supabase.com:5432/postgres
```

- Use this one, because it works [over IPv4](https://supabase.com/docs/guides/database/connecting-to-postgres). The direct address of a free project needs IPv6.
- The port must be 5432. The app refuses 6543.
- Add nothing for SSL. The app sets `sslmode=require` itself and refuses a weaker mode.

**5. Make the secrets on this computer.** Run this in PowerShell once for each of `PHONE_HASH_SECRET`, `TENANT_HASH_SECRET`, `DEMO_SESSION_SECRET` and, if you want it, `WEBHOOK_SECRET`:

```powershell
python -c "import secrets; print(secrets.token_urlsafe(48))"
```

Run this once for `APP_ENCRYPTION_KEY`. It needs exactly this format:

```powershell
python -c "import base64,os; print(base64.urlsafe_b64encode(os.urandom(32)).decode())"
```

Run this once for each person at the desk, for `STAFF_ACCESS`:

```powershell
python -c "import secrets; print(secrets.token_urlsafe(24))"
```

- Save all values in a password manager. Do not put them in a chat, a commit or a screenshot. Do not reuse the values of the local `.env`.
- `APP_ENCRYPTION_KEY`, `PHONE_HASH_SECRET`, `TENANT_HASH_SECRET` and `DEMO_SESSION_SECRET` must all differ, or the app does not start.
- Keep them for the life of the database. See "Secrets" below.

**6. Connect Render.** Sign in to the [Render dashboard](https://dashboard.render.com). Click **New > Blueprint**, then **Connect** beside the repository. Give the Blueprint a name and choose the branch from step 1. ([Render's steps](https://render.com/docs/infrastructure-as-code))

- If the repository is not in the list, Render has no access to it yet. Give it access to this one repository only.
- Check that the plan shows one free web service, `phirse-ai`, and no database. If an earlier service exists, keep it inactive so only one worker runs.

**7. Type the values.** Render asks for them [only now](https://render.com/docs/blueprint-spec). Later you change them on the service.

| Setting | Value | Without it |
|---|---|---|
| `DISPLAY_NAME` | The Blueprint sets `PhirSe` | Uses the application default |
| `PUBLIC_URL` | The Blueprint requests `https://phirse-ai.onrender.com`. Verify the assigned address in step 9 and after each sync | The app does not start |
| `DATABASE_URL` | The address from step 4 | The app starts, but `/readyz` stays 503 and nothing works |
| `APP_ENCRYPTION_KEY`, `PHONE_HASH_SECRET`, `TENANT_HASH_SECRET`, `DEMO_SESSION_SECRET` | From step 5 | The app does not start |
| `DEMO_TMS_API_KEY` | Optional. A sandbox key only for the demo. Not the one in `TMS_API_KEY`, not a judge key | No public demo (503) |
| `TMS_API_KEY` | Optional. Our own sandbox key | No parcels of our own are read, and no staff member can sign in. Demo and judge hooks still work |
| `GEMINI_API_KEY`, `GROQ_API_KEY` | Optional. Keys of accounts without billing | The rules answer alone |
| `STAFF_ACCESS` | Optional. `name:code,name:code`, names in lower case, codes from step 5. It also needs `TMS_API_KEY` | Nobody can sign in as staff |
| `WEBHOOK_SECRET` | Optional. From step 5 | No webhook. The app still asks the courier regularly |
| `CLIENT_IP_HEADER` | Leave empty now. See step 11 | No limit of new demos for each address |
| `COST_ASSUMPTIONS` | Optional. See "What a rescue costs" | The cost stays "Unknown" |

Two more settings are not in `render.yaml`. Add them under **Environment** if you want them: `OPS_CONTACT`, a contact for the polite goodbye, and `OPENERS_ENABLED`. While that one is off, which is the default, we never write first to our own customers.

Render's documentation does not say whether a field may stay empty. The app treats empty as missing. If the form insists on a value, do not invent one: remove that optional line from `render.yaml`, push, and add the setting later on the service.

**8. Start it.** Click **Deploy Blueprint** and open the log of the service. The database tables are made at the start, before the app answers.

- Good: the log shows `schema_ready`, then `started`, and Render shows the deploy as live.

| What you see | Cause and next step |
|---|---|
| The build fails | Read the last lines of the build log. Nothing went live |
| `Configuration refused:` and names of settings | The line names the setting and the rule. Correct it as in step 9 |
| `database_unreachable_at_start` | Wrong password or address, or the project is paused. The app stays alive and tries again. After you correct `DATABASE_URL`, deploy again |
| The app ends with a migration error | Do not change tables by hand. Keep the log and correct the code |
| No healthy answer in 15 minutes | Render [cancels the deploy](https://render.com/docs/health-checks). Read the log |

**9. Correct `PUBLIC_URL`.** Copy the `https://...onrender.com` address that Render shows. If it is not the one from step 7, open the service, click **Environment**, then **Edit**, change `PUBLIC_URL`, and choose [**Save and deploy**](https://render.com/docs/configure-environment-variables). This uses the finished build again. If there is no finished build yet, choose **Save, rebuild, and deploy**. **Save only** changes nothing until the next deploy.

**10. Turn automatic updates of the Blueprint off.** Open the settings page of the Blueprint and set [**Auto Sync** to **No**](https://render.com/docs/infrastructure-as-code). Otherwise a push that changes `render.yaml` deploys by itself. Every sync also sets the values written in `render.yaml` again, so it would switch the judge hooks off.

**11. Check the service.** Open the address in a browser and wait until our page appears. Render shows its own loading page while a service wakes. Then run the read-only check:

```powershell
python -m tools.tasks smoke --url https://YOUR-SERVICE.onrender.com
```

- Good: every line says `PASS` and the end says `Smoke: ok`. If `/readyz` fails, use the table under "Is it healthy?".
- With `DEMO_TMS_API_KEY` set, also check the demo. This writes made-up parcels to the sandbox:

```powershell
python -m tools.tasks smoke-desk --allow-sandbox-writes --url https://YOUR-SERVICE.onrender.com
```

- Optional: set `CLIENT_IP_HEADER` to `CF-Connecting-IP`. A [Render article](https://render.com/articles/host-pocketbase-on-render) says that Cloudflare writes it and answers 403 to a public request that brings its own. Do not use `X-Forwarded-For`: the app expects one single address. Then do the test under "Before you rely on `CLIENT_IP_HEADER`". A 403 for a made-up value is good. Also open four demos without a made-up value: the fourth must be refused.
- Render [compresses answers](https://render.com/docs/docker). To see it, open the network view of the browser and look for `content-encoding` at a `.js` file.
- Render allows an answer to take [up to 100 minutes](https://render.com/docs/render-vs-vercel-comparison). Our own limit for a booking is 15 seconds.

**12. Turn the judge hooks on, last.** `smoke-eval` calls the hooks, so on the deployed address it can pass only while they are on. First run it without `--url`. Continue only if it ends with `Judge check: ok`:

```powershell
python -m tools.tasks smoke-eval --allow-sandbox-writes
```

Then set `EVAL_HOOKS_ENABLED` to `true` under **Environment** and choose **Save and deploy**. When the deploy is live, run at once:

```powershell
python -m tools.tasks smoke-eval --allow-sandbox-writes --url https://YOUR-SERVICE.onrender.com
```

- Good: `Judge check: ok`. Leave the hooks on, and give the address to the judges only now.
- `start answered 404`: the hooks are still off, or the new deploy is not live yet.
- Any other failure: set `EVAL_HOOKS_ENABLED` back to `false`, choose **Save and deploy**, and find the cause.
- From now on the read-only check needs one more word:

```powershell
python -m tools.tasks smoke --hooks-enabled --url https://YOUR-SERVICE.onrender.com
```

**13. Write it down.** Put the address, the revision from `/api/meta`, the `/readyz` result, the time of the first start and the results of the checks in `docs/HANDOFF.md`. No secrets.

### During judging

On 27 December 2026 the PhirSe Blueprint showed **Sync paused** after a reload. Leave **Auto Sync** at **No**. A manual Blueprint sync can still restore the disabled judge default. For a normal application release, use the service deploy controls below. After a deliberate configuration sync, check both judge routes again.

The free [cron-job.org console](https://console.cron-job.org/) runs **PhirSe health check** every ten minutes in Asia/Kolkata through 31 January 2027 at 23:59 IST. It sends an unauthenticated GET to [the public liveness endpoint](https://phirse-ai.onrender.com/healthz) with a 30-second timeout. There is no request body, custom header or saved response body. Failure, recovery and automatic-disable notices are enabled. The first scheduled run returned HTTP 200 in 771 ms at 20:20:12 IST on 27 December 2026. Open **Cronjobs → History** to inspect status, latency and missed runs. Avoid creating a second schedule.

On an alert, check the last successful run, then open [readiness](https://phirse-ai.onrender.com/readyz) and compare [the revision](https://phirse-ai.onrender.com/api/meta) with the [release handoff](HANDOFF.md). A cold start can return 502 before the container is ready. Wait a minute and retry the read. For persistent failures inspect Render events, free allowances and database status. Do not resend a courier write as a probe. Review [Render terms](https://render.com/terms) and [workspace usage](https://dashboard.render.com/billing) before extending monitoring. Confirm the job has expired after judging.

`/healthz` does not touch the database. While the app is awake, its worker does. We have not confirmed that this is enough to stop Supabase from pausing the project, so open the project once a week and read its emails.

### Deploy a new version

1. Run `python -m tools.tasks check` and `python -m tools.tasks test`. Push to the branch that Render uses.
2. On the **Deploys** page of the service, click [**Manual Deploy > Deploy latest commit**](https://render.com/docs/deploys). With **Auto Sync** off, a push alone deploys nothing.
3. Check that `/api/meta` shows the new revision. Then run the checks of steps 11 and 12.

If the new version does not start, Render keeps the old one running. Changes in `render.yaml` need **Manual sync** on the page of the Blueprint. That sets `EVAL_HOOKS_ENABLED` to `false` again, so do step 12 once more. New `sync: false` settings are ignored there: add them under **Environment**.

### Go back to the old version

1. On the **Deploys** page, click [**Rollback**](https://render.com/docs/rollbacks) beside the last good deploy, then **Rollback to this deploy**.
2. Check `/api/meta` and `/readyz`, then run the smoke check.

- The free workspace keeps the last 5 builds, and a build of a free service [for 7 days](https://render.com/docs/rollbacks). For an older version use **Manual Deploy > Deploy a specific commit**.
- The old deploy brings its old settings back too, also `EVAL_HOOKS_ENABLED` and `AI_ENABLED`. The next normal deploy uses the saved settings again.
- The database does not go back. If the newer version changed the tables, the older one does not start, and the newer one stays live. Then correct the code and deploy a new version.

### Switch the AI off

1. Open **Environment** and add `AI_ENABLED` with the value `false`. It is not in `render.yaml`, so you add it by hand.
2. Choose **Save and deploy**. The rules then answer alone. STOP, bookings and the desk go on.
3. To switch it on again, set the value to `true` and choose **Save and deploy**.

## Database

`python -m tools.tasks migrate` upgrades the database in `DATABASE_URL`. Starters queue on a lock, so running it twice is safe. Tests use only `TEST_DATABASE_URL` and refuse servers on other machines.

## Secrets

- Real values live in `.env`, the host dashboard, or `private/`. All are ignored by Git and Docker.
- Before every commit: `python -m tools.tasks guard`. It also searches for exact copies of this machine's secrets.
- If a secret leaks, replace it at the provider first, then clean up.
- `APP_ENCRYPTION_KEY`, `PHONE_HASH_SECRET` and `TENANT_HASH_SECRET` protect stored data. Changing them makes old records unreadable or unmatched, and STOP records would no longer match. There is no key rotation yet.

## Sandbox probes

Reads need no flag. Writes need `--allow-sandbox-writes` and touch only NDRs that the tool creates. `write-check` sends our real write code through the same disposable tenant and prints states and counts only. Never point it at a judge or production key.

## Incident response

1. **Contain the affected tenant.** Pause automation in its desk settings. Confirm the mode in a new read. STOP and reconciliation continue. Take over open cases and leave a named operator responsible until handback. If the affected brand shares a tenant, pause that tenant while isolating the cause. Demo settings cannot pause judges.
2. **Courier outage.** Compare readiness with courier timeouts, HTTP status counts and rate-limit cooldowns. Preserve leases, outstanding writes and original keys. A timeout can hide a completed effect. Wait for the worker's read, then use the desk's read-only verification on review cases. Check every unresolved case before resuming.
3. **Wrong booking.** Open the timeline and compare the original request, latest read-back, confirmation, payload and courier evidence in IST. Filter by brand, language, date and slot where available and review similar timelines. Escalate correction to courier operations. There is no undo endpoint. Never post a replacement to find out what happened.
4. **STOP complaint.** Pause, compare the acknowledgement time with subsequent deliveries, and verify suppression across shipments and outstanding opt-out sync. Route the issue internally. Do not contact a suppressed person for clarification. Preserve suppression records. Fix the cause, reproduce the race locally and check for further sends before resuming.
5. **Model outage.** Check provider status counts and exhaustion. Let local rules and staff handle ambiguous requests. Disable AI per tenant or use the service switch above. Never forward unmasked input to a replacement provider. Check a synthetic conversation before switching back.

Use only opaque case references, event codes and times in incident notes. Any duplicate booking or message after acknowledgement keeps automation paused until explained and tested.

## Keeping the review site available

Through **31 January 2027**, check the public demo and readiness daily, watch provider notices and check workspace hours, build minutes, database size and outbound traffic. A full January is 744 hours, leaving six of 750 hours if no other service uses the pool. A process ping cannot verify database activity. Review [Render sleep and quotas](https://render.com/docs/free) and [Supabase pausing](https://supabase.com/docs/guides/platform/free-project-pausing) before relying on free hosting. If paused, resume the existing database, wait for schema and leader readiness, inspect late work and run the read-only smoke test. The free plan provides no uptime guarantee. We have no paid failover.

**Data cleanup.** Use synthetic data only. Explicitly sign out demos. Their access otherwise expires after six hours. Judge conversations are available for 14 days after the last start. These limits do not delete stored events. Keep the same secrets and database throughout review. After review, reconcile open writes, disable judge access, close sessions and inventory retained records and backups. Get the data owner's retention decision before removing a dedicated test project or revoking test credentials. Never drop shared tables, clear opt-outs or delete unresolved write evidence as routine cleanup. No automatic purge is claimed.
