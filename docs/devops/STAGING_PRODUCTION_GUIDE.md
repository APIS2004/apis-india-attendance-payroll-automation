# Staging and Production Guide

## 1. Environments

| | CI (GitHub) | Staging (proposed) | Production (existing) |
|---|---|---|---|
| Source | PR / branch | `develop` | release tag on `main` (today: every `main` commit) |
| Host | GitHub-hosted runners | company server, separate folder | company server `C:\APIS_Attendance_Automation\app` |
| Port | 8010 (demo) | 8100, loopback (+ optional IIS site `attendance-staging`) | 8000 behind IIS |
| Data | synthetic (`demo/`) | **synthetic only** (`main.py demo`) | real HR data |
| Database | temp SQLite | own SQLite file | `data\database\attendance.db` |
| Email | none (mocked) | `mode: test` (outbox only) — no Gmail secrets on staging | live Gmail |
| Auth | n/a | `AUTH_MODE=local`, own users | `AUTH_MODE=local` |
| Secret key | none | own `APP_SECRET_KEY` | production key |
| Scheduled jobs | none | **not registered** (run manually) | registered |

Production data must not be copied to staging or CI without written authorisation from HR (personal data: attendance, GPS, device codes).

## 1a. Setting up staging (implemented as `deploy/scripts/setup_staging.ps1`)

Run once on the server (elevated): it clones `develop` into `C:\APIS_Attendance_Automation_staging\app` (refuses any path inside the production folder), creates its venv, builds the UI, writes `.env` from `deploy/env/.env.staging.example` with a fresh random `APP_SECRET_KEY`, builds the **synthetic** demo database (`main.py demo`), and registers "APIS Staging Web" (port 8100) and "APIS Staging Auto-Sync" (`-Branch develop -NoBackup -IgnoreWindow`, still CI-gated). Then create a staging sign-in with `main.py create-user`. Production files, data and tasks are not touched; the staging sync stops/starts only whatever listens on port 8100.

## 2. Staging validation checklist (per release candidate)

1. Staging sync log shows the expected `develop` SHA, `init-db` OK.
2. `GET /api/health` → `{"status":"ok"}`.
3. Sign in; Home loads.
4. Module 1: upload synthetic Attendance Summary + Permission Report → Insights → Approve emails (test mode) → `.eml` files in staging outbox → Email log.
5. Module 1: Employees import synthetic master; Routing check tab.
6. Module 2: upload synthetic Bizom files (from tests) → day view → email preview.
7. Automation: run daily job manually against a staging inbox; backup job; month-end preview.
8. Reports: date-range report + Excel download opens.
9. Migration timing noted (for production window planning).

## 3. Production release checklist

Before:
- [ ] Release PR approved; CI green on the exact SHA.
- [ ] Staging checklist done for that SHA.
- [ ] Window chosen: avoid 08:45–11:15 IST (daily jobs 09:30, 10:00, 10:30) and 23:15–23:45 (backup).
- [ ] Latest nightly backup succeeded (Automation screen / `job_run`), **and** a fresh pre-deploy backup is taken if the release has migrations.
- [ ] Nobody is mid-"Approve & send" (tell HR).
- [ ] Previous release tag noted.

During: tag `vYYYY.MM.DD.N`; watch `github_sync_YYYY-MM.log` / `deployments.jsonl`.

After:
- [ ] `/api/health` status ok and version = new SHA.
- [ ] Sign in, open Home, Upload page, Approve emails page (read-only checks; **do not** send real emails as a test).
- [ ] `main.py check` output clean.
- [ ] Next scheduled job (e.g. 09:30) result checked on the Automation screen.
- [ ] Release notes updated with time, SHA, outcome.

## 4. Preserving production configuration

- `.env`, `data\` and `app_setting` (Settings screen values) are never touched by deployment.
- Scheduled task definitions are only changed through reviewed scripts with approval.
- `init-db` re-syncs roles/permissions from `config/security.yaml` — review that file's diff in every release.
