# Phase A — complete repository audit and baseline (APIS HR Command Centre)

Date: 2026-11-28. Audited state: branch `feature/p6-m1-identity`, commit `9a31a7e`, which contains the whole unmerged stack
(P1–P6) on top of `develop` / `main` (`c0422de`). No production system, data or server was accessed for this audit:
everything below comes from the repository and from test runs in an isolated container on synthetic data.

Status words: **WORKING** (implemented and covered by automated tests on synthetic data) · **PARTIALLY WORKING** ·
**NOT IMPLEMENTED** · **BROKEN** · **NEEDS VALIDATION** (works in tests; must be checked with real APIS data or on the
server) · **OUT OF SCOPE** · **NOT VERIFIED** / **ACCESS REQUIRED** where this environment cannot see the thing.

---

## 1. Baseline, branches and rollback

| Item | Value |
|---|---|
| Production branch | `main` @ `c0422de` (deployed by the server's pull-based `deploy/scripts/sync_from_github.ps1`, only when every CI check passed) |
| Integration branch | `develop` @ `c0422de` |
| Open, stacked PRs (none merged) | #5 P1+P2 data platform → `develop` · #7 P3 Command Centre → #5 · #9 P5 Bizom + Pocket matching → #7 · #11 P6 Module 1 on Module 3 → #9 |
| Rollback | Nothing is merged: closing the PRs is a full rollback. After a release: deploy script backs up the database before migrating; `docs/devops/BACKUP_ROLLBACK_GUIDE.md`. All new migrations (0021, 0022) are additive |
| Sensitive files | `.env` on the server only (Pocket HRMS token `POCKET_HRMS_AUTH_TOKEN`, `APP_SECRET_KEY`, Gmail OAuth files, `APP_BOOTSTRAP_PASSWORD`). Nothing secret is in the repository; gitleaks scans the full history in CI |

## 2. Technology stack (verified from the repository)

| Layer | Technology |
|---|---|
| Backend | Python 3.12, FastAPI, SQLAlchemy 2, Alembic (22 migrations), Pydantic settings, openpyxl / XlsxWriter, Jinja2, httpx |
| Database | SQLite (WAL) — one file, 35 tables. Single writer, single process (adequate for 2–3 users) |
| Frontend | React 19, Vite, TypeScript (strict), React Router, Vitest + Testing Library |
| Scheduler | Windows Task Scheduler (`deploy/scripts/register_*.ps1`); cross-process file locks (`daily/jobs.py: job_lock`) |
| Email | Gmail API (OAuth), test mode saves to an outbox; approval step before sending |
| Hosting | One Windows server, IIS reverse proxy in front of uvicorn (IIS config **NOT VERIFIED** from here) |
| CI | GitHub Actions: Windows backend tests, migrations on an empty DB, frontend type check / tests / build, pip-audit, bandit, npm audit, gitleaks, smoke start |

Size: backend ≈ 22,300 lines (daily 6.3k, sales 6.5k, api 3.0k, database 2.6k, integrations 1.6k), frontend ≈ 8,200 lines,
125 API routes, 61 test files.

## 3. Modules and workflows (as implemented)

| Module | Workflow | Main code |
|---|---|---|
| M1 Attendance Automation | Upload Pocket HRMS Attendance Summary (+ Permission, On Duty reports) → classify each employee (rules in Settings) → day insights per category / HOD → Excel + HTML dashboard → plan emails per team lead / HOD / management from the routing master → approve → send (test mode by default) → month-end reports. Inbox folder + scheduled job do the same unattended | `daily/`, `api/routers/daily.py`, `mail.py`, `reports.py` |
| M2 Sales Attendance | Three Bizom reports (20447 Attendance, 4218 Attendance & EOD, 6472 Call Variance) → per-person status, warning signs with evidence, location checks, selfie checks → emails per manager / zonal / HOD / Director / HR → approve → send; month-end. **P5:** fewer than three reports = incomplete day, no emails; every person matched to Pocket HRMS with an exception queue | `sales/`, `api/routers/sales.py` |
| M3 Staff & Attendance | Pocket HRMS Employee Master + Attendance APIs → `pocket_employee`, `pocket_attendance`, change history → Staff directory, profile, attendance view. **P2:** central read service `workforce/`; scheduled sync every 15 min with lock | `integrations/pockethrms/`, `workforce/`, `api/routers/staff.py` |
| M4 Payroll | Pending-configuration page with a live data-readiness check; no payroll figures | `frontend/src/pages/PayrollPage.tsx` |
| Command Centre | Module health, KPIs, HR attention, data health, drill-downs; Sync Centre | `command_centre/`, `api/routers/command_centre.py` |

## 4. Database assessment

35 tables in 6 model files: M1 (`day_upload`, `employee_day`, `employee`, `employee_change`, `mail_item`, `mail_recipient`,
`email_log`, `job_run`, `monthly_summary`, `app_setting`), M2 (14 `sales_*` tables), M3 (`pocket_employee`,
`pocket_attendance`, `pocket_sync_run`, `pocket_change`), security (`app_user`, `app_role`, `permission`, `user_role`,
`role_permission`, `user_department_access`), audit (`user_activity_log`).

| Requirement in the brief | State |
|---|---|
| Verified employee key | WORKING — employee code, trimmed and upper-cased, in every module; unique constraints on `pocket_employee.code`, `employee.code`, `sales_employee.code`, `pocket_attendance (code, date)` |
| Idempotent upserts / no blind overwrite | WORKING — content hash per record, unchanged rows not rewritten, history of every change in `pocket_change` |
| Historical attendance preserved | WORKING — day uploads are versioned (`is_current`), replaced days kept; Pocket records never deleted (`missing_since`) |
| Source attribution | WORKING — every workforce value carries its source (`POCKET_HRMS`, `M1_ROUTING_MASTER`, `M2_STAFF_LIST`) |
| One employee master, no duplicates | PARTIALLY — Pocket HRMS is authoritative (D1); the M1 routing master and M2 staff list remain as **routing overlays** (emails Pocket HRMS does not hold). Differences are listed (`workforce.conflicts()`), never resolved silently |
| JSON-in-TEXT aggregates (CQ-07) | Open, by design for now — per-day insight snapshots; recompute needs the stored files |
| Second database | none introduced |

## 5. API integration assessment (Pocket HRMS)

| Item | State | Evidence |
|---|---|---|
| Auth header `Authorization: <token>` (no prefix), token only in server `.env`, never logged | WORKING | `integrations/pockethrms/auth.py`, `tests/unit/test_pockethrms_client.py::test_auth_manager_never_exposes_token_and_uses_raw_header` |
| Employee Master `GetEmployeeMasterfiltered` | WORKING / NEEDS VALIDATION — real run documented (2,469 employees) | `docs/pocket-hrms-integration/EMPLOYEE_MASTER_MAPPING.md` |
| Attendance `GetAttendanceAPI` with `FromDate` / `ToDate` | WORKING / NEEDS VALIDATION — real run documented (698 rows) | `ATTENDANCE_FIELD_MAPPING.md` |
| Failure handling: 401/403, timeout, network, invalid JSON, wrong shape, empty, partial (<50 % of known) | WORKING | `test_pockethrms_client.py` (7), `test_staff_management.py`, `test_workforce_platform.py` |
| Duplicate codes in the response | WORKING — kept once, listed for HR | `validator.py`, `pocket_sync_run.details` |
| Pagination / rate limits / webhooks / `UpdatedSince` | NOT FOUND / NOT VERIFIED | `CDC_INVESTIGATION.md` — no supported CDC; 15-minute fallback |
| Leave / shift / reporting-manager endpoints | ACCESS REQUIRED — question for Pocket HRMS | — |

Bizom: files only (no API). Column maps live in `sales/bizom.py` and were built from sample exports; re-check with real files
is **NEEDS VALIDATION** (`docs/bizom/`).

## 6. Security assessment (current state)

Implemented: bcrypt passwords, policy, per-account lockout, per-IP sign-in rate limit, server-revocable sessions
(session version), forced password change for the bootstrap account, RBAC on every route, CSRF header, Host validation
(SEC-01 fixed), JSON logs with secret redaction, upload size limit (10 MB) and file inspection for M1, CI security scans.

Open findings (from `docs/repository-intelligence/SECURITY_ASSESSMENT.md` and `CODE_QUALITY_ASSESSMENT.md`, re-checked
against the current code, plus new ones):

| ID | Severity | Finding | Still open? |
|---|---|---|---|
| **NEW-01** | MEDIUM | **Fixed in P7a (`core/safecsv.py`, also covers SEC-07).** The CSV exports added in P5 (`/sales/days/{d}/pocket-exceptions`) and P6 (`/days/{d}/reconciliation`) write names straight from Bizom / Pocket HRMS; a value starting with `=`, `+`, `-`, `@` would run as a formula in Excel (same class as SEC-07) | **yes — introduced by this work, fix first** |
| SEC-02 | MEDIUM | Always-on task runs as SYSTEM and opens TCP 8000 (`register_tasks.ps1`) | yes |
| SEC-04 | MEDIUM | Authorization differs between modules; Management / HOD users see all departments | yes (HOD scoping needs a decision) |
| SEC-05 | MEDIUM | Module 2 actions are not written to the audit log (`record_activity` used 0 times in `api/routers/sales.py`) | yes |
| SEC-03 | MEDIUM | Device pseudonymisation key can be empty | yes |
| SEC-06 / 07 / 08 / 10 / 11 | LOW | M2 xlsx bypasses inspection; CSV formula injection in the Database export; error detail; lockout of the only admin; decompression cost | yes |
| SEC-09 | LOW | Session revocation | **fixed in P3** (session version) |
| NEW-02 | LOW | `APP_BOOTSTRAP_PASSWORD` may stay in `.env` after setup; nothing warns about it | yes |
| CQ-01 / CQ-04 | HIGH (production) | External side effects (Gmail send, file writes) inside open DB transactions; retry can double-send | yes |
| CQ-02 | MEDIUM | Long processing inside HTTP requests | yes |
| CQ-03 | MEDIUM | Cleanup leaves `onduty_path` and superseded rows behind (`recalculate` can fail on cleaned days) | yes |
| CQ-13 | MEDIUM | Monthly tasks run daily with no day-of-month guard | yes (no guard in `daily/jobs.py` / `sales/jobs.py`) |
| CQ-11 | — | No CI | **fixed** (CI pipeline) |

## 7. UI/UX assessment

WORKING (P3): one shell for all modules, server-driven menu, navy + corporate blue, APIS gold only as the brand accent, no
gradients / glass / decorative animation, shared components (cards, tables with sort / search / pagination, KPI cards,
badges, notices, confirm dialogs, toasts, loading / empty / error states), every Command Centre number drills down to its
rows, responsive layout. The official APIS logo already in the repository (`frontend/src/assets/apis-logo.png`, `daily/assets/`) is used; no logo was invented.

Gaps against this brief:

| Brief item | State |
|---|---|
| 9-section navigation (separate **Administration** and **Settings**) | PARTIALLY — 8 sections; Users and Database sit under Settings |
| Breadcrumbs | NOT IMPLEMENTED |
| Global employee search in the top bar | NOT IMPLEMENTED (search inside Staff directory and reports) |
| Notification centre | NOT IMPLEMENTED (HR attention list plays this role) |
| Reporting-manager distribution, location-wise **attendance** | NOT IMPLEMENTED (workforce by location / HOD exists) |
| PDF output | NOT IMPLEMENTED (Excel + HTML dashboards exist) |

## 8. Test results (run for this audit, commit `9a31a7e`)

| Suite | Command | Result |
|---|---|---|
| Backend unit + security + integration | `python -m pytest tests -p no:cacheprovider` (Linux container) | **287 passed, 1 failed** — `tests/unit/test_health_and_cli.py::test_cli_backup_and_restore` relies on Windows file locking; it fails on Linux on `main` as well and passes on the Windows CI runner |
| Frontend type check | `npm run typecheck` | clean |
| Frontend unit tests | `npx vitest run` | **34 passed** (6 files) |
| Frontend build | `npx vite build` | OK |
| Static analysis | `bandit -r … -ll` | no medium / high issues |
| CI on GitHub | PR #7 head `112654f` | backend, frontend, security, smoke: all green |
| Performance (2,500 employees × 31 days) | — | **NOT EXECUTED** (phase P7) |
| UAT on a staging server | — | **ACCESS REQUIRED** |

## 9. Feature inventory against the brief

| § | Capability | Status |
|---|---|---|
| 4.2 | Workforce KPIs (total / active / inactive, department, location, HOD) | WORKING |
| 4.2 | Reporting-manager distribution | NOT IMPLEMENTED (Pocket HRMS master has no verified reporting-manager field; M1 routing master has one) |
| 4.2 | Attendance KPIs (present, absent, half day, missing punch, exceptions, %, department) | WORKING (Head Office, from M1) |
| 4.2 | Location-wise attendance | NOT IMPLEMENTED |
| 4.2 | Sales KPIs (workforce, processing, upload status, unmatched, exceptions) | WORKING (P5) |
| 4.2 | System health (API status, last / next sync, Bizom upload, failures, email status) | WORKING |
| 4.3 | HOD-wise strength / attendance, monthly trend, employee history, exception lists | WORKING |
| 4.3 | HOD data-visibility restriction | NOT IMPLEMENTED — **decision needed** |
| 5 | M1 daily processing, exceptions, Excel, HTML, emails, preview, delivery status, monthly, history, reprocess | WORKING (existing; unchanged) |
| 5 | M1 checked against Pocket HRMS | WORKING / NEEDS VALIDATION (P6) |
| 6 | Three mandatory Bizom reports; incomplete day never "successful" | WORKING (P5) |
| 6 | Wrong box / wrong columns / empty / invalid date refused | WORKING (`test_sales.py`) |
| 6 | Duplicate upload detection, re-upload handling | WORKING (complete day needs Replace; inbox skips unchanged files by hash) |
| 6 | File **preview** before processing, per-file upload history with timestamps | PARTIALLY — day list with uploader / time exists; no preview of a file before processing |
| 6 | Employee matching to Pocket HRMS, unmatched queue, exception export | WORKING / NEEDS VALIDATION (P5) |
| 6 | "No invented fraud rules" | WORKING — warning signs are documented rules with evidence, worded "for checking, not proof". The existing learned risk score (`sales/ml.py`) is **NEEDS VALIDATION**: it should be reviewed by HR as a checking aid |
| 7 | Directory, profile, search, filters, sort, paging, department / location / HOD lists, active filter | WORKING |
| 7 | Reporting-manager listing | NOT IMPLEMENTED (field not verified in Pocket HRMS) |
| 7 | Daily / employee-wise attendance, punches, hours, missing punch | WORKING |
| 7 | Monthly attendance view in M3 | PARTIALLY — date-range view per employee; no month grid |
| 7 | Leave / half day from the API | NOT IMPLEMENTED — the API returns no leave or status field (verified) |
| 7.4 | No employee writes to Pocket HRMS | WORKING (GET only) |
| 8 | CDC investigation, 15-min sync, lock, idempotent upserts, retries, timeouts, history, never delete on failure, status kinds | WORKING |
| 8 | Rate-limit handling | PARTIALLY — 429 is retried with back-off; real limits NOT VERIFIED |
| 9 | Payroll shell, no invented figures | WORKING (pending-configuration page). Period selector / payroll directory / preparation screens: NOT IMPLEMENTED — kept minimal until rules exist |
| 10 | Bootstrap root with forced change, hashing, sessions, logout, rate limit, roles | WORKING |
| 10 | Bootstrap disabled after setup | PARTIALLY — only used when no users exist; no warning while the variable stays set (NEW-02) |
| 12 | Reports by department / HOD / employee / month / status; sales summaries | WORKING |
| 12 | Data-synchronisation report, data-quality report, location / reporting-manager reports, PDF | NOT IMPLEMENTED (data exists in Sync Centre and Command Centre; no report page / export) |
| 13 | Security items | see §6 |
| 14 | Regression, API failure, Bizom, auth, UI tests | WORKING (automated); performance NOT EXECUTED |
| 15 | Deployment, backup, rollback, health, logging docs and scripts | WORKING (`docs/devops/`); production state ACCESS REQUIRED |
| 16 | The 12 named documents | PARTIALLY — content exists under other names (see §11) |

Nothing was found **BROKEN** in the tested paths. CQ-03 is a latent bug (recalculate after cleanup), CQ-13 an operational
fault on the server's task triggers.

## 10. Technical risks and dependencies

1. **Real data never seen here.** Bizom column maps, Pocket HRMS category values, code formats and punch differences are
   NEEDS VALIDATION on the server (`tools/pocket_hrms_probe.py` prints structure only).
2. **Server task registration.** After the P2 release, `register_pocket_sync.ps1` must be run or Pocket HRMS data stops
   refreshing (the monitor alerts).
3. **Email side effects in transactions** (CQ-01/04) — the highest production risk left in the code.
4. **Stacked PRs** — four unmerged PRs; the longer they wait, the higher the merge risk.
5. **SQLite** — fine for 2–3 users; long requests (CQ-02) hold the write lock.

## 11. Required documents (§16) — where each lives today

| Required | Current location | Action |
|---|---|---|
| README.md | `README.md` | update for the Command Centre |
| SYSTEM_ARCHITECTURE.md | `docs/repository-intelligence/SYSTEM_ARCHITECTURE.md`, `docs/architecture/DATA_ARCHITECTURE.md` | consolidate |
| MODULE_DOCUMENTATION.md | `MODULE_REFERENCE.md`, `docs/modules/`, `docs/bizom/` | consolidate |
| DATABASE_SCHEMA.md | `DATABASE_REFERENCE.md` | update with 0021 / 0022 |
| POCKET_HRMS_API_INTEGRATION.md | `docs/pocket-hrms-integration/*` | index |
| BIZOM_REPORT_MAPPING.md | partly `docs/bizom/` | write from `sales/bizom.py` |
| DATA_SYNCHRONIZATION.md | `DATA_ARCHITECTURE.md`, `CDC_INVESTIGATION.md` | consolidate |
| AUTHENTICATION_AND_SECURITY.md | `SECURITY_ASSESSMENT.md`, `SECURITY_PIPELINE.md` | update after P7 |
| TESTING_REPORT.md | this audit §8, `TESTING_ASSESSMENT.md` | write in P8 |
| DEPLOYMENT_GUIDE.md | `docs/DEPLOYMENT.md`, `docs/devops/*` | consolidate |
| BACKUP_AND_ROLLBACK.md | `docs/devops/BACKUP_ROLLBACK_GUIDE.md` | link |
| OPERATIONS_GUIDE.md | `docs/devops/OPERATIONS_RUNBOOK.md`, `MONITORING_GUIDE.md` | link / update |

## 12. Phased plan for the remaining work

Already approved (plan D1–D7): P7 quality & security, P8 validation & release. This audit adds the brief's gaps to them.

| Phase | Scope | Risk | Needs approval? |
|---|---|---|---|
| **P7a Security & correctness** | NEW-01 / SEC-07 safe CSV for every export; SEC-05 audit log for Module 2; SEC-06 file inspection for Bizom xlsx; NEW-02 bootstrap warning; CQ-13 day-of-month guard; CQ-03 cleanup fix; CQ-01 / CQ-04 send outside transactions + send-time duplicate guard; SEC-03 mandatory key | medium (email path) — golden tests on email planning | no (already approved P7) |
| **P7b Brief gaps, non-destructive** | Administration section (Users, Database, audit log) separate from Settings; breadcrumbs; top-bar employee search; location-wise attendance and reporting-manager summaries (from the M1 routing master, labelled as such); Reports: data-sync report and data-quality report with Excel export; Bizom file preview before processing | low (additive UI / read-only endpoints) | no |
| **P7c Performance** | 2,500 employees × 31 days: directory, Command Centre, day processing, sync; optimise only what measurements show | low | no |
| **P7d HOD scoping** | Management / HOD users see only their HOD's people | medium (authorization) | **yes — how a user maps to an HOD** |
| **P8 Validation & release** | the 12 documents, TESTING_REPORT, UAT on staging with sanitised data, release PR to `main` | high (production) | **yes — merge order, UAT access, release window, real emails** |
| Payroll | stays a shell | — | needs approved salary structure and rules |
| SEC-02 | run the always-on task as a least-privilege account | server change | **yes — service account on the server** |

## 13. Decisions and access needed

1. **HOD scoping (P7d):** should a Management / HOD user be tied to one or more HOD names from the routing master
   (the existing `user_department_access` table holds department access), or by department?
2. **Merge the stack:** review and merge #5 → #7 → #9 → #11 into `develop` (I do not merge).
3. **UAT:** is there a staging server or a second folder on the server for a UAT copy with sanitised data? (ACCESS REQUIRED)
4. **SEC-02:** a Windows service account for the always-on task.
5. **Pocket HRMS:** ask the vendor for API documentation, rate limits, and leave / shift / reporting-manager endpoints.
