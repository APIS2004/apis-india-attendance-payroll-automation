# Operations guide

Incident runbook: `docs/devops/OPERATIONS_RUNBOOK.md`; monitoring: `docs/devops/MONITORING_GUIDE.md`.

## Scheduled tasks (Windows Task Scheduler, IST)

| Task | Command | When |
|---|---|---|
| APIS Attendance Web | `start_web.ps1` | always on |
| APIS Pocket HRMS Sync | `main.py pocket-sync` | every 15 min (attendance 07:00–22:00; master ≈ hourly) |
| APIS Daily Attendance | `main.py run-daily` | 09:30 |
| APIS Field Sales Daily | `main.py sales-run-daily` | 10:00 |
| APIS Monthly Summary / Field Sales Monthly | `main.py monthly` / `sales-monthly` | 1st of the month (a repeat run skips a month already generated) |
| APIS Database Backup | `main.py backup` | 23:30 |
| APIS Monitor | `main.py monitor --alert` | regularly (`register_monitor.ps1`) |
| APIS GitHub Auto-Sync | `sync_from_github.ps1` | every 5 min |

## Daily routine for HR

1. **Command Centre**: read the HR attention list (each item says its source, rule and date and opens the people).
2. **Module 1**: check the day processed (or upload the files), review Insights and the "Check against Pocket HRMS" card,
   then **Approve emails** (preview first).
3. **Module 2**: upload the three Bizom reports (use "Check files" first); an incomplete day sends nothing; review the
   day, the Pocket HRMS match panel and "Needs checking"; approve emails.
4. **Sync Centre**: both APIs green; if not, the last error says why (e.g. token rejected → renew it in `.env`).

## Health

- `GET /api/health` (no login) → `{"status":"ok"}`; `main.py check`; `main.py monitor` (database, backup age, disk, jobs,
  failed sign-ins, bootstrap leftovers, device-code key, log errors, deployment, Pocket HRMS freshness / token / partial).
- Logs: `logs\` (JSON lines, secrets redacted); deployments: `deployments.jsonl`.

## Common situations

| Situation | What to do |
|---|---|
| Pocket HRMS "token rejected" | put the new token in `.env` as `POCKET_HRMS_AUTH_TOKEN`; next run picks it up |
| Email FAILED "Gmail may have sent it" | check the sender's Sent folder; only resend if it is not there |
| Recalculate says the files are no longer stored | the month was cleaned up: upload that day's files again |
| A Bizom day shows "incomplete" | upload the missing report(s); the day completes without "Replace" |
| Someone locked out | another Administrator: Users → reset; or `main.py unlock-user` |
| Bootstrap warning | remove `APP_BOOTSTRAP_PASSWORD` from `.env` / change the root password |
