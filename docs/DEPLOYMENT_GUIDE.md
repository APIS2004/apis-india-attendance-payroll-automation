# Deployment guide

Detail: `docs/DEPLOYMENT.md` (first installation), `docs/devops/DEPLOYMENT_ARCHITECTURE.md`, `docs/devops/STAGING_PRODUCTION_GUIDE.md`.

## How production is deployed (pull-based, already in place)

The server task **"APIS GitHub Auto-Sync"** (every 5 minutes, `deploy/scripts/sync_from_github.ps1`) deploys a new commit on
`main` only when **every CI check of that commit passed**, outside the job windows (08:45–11:15 and 23:15–23:45 IST), and
when no job is running. Steps: pre-deploy database backup → fast-forward → `pip install -r requirements.txt` → UI build →
`main.py check` + `main.py init-db` (migrations, roles) → restart → `/api/health` must report the new commit. A failure
before any migration puts the previous commit back; a failure after a migration is not rolled back automatically (see
`BACKUP_AND_ROLLBACK.md`). Every attempt is logged in `<logs>\deployments.jsonl`.

**Therefore merging to `main` = deploying to production.** It is done only with the owner's explicit approval.

## Environments

| | CI | Staging / UAT | Production |
|---|---|---|---|
| Code | PR / branch | `develop` (`setup_staging.ps1`, port 8100) | `main` (port 8000 behind IIS) |
| Data | synthetic | **synthetic only** (`main.py demo`) — no copy of production data without HR's written authorisation | real |
| Email | none | test mode (outbox) | live, after approval |

## Release R1 (P1–P8) — specific steps

Changes in this release: Pocket HRMS sync moves from the web app to a scheduled task; two **additive** migrations
(`0021_pocket_hrms_history`, `0022_user_session_controls`); new roles text in `config/security.yaml`.

Before:
1. PRs merged in order into `develop`: data platform → Command Centre → P5 → P6 → P7 → P8. CI green on `develop`.
2. Staging updated from `develop`; staging checklist (`STAGING_PRODUCTION_GUIDE.md` §2) done.
3. Window agreed (not 08:45–11:15 or 23:15–23:45 IST); HR told not to approve emails during it.
4. Latest nightly backup SUCCESS (Automation screen).

Release:
5. Release PR `develop → main` approved and merged by the owner → the auto-sync deploys within 5 minutes (it takes a
   fresh backup first because the release has migrations).
6. **Same window, on the server (elevated PowerShell):**
   `.\deploy\scripts\register_pocket_sync.ps1 -User <service account>` — until this runs, Pocket HRMS data stops
   refreshing (the in-app 2-minute thread is gone; the monitor alerts on stale data).
7. Existing users keep their passwords; their open sessions end once (old tokens have no session version).

After:
8. `/api/health` ok with the new commit; `main.py check` clean; `main.py monitor` shows no FAIL.
9. Sign in; open Command Centre, Sync Centre (wait for the first scheduled run), Upload pages, Approve emails (read-only —
   **no real test emails**), Administration → Audit log.
10. `main.py pocket-sync` once manually if you do not want to wait 15 minutes.
11. Next morning: check the 09:30 / 10:00 / 10:30 jobs on the Automation screens.

Rollback: `BACKUP_AND_ROLLBACK.md` §3.
