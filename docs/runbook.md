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

## Deploy (Render Free and Supabase Free)

Not done yet. The owner creates both accounts and enters every secret. Do not enable billing.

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
- `APP_ENCRYPTION_KEY`, `PHONE_HASH_SECRET` and `TENANT_HASH_SECRET` protect stored data from phase 2 on. Changing them later makes old records unreadable or unmatched.

## Sandbox probes

Reads need no flag. Writes need `--allow-sandbox-writes` and touch only NDRs that the probe creates. Never point it at a judge or production key.
