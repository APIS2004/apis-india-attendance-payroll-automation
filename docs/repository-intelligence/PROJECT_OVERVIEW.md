# Project Overview — APIS HR Internal Portal

> Repository-intelligence pack, written 2026-11-28 from the code at commit `6743297` (branch `main` / `claude/festive-brown-eg2gn9`).
> Markers: `NOT VERIFIED` (could not be checked), `INFERRED` (deduced, not confirmed), `NOT FOUND` (absent), `ACCESS REQUIRED` (needs systems outside the repo).

## 1. What the project is

An internal, single-company HR automation portal for **APIS India Limited**. Despite the repository name ("attendance-payroll-automation"), **there is no payroll functionality in the code** (`NOT FOUND`: no salary, pay, deduction or payslip logic). The system does **attendance analysis and attendance-report email distribution** for two populations:

| Module | Population | Source system | Python package | UI route |
|---|---|---|---|---|
| **Module 1 — Head Office** | Office staff who punch in/out | Pocket HRMS exports (Attendance Summary, Permission Report, On Duty Report) | `daily/` | `/home`, `/upload`, `/insights`, … |
| **Module 2 — Field Sales** | Field sales staff who mark attendance in a mobile app | Bizom exports (Attendance, Attendance & EOD, Call Variance, multi-day AttendanceReport) | `sales/` | `/sales/*` |

Both modules share: sign-in/RBAC (`security/`, `api/deps.py`), the database (`database/`), the Gmail sender (`daily/mailer.py`), branding, the file reader (`ingestion/`), the `app_setting` table and HR's yearly holiday-list PDF (`daily/holiday_list.py`).

## 2. Business objectives (as implemented)

1. Turn one day's raw HR export into a per-employee status (present, late, absent, leave, on duty, WFH, missing punch, …) using configurable, documented rules.
2. Route each employee to the right manager(s) from an HR-maintained master (EMP_CODE is the only join key — never names).
3. Send **one email per recipient per day** containing only that recipient's people (privacy), with an Excel and an interactive HTML dashboard attached.
4. Give HR an exception queue for records that cannot be routed safely (never guess a recipient).
5. Month-end reporting, permanent monthly summaries, archive, and guarded data clean-up.
6. (Field Sales only) Flag days that "need checking" — location, selfie, travel and activity signs plus a learned risk score — explicitly framed as "needs checking, never fraud".

## 3. Core capabilities

- Upload via UI, CLI (`main.py upload`), folder watcher (`main.py watch`) or a scheduled inbox job (`main.py run-daily`, `main.py sales-run-daily`).
- Strict file identification by columns; macro / encrypted / archive files refused.
- Manual (approve) or Auto send modes; test mode (save `.eml` to outbox) vs live (Gmail API); a "test recipient" redirect with `[TEST]` banners.
- Reports over date ranges (per employee, filtered), Excel exports, a read-only database browser.
- Automation screen: job history, run daily job, backup, month-end, clean-up.
- Field Sales: GPS checks, selfie fingerprinting (photos never stored), scikit-learn DBSCAN "usual places", IsolationForest "unusual day" scoring (`sales/ml.py`), Beta-belief + LogisticRegression learning from HR reviews (`sales/learning.py`), signed "Was this right?" links in emails.

## 4. Major modules (one line each)

| Path | Responsibility |
|---|---|
| `main.py` | CLI: init-db, users, serve, upload, watch, gmail-auth, run-daily, backup, restore, monthly, cleanup, sales-*, demo |
| `api/` | FastAPI app factory, middleware (CSRF header, CSP), routers for both modules |
| `core/` | Config loading/validation (YAML + env), logging with redaction, paths, time zones, exceptions |
| `security/` | bcrypt auth + lockout, RBAC permission checks, audit writer |
| `database/` | SQLAlchemy models, engine/session, Alembic migrations 0001–0019, security repository |
| `ingestion/` | File inspection, CSV/XLSX/HTML-table reading, Pocket HRMS reshaping, SHA-256 |
| `daily/` | Module 1 business logic: classify, insights, routing, mail, Excel/HTML, jobs, monthly, reports, employees |
| `sales/` | Module 2 business logic: Bizom parsing, analysis, geo, photos, ML, learning, routing, mail, monthly |
| `monitoring/` | `main.py check` health checks |
| `frontend/` | React 19 + Vite SPA served by FastAPI from `frontend/dist` |
| `deploy/` | Windows Server scripts (Task Scheduler, IIS reverse proxy, backups), production `.env` template |
| `demo/` | Synthetic data generator for a demo database |
| `tests/` | pytest unit/integration/security tests (frontend tests in `frontend/src/*.test.*`) |

## 5. Overall architecture (summary)

A **modular monolith**: one Python process (FastAPI + Uvicorn) serves the built React SPA and a JSON API on `127.0.0.1`; IIS (or nothing, in the local "no-login" mode) sits in front. Unattended jobs are separate CLI processes started by Windows Task Scheduler, sharing the same code and database. Default database is SQLite (WAL); SQL Server is supported via `DB_PROFILE=mssql`. Outbound integrations: Gmail API (OAuth refresh token), Bizom S3 image hosts (selfie download), OpenStreetMap tiles (browser only).

See `SYSTEM_ARCHITECTURE.md` for diagrams and `PROJECT_KNOWLEDGE_BASE.md` for the working reference.

## 6. Scale indicators (verified)

- ~40k lines total in the repo (excluding `node_modules`); largest Python files: `daily/monthly.py` (1009), `sales/report.py` (846), `daily/mail.py` (845), `main.py` (726), `api/routers/sales.py` (674).
- 31 application tables + `alembic_version`; 19 migrations.
- 106 HTTP routes (counted from `@router.*` decorators + `/api/health`): Module 1 = 46, Module 2 (`/api/v1/sales`) = 50, shared (auth 3, holidays 4, feedback 2, health 1) = 10; plus the SPA catch-all.
- README states ~29 people receive Head Office emails + Director + HR (`NOT VERIFIED` against real data — no data in the repo).

## 7. History notes

- README: "The earlier PRD-scale system (14-phase MIS platform) is preserved at git tag `v0.5.0-full`." — `NOT FOUND` in this clone (`git tag` lists nothing; tags may not have been fetched — `ACCESS REQUIRED` to the remote to confirm).
- Many docstrings mention a "PRD" and "Build brief" (e.g. "Build brief: APIS Daily Attendance Auto-Mailer, section 3") — these documents are `NOT FOUND` in the repository.
