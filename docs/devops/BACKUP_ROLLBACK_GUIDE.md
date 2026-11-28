# Backup and Rollback Guide

## 1. What exists today (verified in code)

| Mechanism | Detail |
|---|---|
| Nightly backup | Task "APIS Database Backup" 23:30 → `main.py backup`: SQLite online backup API, `PRAGMA integrity_check`, file `data\files\backups\attendance_YYYYMMDD_HHMMSS.db`, prune > 30 days, result in `job_run`, alert on failure |
| Manual backup | Automation screen "Backup now" (`POST /api/v1/jobs/backup`) or `main.py backup` |
| Restore | `main.py restore [--file X] [--yes]`: integrity check, refuses while the DB is open **on Windows**, keeps `attendance.before-restore-<ts>.db` |
| Month-end archive | `.xlsx` of all daily rows + SHA-256, permanent `monthly_summary` |
| Code history | git; the server checkout is a git working copy |
| Pre-deploy backup | **none** (gap R3) |
| Off-server copy | recommended in docs; `NOT VERIFIED` |
| What is *not* in the DB backup | `data\files\uploads` (raw HR files), `outbox`, `archive`, `.env` — need a file-level backup (`NOT VERIFIED` whether one exists) |

## 2. Backup requirements before a deployment

| Release contains | Required |
|---|---|
| Docs only | none (and ideally no restart) |
| Code, no migration | nightly backup < 24 h old and SUCCESS |
| New migration | **fresh backup immediately before `init-db`**, integrity ok, copied off the server; record file name in the deployment record |
| Dependency change | as code; keep the previous venv until verified |

Verification: `job_run` latest `BACKUP` row = SUCCESS and its file exists and is non-empty.

## 3. Deployment record (target)

Append one JSON line per attempt to `data\logs\deployments.jsonl`:
`{"tag","sha","previous_sha","started","finished","backup_file","migrations":[from,to],"steps":{...},"result":"success|failed|rolled_back","health":{...}}`
No credentials or personal data in the record.

## 4. Rollback decision tree

```mermaid
flowchart TD
  F["Deployment step failed or post-deploy check failed"] --> Q1{"Did init-db apply a migration?"}
  Q1 -- no --> A["Code rollback is safe:<br/>checkout previous SHA, restore previous venv/dist,<br/>restart, verify health"]
  Q1 -- yes --> Q2{"Is the migration additive<br/>(new tables/nullable columns) and old code still works?"}
  Q2 -- yes --> A
  Q2 -- no / unsure --> E["STOP. Do not auto-downgrade.<br/>Keep app stopped or on maintenance,<br/>preserve logs + DB copy, escalate to developer + HR-IT"]
  E --> R{"Data damaged?"}
  R -- yes --> RS["main.py restore --file <pre-deploy backup> (after stopping web + tasks)<br/>Accept loss of changes since the backup; re-upload that day's files"]
  R -- no --> FX["Forward fix via hotfix/* (preferred)"]
```

Rules:
- Never run `alembic downgrade` automatically. All revisions have `downgrade()`, but some drop columns/tables (e.g. 0014 drops `sales_claim`); a downgrade can destroy data.
- Preserve diagnostics first: copy `github_sync_*.log`, `app.log`, `web_stderr_*.log`, `deployments.jsonl` and the DB (`attendance.db`, `-wal`, `-shm`) to an incident folder before any recovery.
- After a restore, re-check whether any emails were sent after the backup time (Email log in the restored DB will not show them — check Gmail "Sent" of the sender mailbox) to avoid re-sending.

## 5. Manual code rollback today (until phase B)

On the server (admin PowerShell), in the app folder:
1. Disable "APIS GitHub Auto-Sync" (otherwise it re-deploys `main` within 5 minutes).
2. `git log -5` → pick the previous good SHA; `git checkout <sha>` (detached).
3. If `requirements.txt` differs: `.venv\Scripts\python.exe -m pip install -r requirements.txt`; if `frontend/` differs: `npm --prefix frontend ci; npm --prefix frontend run build`.
4. Restart "APIS Attendance Web"; check `/api/health` body says `ok`.
5. Fix forward on GitHub (revert PR into `main`), then return the checkout to `main` and re-enable the sync.

(These are runbook instructions for a human; nothing was executed from this session.)
