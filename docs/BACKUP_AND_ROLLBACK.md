# Backup and rollback

Detail and decision tree: `docs/devops/BACKUP_ROLLBACK_GUIDE.md`.

## 1. Backups

| Backup | How | Kept |
|---|---|---|
| Nightly | task "APIS Database Backup" 23:30 → `main.py backup`: SQLite online backup, `PRAGMA integrity_check`, `data\files\backups\attendance_YYYYMMDD_HHMMSS.db`, result in `job_run`, alert on failure | 30 days |
| Before a deployment | `sync_from_github.ps1` takes one before applying a code change | with the nightly backups |
| Manual | Automation screen "Backup now", or `main.py backup` | 30 days |
| Not in the DB backup | `data\files\uploads` (raw HR files), outbox, month-end archive, `.env` — need a file-level backup of the server (**NOT VERIFIED** that one exists) | — |

Backups contain personal data: keep them on the server or an approved company location; never e-mail or upload them.
The monitor (`main.py monitor`) fails when the last backup is too old.

## 2. Restore

1. Stop "APIS Attendance Web" and all APIS scheduled tasks.
2. `main.py restore --file <backup> --yes` (integrity check; the current file is kept as `attendance.before-restore-<ts>.db`).
3. Start the web task; `/api/health` ok.
4. Changes after the backup are lost: re-upload those days' files. Check the sender mailbox's **Sent** folder for emails sent
   after the backup time before approving anything again (the restored email log does not show them).

## 3. Rolling back a release

| Situation | Action |
|---|---|
| Deploy failed before a migration | automatic: previous commit restored and restarted |
| Code problem, no migration in the release | revert the merge on `main` (PR) → the auto-sync deploys the previous code |
| Problem after this release (it has migrations 0021 / 0022, both additive) | revert on `main` → previous code runs against the newer schema (additive columns / table are ignored by old code). Restore the pre-deploy backup only if data was damaged |
| Pocket HRMS sync task misbehaves | disable the task "APIS Pocket HRMS Sync"; stored data stays; Module 1 and 2 keep working from files |

Never run destructive SQL on production; never delete `pocket_*` rows (history).
