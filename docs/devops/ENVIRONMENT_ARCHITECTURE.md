# Environment Architecture — current state (discovered 2026-11-28)

Discovery was read-only. Nothing on GitHub, the server or the network was changed.

## 1. Connection & permission inventory

| # | Connection | Classification | Evidence |
|---|---|---|---|
| 1 | GitHub account `APIS2004` (used by this session) | **VERIFIED AND ACCESSIBLE** | `get_me`: personal **user** account (not an organisation), created 2026-11-28 05:15 UTC |
| 2 | Repository `APIS2004/apis-india-attendance-payroll-automation` | **VERIFIED AND ACCESSIBLE** | private, default branch `main`, created 2026-11-28; this session can read and push its own branch |
| 3 | Collaborators | **VERIFIED** | exactly one: `APIS2004` (admin). Commits are authored as "Abhay" and "APIS2004"; git author names are not identities, so the account appears to be **shared** (`INFERRED`) |
| 4 | Branches | **VERIFIED** | `main` (**not protected**), `claude/festive-brown-eg2gn9` (this session) |
| 5 | Branch protection / rulesets | **VERIFIED: none on `main`** (`protected:false`). Ruleset details: **REQUIRES AUTHORIZATION** (no API access from this session) |
| 6 | GitHub Actions workflows / runs | **VERIFIED: none** | `total_count: 0`; no `.github/` directory |
| 7 | Tags / releases | **VERIFIED: none** | the README's `v0.5.0-full` tag does not exist on the remote |
| 8 | Pull requests | **VERIFIED** | one: PR #1 (this documentation), merged into `main` 2026-11-28 11:33 IST. The 4 commits after it were **pushed straight to `main`** |
| 9 | GitHub Secrets / Environments / self-hosted runners / deploy keys | **REQUIRES AUTHORIZATION** | not readable with this session's tools |
| 10 | GitHub plan (Free/Pro) | **NOT VERIFIED** | matters: branch protection, environment reviewers, secret scanning and CodeQL on **private** repos depend on the plan |
| 11 | Company internal server | **NOT ACCESSIBLE** | no computer attached to this session (`list_computer_folders`: none), and the cloud environment's network is `limited` with no allowed hosts. Everything about it below comes from scripts in the repo |
| 12 | Server ↔ GitHub link | **CONNECTED BUT NOT VERIFIED** | `deploy/scripts/sync_from_github.ps1` pulls `origin/main` every 5 min. How the server authenticates to this private repo (PAT, `gh auth`, credential manager, deploy key) is **unknown — ACCESS REQUIRED** |
| 13 | Production database | **NOT ACCESSIBLE** | PostgreSQL 18 on the server, local connections only (`DB_PROFILE=postgresql`, per `.env` template) |
| 14 | Gmail API | **NOT ACCESSIBLE** (secrets only on the server) | |
| 15 | Claude Code cloud environment | **VERIFIED** | "Default" environment, limited network (package registries allowed), no secrets, no setup script |

## 2. Current end-to-end topology

```mermaid
flowchart LR
  Dev["Developer (Abhay) / Claude Code"] -->|"git push (direct to main allowed)"| GH["GitHub: APIS2004/…<br/>private, main unprotected,<br/>no CI"]
  subgraph Server["Company Windows server (not accessible from here)"]
    Sync["Task 'APIS GitHub Auto-Sync'<br/>every 5 min, at-logon, user context<br/>sync_from_github.ps1"]
    App["C:\\APIS_Attendance_Automation\\app<br/>(git checkout of main)"]
    Web["Task 'APIS Attendance Web'<br/>pythonw main.py serve :8000"]
    Jobs["Tasks: daily 09:30, backup 23:30,<br/>monthly 10:00, FS daily 10:00, FS monthly 10:30"]
    DB[("SQLite WAL<br/>data\\database\\attendance.db")]
    Bk[("data\\files\\backups<br/>(nightly, 30 days)")]
  end
  Sync -->|"git fetch / pull --ff-only"| GH
  Sync --> App
  Sync -->|"pip install, npm build,<br/>check, init-db (migrations), restart"| Web
  Web & Jobs --> DB
  Jobs --> Bk
  Users["HR browser"] -->|"IIS (HTTPS) or direct :8000/:8001"| Web
  Web & Jobs --> Gmail["Gmail API"]
```

## 3. Runtime environment (from repository evidence)

