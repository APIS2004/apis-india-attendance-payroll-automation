# Monitoring Guide

## 1. What exists (verified)

| Signal | Source |
|---|---|
| App logs | `logs/app.log` (JSON, rotating 10 MB × 10, secret-redaction filter); web stdout/stderr monthly logs from `start_web.ps1` |
| Job status | `job_run` / `sales_job_run` tables, Automation screens, alert emails on FAILED/PARTIAL, exit codes in `<job>_YYYY-MM.log` |
| Deploy status | `github_sync_YYYY-MM.log` |
| Liveness | `GET /api/health` — 200 `{"status":"ok"}`; **503** `not_ready` since 2026-11-28 (before: 200 in both cases); `version` = deployed commit |
| Security events | `audit.user_activity_log` (Module 1 only): LOGIN FAILED/DENIED, settings changes, sends |
| Email delivery | `email_log`, `mail_item` / `sales_mail_item` statuses |

Missing (`NOT FOUND`): external availability check, response-time metrics, resource monitoring, alerting on auth failures, backup-age alert, disk-space alert, Module 2 audit.

## 1a. Implemented (2026-11-28)

`main.py monitor` (`monitoring/ops.py`, tests in `tests/integration/test_monitoring.py`) checks: web app (`/api/health` body must be `ok`, response time), database reachable + schema at head, last successful backup < 26 h and its file present, data-drive free space, latest job runs of both modules in 26 h (FAILED / PARTIAL / stuck RUNNING), failed sign-ins in 24 h, ERROR lines in `app.log` in 24 h, last deployment record. `--alert` sends through the existing job-alert email, at most once per distinct problem set per 6 h, plus one "all OK again" message. Schedule with `register_monitor.ps1` (every 15 min). Request-timing middleware and an operations page are **not** implemented (optional).

## 2. Target monitoring (minimal, Windows-native, no new services)

| Area | Check | How (proposal) | Alert when |
|---|---|---|---|
| Availability | `/api/health` body `status == ok` every 5 min | small scheduled PowerShell task `monitor.ps1` on the server (phase D) | 2 consecutive failures |
| API response time | duration of the health call + `/api/v1/auth/me`; optional request-timing middleware logging `path`, `status`, `ms` (no query strings, no bodies) | monitor task + app change (approval) | p95 > 2 s over 15 min |
| Server resources | free disk on the data drive, CPU, memory | `Get-PSDrive`, `Get-Counter` in `monitor.ps1` | disk < 10 GB or < 10 %; memory > 90 % 15 min |
| Database | health `ready`, DB file size, WAL size, latest backup age | `main.py check`; `job_run` query | backup > 26 h old; WAL > 1 GB |
| Exceptions | count of `"level":"ERROR"` lines in `app.log` per hour | `monitor.ps1` | > 5/h or any `Traceback` in web stderr |
| Background jobs | expected daily runs present and SUCCESS by 11:30 IST | query `job_run`, `sales_job_run` | missing or FAILED (already alerted by the job; this catches "never started") |
| Deployment | last `deployments.jsonl` result; sync log errors | `monitor.ps1` | result ≠ success; sync exit ≠ 0 three times |
| Security | LOGIN FAILED > 10/h, any DENIED/lockout, settings changes outside a release | query `user_activity_log` | thresholds |
| GitHub | CI failures on `main`/`develop` | GitHub notifications | any |

Alerts reuse the existing `daily/jobs.alert()` path (Gmail, HR/IT address) — no new service. A daily summary email at 12:00 IST could combine jobs, backup age, disk and deploys.

## 3. Logging rules

- Never log credentials, tokens, OAuth codes, cookies, `.env` values, or request bodies.
- Never log personal data beyond employee **codes** where needed for diagnosis; no names, emails, GPS, IMEI, photo URLs in operational logs.
- Deployment logs: SHA, tag, step, duration, exit code, file names — no environment dumps.
- Keep `RedactingFilter` in place; add a test for any new log field.

## 4. Dashboards

The app's Automation screens already show job history. A simple "Operations" page (deploy history, backup age, disk, last errors) is an optional later feature; until then the daily summary email is the dashboard.
