# Deployment Guide (as implemented)

This complements `docs/DEPLOYMENT.md` (the project's own guide) with what the scripts **actually do** and where they disagree. The production server itself was not inspected (`ACCESS REQUIRED`).

## 1. Deployment architecture

```mermaid
flowchart TB
  subgraph WinServer["Windows Server (or HR PC)"]
    IIS["IIS site (HTTPS)<br/>URL Rewrite + ARR → http://127.0.0.1:8000"]
    Web["Task 'APIS Attendance Web'<br/>start_web.ps1 → pythonw main.py serve"]
    J1["Task 'APIS Daily Attendance' 09:30 → run-daily"]
    J2["Task 'APIS Database Backup' 23:30 → backup"]
    J3["Task 'APIS Monthly Summary' 10:00 → monthly"]
    J4["Task 'APIS Field Sales Daily' 10:00 → sales-run-daily"]
    J5["Task 'APIS Field Sales Monthly' 10:30 → sales-monthly"]
    DB[("data\\database\\attendance.db (SQLite WAL)")]
    Files[("data\\files: uploads, outbox, archive, backups, locks, sales_inbox")]
    Inbox[("data\\inbox (Pocket HRMS drops)")]
    Logs[("data\\logs: app.log + <job>_YYYY-MM.log")]
  end
  Users["HR browser"] --> IIS --> Web
  Web & J1 & J2 & J3 & J4 & J5 --> DB & Files & Logs
  J1 --> Inbox
  Web & J1 & J3 & J4 & J5 --> Gmail["Gmail API"]
  Web & J4 --> S3["Bizom S3 (selfies)"]
```

Two supported shapes exist in the repo:

| Shape | How | Auth | Port |
|---|---|---|---|
| **Single HR PC, no login** | `start.bat` / `stop.bat` | `auth.mode=none` (YAML default), loopback only | **8001** |
| **Server behind IIS** | `install.ps1` + `register_tasks.ps1` + IIS `web.config` | `AUTH_MODE=local`, `APP_ENV=production` | 8000 on 127.0.0.1 |

## 2. Prerequisites

- Windows, **Python 3.12** (64-bit, all users), Node.js + npm only where the frontend is built (`start.bat` builds it on first run if `frontend\dist` is missing).
- IIS with URL Rewrite and ARR (proxy enabled) for the server shape; an internal TLS certificate.
- ODBC Driver 18 only if `DB_PROFILE=mssql`.
- Server time zone India Standard Time (`tzutil /s "India Standard Time"`); the app itself computes IST explicitly.
- Outbound HTTPS to `oauth2.googleapis.com`, `gmail.googleapis.com`, Bizom S3 hosts; browsers need `tile.openstreetmap.org`.

## 3. Environment configuration

### 3.1 Files
| File | Role |
|---|---|
| `config/settings.yaml` | Defaults (app, storage, logging, uploads, session, rules, jobs, email, api, auth) |
| `config/database.yaml` | DB profiles (`dev_sqlite` for development and tests, `postgresql` for production) |
| `config/security.yaml` | Roles → permissions (synced by `init-db`) |
| `.env` (git-ignored) | Secrets and per-machine overrides; loaded with `override=False` (real env vars win) |
| `deploy/env/.env.production.example` | Production template (copied by `install.ps1` on first run) |
| DB `app_setting` | Rules and email options edited in the UI (override YAML) |

### 3.2 Environment variables (names only — values never documented here)
| Variable | Purpose |
|---|---|
| `APP_ENV` | `development` / `testing` / `production` (production enables strict guards) |
| `AUTH_MODE` | `none` / `local` |
| `APP_SECRET_KEY` | Session JWT + feedback-link HMAC + device-code HMAC; ≥ 32 chars required in production |
| `API_HOST`, `API_PORT`, `API_COOKIE_SECURE` | Bind address/port; secure cookie (must be true in production) |
| `APP_PUBLIC_URL` | Link shown in emails; enables Field Sales feedback links when non-localhost |
| `APP_STORAGE_DIR`, `APP_INBOX_DIR`, `APP_LOG_DIR`, `APP_LOG_LEVEL` | Folders / log level |
| `DB_PROFILE`, `DB_SQLITE_PATH` | Profile and SQLite path |
| `DB_HOST`, `DB_NAME`, `DB_PORT`, `DB_USER`, `DB_PASSWORD`, `DB_TRUSTED_CONNECTION`, `DB_DRIVER`, `DB_TRUST_SERVER_CERT` | SQL Server |
| `GMAIL_CLIENT_ID`, `GMAIL_CLIENT_SECRET`, `GMAIL_REFRESH_TOKEN` | Gmail API (refresh token written by `main.py gmail-auth`) |
| `APIS_APP_ROOT` | PowerShell scripts: app folder (default `C:\APIS_Attendance_Automation\app`) |
| Frontend build: `VITE_BASE_PATH`, `VITE_API_BASE`, `VITE_API_TARGET` | Sub-path hosting / API base / dev proxy target |

Production template values (non-secret, verified): `APP_ENV=production`, `AUTH_MODE=local`, `API_HOST=127.0.0.1`, `API_PORT=8000`, `API_COOKIE_SECURE=true`, `DB_PROFILE=postgresql`, folders under **`D:\APIS_Attendance_Automation\data\…`**.

## 4. Build process

```powershell
# developer PC
npm --prefix frontend install
npm --prefix frontend run build          # tsc -b && vite build -> frontend\dist (sourcemaps off, no inlined assets)
# server (elevated PowerShell, in the app folder)
.\deploy\scripts\install.ps1             # venv, pip install -r requirements.txt, .env from template (first run exits 2),
                                         # creates data folders, main.py check, main.py init-db
.\.venv\Scripts\python.exe main.py create-user --username hr.admin --display-name "HR Admin"
.\.venv\Scripts\python.exe main.py gmail-auth --login-hint <sender mailbox>
.\deploy\scripts\register_tasks.ps1 -User "DOMAIN\svc_account"     # or -System / -CurrentUser
.\deploy\scripts\register_sales_tasks.ps1 -User "DOMAIN\svc_account"   # Field Sales tasks (needs -User/password)
```

`install.ps1` runs `pip install --upgrade pip` every time (not pinned).

## 5. Scheduled tasks (verified from `register_tasks.ps1`, `register_sales_tasks.ps1`)

| Task | Script → command | Trigger as registered | Limits |
|---|---|---|---|
| APIS Attendance Web | `start_web.ps1` → `pythonw main.py serve` | At startup (`-System`/`-User`) or at logon (`-CurrentUser`) | no time limit, restart 999× every 1 min |
| APIS Daily Attendance | `run_daily_report.ps1` → `run-daily` | Daily 09:30 | 2 h, restart 2× / 15 min |
| APIS Database Backup | `backup_database.ps1` → `backup` | Daily 23:30 | same |
| APIS Monthly Summary | `run_monthly_report.ps1` → `monthly` | **Daily 10:00** (comment says "1st of the month") | same |
| APIS Field Sales Daily | `run_sales_daily.ps1` → `sales-run-daily` | Daily 10:00 | 2 h, restart 2× / 15 min |
| APIS Field Sales Monthly | `run_sales_monthly.ps1` → `sales-monthly` | **Daily 10:30** (comment says "1st of every month") | 2 h, restart 2× / 15 min |

⚠ **Monthly tasks fire every day.** Neither the scripts nor `main.py monthly` / `monthly.generate` check the day of month (verified). Effect: the previous month is regenerated daily — archive rewritten, `monthly_summary.generated_at` reset, unsent month-end emails superseded and re-planned (already-sent recipients become DUPLICATE, so no re-send). Whether this is intended is `NOT VERIFIED`; the registered triggers on the server are `ACCESS REQUIRED`.

Job output: `data\logs\<job>_YYYY-MM.log` via `common.ps1 Invoke-App`; exit codes 0/1/3/4 as in `main.py`.

## 6. Operational dependencies & runbook

| Concern | Procedure (from code) |
|---|---|
| Health | `main.py check`; `GET /api/health` (no auth) |
| Migrations | `main.py init-db` after every update (also re-syncs RBAC from `security.yaml`) |
| Users | `create-user`, `set-password` (also unlocks), `unlock-user`, `list-users` |
| Gmail token expiry | OAuth consent in "Testing" expires refresh tokens after 7 days (README) — use Internal/In production |
| Backup | Nightly online backup, `PRAGMA integrity_check`, 30-day prune in `data\files\backups`; copy off-server (manual) |
| Restore | `main.py restore` (dry run) → stop web task + jobs → `main.py restore --yes` (keeps `*.before-restore-<ts>.db`). `docs/DEPLOYMENT.md` §5 still describes a manual file copy |
| Month-end clean-up | `main.py cleanup --month YYYY-MM` (preview) → `--confirm` |
| Field Sales photos | `main.py sales-photos [--all] [--batch N] [--recount]` |
| Field Sales history | `main.py sales-backfill <folder> [--replace]` (no emails) |
| Demo | `main.py demo` → `main.py serve --demo --port 8010` (uses `storage/demo`) |
| Stuck job | lock in `<storage>\locks\<job>.lock`; auto-ignored after `jobs.lock_stale_minutes` (120) |

## 7. Discrepancies to resolve before relying on the docs (verified)

1. **Drive letter:** `.env.production.example` and `docs/DEPLOYMENT.md` use `D:\APIS_Attendance_Automation`; `common.ps1` (default `$AppRoot`, `$LogDir`), `install.ps1` (data folders) and `enable_always_on_boot.bat` use **`C:\APIS_Attendance_Automation`**. On a D: install, `install.ps1` creates C: folders and scripts look for the app on C: unless `APIS_APP_ROOT`/`APP_LOG_DIR` are set.
2. **Port:** `start.bat`/`stop.bat` 8001; docs/template/firewall rule 8000.
3. **Exposure:** `register_tasks.ps1 -System` opens inbound TCP 8000 (Domain/Private) although the documented design is loopback-only behind IIS; it also runs everything as `NT AUTHORITY\SYSTEM` (see SECURITY SEC-02).
4. **Monthly triggers** daily (above).
5. **Restore** procedure (above).
6. No IIS proxy timeout set in `web.config` — long synchronous requests (approve/send, jobs from UI) may be cut by ARR's default timeout (`NOT VERIFIED`).

## 8. Not present

Docker, CI/CD, IaC, centralised log shipping, monitoring/alerting beyond job alert emails, secrets vault, HA/failover — all `NOT FOUND`. The design intentionally targets one Windows server.

## 9. Update 2026-11-28 — automatic deployment from GitHub

Commits `4b47ff4`…`2d296dd` (pushed directly to `main`) added `deploy/scripts/register_github_sync.ps1` and `sync_from_github.ps1`: a task "APIS GitHub Auto-Sync" polls `origin/main` every 5 minutes and, on any new commit, pulls, installs, builds, runs `check` + `init-db` and restarts the web task. **Every push or merge to `main` is therefore a production deployment.** Analysis, risks and the proposed hardened pipeline: `docs/devops/ENVIRONMENT_ARCHITECTURE.md` and `docs/devops/DEPLOYMENT_ARCHITECTURE.md`.