| Item | Value | Status |
|---|---|---|
| OS | Windows (PowerShell 5.1, Task Scheduler, optional IIS) | `INFERRED` from scripts |
| App folder | `C:\APIS_Attendance_Automation\app` (sync script, `common.ps1`) — the `.env` template still says `D:\` | conflict, see §5 |
| Python | 3.12 venv at `app\.venv` | `INFERRED` |
| Node.js / npm, Git, GitHub CLI | installed in default `C:\Program Files\…` paths (sync script puts them on `PATH`) | `INFERRED` |
| Web process | `pythonw main.py serve`, host/port from `.env` (template: `127.0.0.1:8000`) | |
| Database | SQLite WAL (no SQL Server in use, `INFERRED`) | |
| Secrets | `app\.env` on the server (Gmail OAuth, `APP_SECRET_KEY`) | not visible to GitHub — good |
| Backups | nightly online SQLite backup + integrity check, 30-day retention, **same disk** | off-server copy: `NOT VERIFIED` |
| Monitoring | `job_run` table + alert emails, JSON `app.log`, monthly script logs, `github_sync_YYYY-MM.log` | no external uptime monitoring (`NOT FOUND`) |

## 4. The existing deployment mechanism (verified from `deploy/scripts/`)

`register_github_sync.ps1` registers **"APIS GitHub Auto-Sync"**: runs as the **current interactive user**, triggers at logon + every 5 minutes, 15-minute limit, no overlap.

`sync_from_github.ps1` steps:
1. Lock file `data\files\locks\github_sync.lock` (stale after 30 min).
2. `git fetch origin main`; if `HEAD == origin/main` → exit (no-op).
3. `git pull --ff-only origin main`.
4. If `requirements.txt` changed → `pip install -r requirements.txt` (into the **live** venv).
5. If any `frontend/*` changed → `npm install` + `npm run build` (into the **live** `frontend\dist`).
6. `main.py check` then `main.py init-db` (**applies migrations to the production DB**).
7. Stop "APIS Attendance Web" + kill `main.py serve` processes; start the task.
8. Poll `http://127.0.0.1:8000/api/health` 20 s; log "Deploy OK" on HTTP 200, else exit 6.

## 5. Risks in the current mechanism (verified unless marked)

| # | Risk | Impact |
|---|---|---|
| R1 | **Any push to `main` deploys to production within ≤ 5 min** — no tests, no review, no approval; `main` is unprotected and has received direct pushes | an untested change reaches HR's live system |
| R2 | **Health check cannot fail on a broken DB**: `/api/health` returns HTTP 200 with body `{"status":"not_ready"}` (`api/main.py liveness`); the script tests only the status code | "Deploy OK" logged while the app is not ready |
| R3 | **No backup before `init-db`**; migrations run at any time of day, possibly while the 09:30 / 10:00 jobs write | unrecoverable schema/data change apart from the previous night's backup |
| R4 | **No rollback**: failure exits leave the new code checked out; the previous SHA is only in the log | manual recovery |
| R5 | **Half-deployed state**: code is pulled (step 3) before dependencies/migrations succeed; if step 4–6 fails the web keeps running old code from memory while scheduled jobs start the **new** code against the old schema/venv | job failures, inconsistent behaviour |
| R6 | **In-place installs**: `pip install` into the venv the running app uses; `npm build` overwrites the live `dist` | Windows file locks / a broken UI mid-build |
| R7 | **Restart kills in-flight requests** (`Stop-Process -Force`) — including an "Approve & send" in progress; combined with the send-inside-transaction issue (CODE_QUALITY CQ-01) this can cause duplicate emails | duplicate or unrecorded emails |
| R8 | **Privilege mismatch (`INFERRED`)**: the sync task runs as a limited interactive user; if the web task was registered with `-System`, stopping/killing a SYSTEM process fails silently (`-ErrorAction SilentlyContinue`), the old process keeps answering `/api/health` and the deploy is logged "OK" while old code still runs | false success |
| R9 | Sync only runs while that user is logged on (at-logon trigger, interactive) | deploys stop after a reboot until someone logs in |
| R10 | Health URL hard-codes port 8000 (`start.bat` uses 8001) | false failures in the single-PC shape |
| R11 | Shared GitHub account; no individual identities; a PR cannot be reviewed by a second person | no real four-eyes control, weak audit trail |
| R12 | Server credential to GitHub unknown; if it is a broad personal token it can also **write** to the repo | credential scope larger than needed |
| R13 | Every merge (even docs-only) restarts production | avoidable downtime; **merging the pending documentation branch will restart the live app** |

## 6. Assumptions and limitations

- The server shape (SYSTEM vs user tasks, IIS or not, actual `.env`) is unknown; all statements about it are from the scripts.
- It is not known whether `register_github_sync.ps1` has actually been run on the server (`NOT VERIFIED`; the commit sequence suggests it was being tested on 2026-11-28).
- No production data, logs or backups were read.
