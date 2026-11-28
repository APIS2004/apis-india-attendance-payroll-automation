# Operations Runbook

For humans with server access. Nothing here was executed from Claude Code (no server access). Paths assume `C:\APIS_Attendance_Automation` (the sync and common scripts' default); adjust if the server uses `D:\`.

## 1. Quick reference

| Need | Command / place |
|---|---|
| Health | browser `https://<site>/api/health` → body must be `{"status":"ok"}` |
| Full check | `.\.venv\Scripts\python.exe main.py check` |
| Is the web task running? | `Get-ScheduledTask -TaskName "APIS *" \| ft TaskName,State` |
| Restart web | `Stop-ScheduledTask "APIS Attendance Web"; Start-ScheduledTask "APIS Attendance Web"` (outside 09:00–11:00, ask HR first) |
| Deploy log | `data\logs\github_sync_YYYY-MM.log` |
| Job logs | `data\logs\daily_YYYY-MM.log`, `backup_…`, `monthly_…`, `sales_daily_…`, `sales_monthly_…` |
| App log | `logs\app.log` or `APP_LOG_DIR` |
| Pause auto-deploy | `Disable-ScheduledTask "APIS GitHub Auto-Sync"` |
| Resume auto-deploy | `Enable-ScheduledTask "APIS GitHub Auto-Sync"` |
| Backup now | `main.py backup` |
| Unlock HR user | `main.py unlock-user --username <name>` |
| Operational checks | `main.py monitor` (exit 0 ok / 1 warn / 2 fail); `--alert` emails HR-IT; `--json` |
| Deployment history | `data\logs\deployments.jsonl` (one line per attempt) + `github_sync_YYYY-MM.log` |
| Why isn't it deploying? | last `WAITING …` line in `github_sync_*.log`: CI not finished / CI failed / job window / job running / CI unavailable |
| Emergency deploy without CI gate | run once by hand: `.\deploy\scripts\sync_from_github.ps1 -SkipCiCheck` (and `-IgnoreWindow` if needed) — record why in the release notes |
| Re-register sync under a service account | `.\deploy\scripts\register_github_sync.ps1 -User "APIS\svc_attendance"` |
| Register monitoring | `.\deploy\scripts\register_monitor.ps1 -User "APIS\svc_attendance"` |
| Create staging | `.\deploy\scripts\setup_staging.ps1 -User "APIS\svc_attendance" -RepoUrl <repo URL>` |

## 2. Incidents

### 2.1 App down / health not ok
1. `Get-ScheduledTask "APIS Attendance Web"`; read `web_stderr_YYYY-MM.log` tail.
2. `main.py check` — config? DB reachable? migrations at head?
3. If a deploy happened in the last hour: see `github_sync_*.log`; follow BACKUP_ROLLBACK_GUIDE §4.
4. Port in use? `Get-NetTCPConnection -LocalPort 8000`.
5. Restart the web task; re-check health body.

### 2.2 Deploy failed (sync exit codes 1–9, hardened script)
| Exit | Meaning | Action |
|---|---|---|
| 1 | `git fetch` failed | network/credential; check token expiry; app unaffected |
| 2 | fast-forward failed / not a fast-forward | someone edited files in `app\` or history was rewritten — **do not force**; `git status`, preserve changes, escalate |
| 3 | pip install failed | the script put the previous commit back and restarted it (`rolled_back` in `deployments.jsonl`); fix the dependency in a PR |
| 4 | npm ci/build failed | rolled back automatically as for 3; check Node/npm on the server |
| 5 | `check`/`init-db` failed | migrations run in one transaction, so the schema is unchanged; code was rolled back. Preserve logs, escalate, do not retry blindly |
| 6 | health not `ok` / wrong version in 60 s | the script rolled back automatically if no migration ran (`deployments.jsonl` result `rolled_back`); else read stderr and escalate |
| 7 | CI gate unavailable | `gh` not installed / not signed in on the server — app unaffected, deployments paused |
| 8 | pre-deploy backup failed | nothing was changed; fix the backup (disk? DB locked?) |
| 9 | old web process could not be stopped | the account running the sync lacks rights over the web process (e.g. web runs as SYSTEM) — re-register both under the same service account |

### 2.3 Daily job failed (alert email)
Automation screen → job detail → typical: missing file in inbox, Permission Report gate, Gmail error. Fix input, "Run daily job" again (idempotent — never re-sends delivered emails).

### 2.4 Emails failed
Approve emails → FAILED items show the Gmail error; check `GMAIL_*` secrets present (Settings → secrets flags), token not expired (`main.py gmail-auth` again); approve again.

### 2.5 Suspected duplicate emails after a crash/restart
Compare Gmail "Sent" of the sender mailbox with the Email log for the day; do not use "Resend" until reconciled (CODE_QUALITY CQ-01).

### 2.6 Database damaged
Stop web + all APIS tasks → copy DB files to an incident folder → `main.py restore` (dry run) → `main.py restore --yes` → start → check → re-upload days after the backup.

### 2.7 Account locked
`main.py unlock-user --username hr.admin` (lockout clears itself after 15 min).

## 3. Routine

| When | Task |
|---|---|
| Daily 11:30 | Automation screens: daily jobs SUCCESS (both modules) |
| Daily | backup job SUCCESS; copy newest backup off-server (until automated) |
| Weekly | disk space; `app.log` errors; failed logins in audit log |
| Monthly (1st–3rd) | month-end emails approved; check cleanup eligibility; `pip-audit`/`npm audit` CI report |
| Quarterly | restore test of a backup on a non-production machine; review accounts/tokens; rotate server GitHub token yearly |
| Every release | STAGING_PRODUCTION_GUIDE §3 |

## 4. Contacts / escalation
To be filled in by APIS: HR-IT owner, server admin, developer on call, Google Workspace admin (Gmail), Bizom / Pocket HRMS contacts.
