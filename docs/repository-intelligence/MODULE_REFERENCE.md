# Module Reference

For every major module: responsibility, entry points, inputs/outputs, dependencies, critical logic, failure handling, key files. Line references are to commit `6743297`.

---

## 1. `main.py` — CLI

- **Responsibility:** administration and unattended jobs.
- **Commands:** `check`, `init-db`, `create-user`, `set-password`, `unlock-user`, `list-users`, `serve`, `upload`, `watch`, `gmail-auth`, `run-daily`, `backup`, `restore`, `monthly`, `sales-run-daily`, `sales-monthly`, `sales-photos`, `sales-backfill`, `cleanup`, `demo` (`build_parser`, `main.py:595`).
- **Exit codes:** jobs return 0 ok / 1 partial / 3 failed / 4 locked; `upload` 0/1/2/3.
- **Notes:** `--demo` (serve/demo) rewrites env vars to a demo DB before settings are cached (`main.py:705`). `restore` is SQLite-only, integrity-checks the backup, refuses while the DB file is open (rename probe), keeps `<name>.before-restore-<time>.db`.
- **Dependencies:** everything (lazy imports inside commands).

## 2. `core/` — configuration, logging, time

| File | Role |
|---|---|
| `core/config.py` | Pydantic models for every config section; `load_settings()` merges `config/*.yaml` + env; `get_settings()` (lru_cache); production guards (`_environment_rules`) |
| `core/logging_setup.py` | JSON rotating file log + console; `RedactingFilter` masks keys/values matching password/secret/token/api key/authorization/credential; `run_id` context var |
| `core/paths.py` | `PROJECT_ROOT`, `CONFIG_DIR`, `resolve_path` (relative → project root) |
| `core/timeutils.py` | UTC storage, IST (`Asia/Kolkata`) display; naive DB datetimes treated as UTC |
| `core/exceptions.py` | `AppError` hierarchy (`ConfigurationError`, `AuthenticationError`, `AuthorizationError`, …) |

**Never change lightly:** `Settings._environment_rules` (security guarantees), `LOOPBACK_HOSTS`, the redaction regexes.

## 3. `security/` + `api/sessions.py` + `api/deps.py` — identity & access

- `security/authentication.py`: bcrypt (12 rounds, 72-byte cap), password policy (min length from `session.min_password_length`=12, 3 of 4 classes), lockout after `max_failed_logins`=5 for `lockout_minutes`=15, timing equalisation with a dummy hash, generic failure message, every attempt audited.
- `security/permissions.py`: `Role` (ADMIN, HR, VIEWER), `Perm` (VIEW_INSIGHTS, UPLOAD_AND_SEND, MANAGE_SETTINGS, MANAGE_EMPLOYEES, ADMIN_USERS), frozen `Principal`.
- `security/authorization.py`: `has_permission`, `require_permission` → `AuthorizationError` (403).
- `security/audit.py`: `record_activity` → `audit.user_activity_log` (redacted JSON detail).
- `api/sessions.py`: HS256 JWT `{sub, typ='apis-mis-session', iat, exp}`; cookie httpOnly, SameSite=Strict, `secure` from config; ephemeral secret if `APP_SECRET_KEY` unset (non-production).
- `api/deps.py`: `current_principal` — `auth.mode=none` → synthetic principal `user_id=0` with the configured default user's roles (ADMIN by default); `local` → cookie JWT → DB user, roles, permissions reloaded every request; sliding cookie re-issue. `require(perm)` guard.
- `database/repositories/security_repository.py`: `sync_roles_and_permissions` (makes DB match `config/security.yaml`, run by `init-db`), user CRUD, `load_principal`.

## 4. `api/` — HTTP layer

- `api/main.py`: `create_app()`; middleware enforcing `X-APIS-Request: 1` on unsafe `/api/*` methods; security headers; `AuthorizationError`→403, `AppError`→400; `/api/health`; SPA mounting with path-traversal-safe static serving.
- `api/navigation.py`: page list + permission per page (sent in `/auth/me`; the SPA builds Module 1 nav from it).
- `api/schemas.py`: `LoginRequest`, `Me`, `NavPage`.
- Routers: see `API_REFERENCE.md`.

## 5. `ingestion/` — file intake (shared)

| File | Responsibility |
|---|---|
| `file_inspector.py` | `inspect_file`: size limit, extension allow-list, refuses archives / macro workbooks / encrypted (OLE) `.xlsx` / `vbaProject.bin`, zip integrity (`testzip`), CSV binary check, `.xls` accepted only if it is an HTML table. `safe_filename`: basename, restricted charset, 120 chars |
| `file_reader.py` | `read_raw`: CSV (utf-8-sig → cp1252), XLSX via openpyxl `read_only, data_only` (formulas never evaluated), HTML table via stdlib `HTMLParser`; `MAX_ROWS=200_000` |
| `reshapers.py` | `reshape_attendance_summary`: auto-detects two Pocket HRMS layouts — the original (preamble, header `Code, Name, Category, Date, Shift Name, In-Out Time, Type, Day, Remarks`, two rows per employee: in then out) and the FINAL layout approved 16-Nov-2026 (one row per employee, separate `In Time`/`Out Time`, values `HH:MM`, `Unswipe`, `Invalid`). Output columns `SUMMARY_OUTPUT` start `Code, Name, Category, Date, Shift Name, In Time, Out Time, Punches, Type, Day, …`. Pocket HRMS verdicts `A/P/AB/PR/…` are **not** treated as leave codes (`HRMS_VERDICTS`). Remarks are used only to detect WFH and then dropped (data minimisation) |
| `checksum.py` | SHA-256 |

**Used by** Module 1 for every file; Module 2 uses `read_raw` only for `.xlsx` (`sales/bizom.read_rows`) — Module 2 does **not** call `inspect_file`.

## 6. `daily/` — Module 1, Head Office (Pocket HRMS)

### 6.1 Ingestion & analysis
| File | Responsibility | Key functions |
|---|---|---|
| `service.py` | Orchestrates upload → identify → merge with stored files → analyse → store → plan/send | `identify`, `process_files`, `apply_master`, `_analyse`, `recalculate`, `apply_onduty_report` (multi-day On Duty history), `plan_and_maybe_send`, `upload_files_and_send` |
| `analysis.py` | **Calculation engine** (statuses, flags, insights, highlights) | `classify`, `apply_permissions`, `_excuse_window`, `apply_onduty`, `apply_holiday_list`, `summarize`, `build_insights` |
| `permissions.py` | Parse Permission Report (EmployeeCode, PerDate, PerHour, PerToHour, Status) | `looks_like_permission`, `parse_rows` |
| `onduty.py` | Parse On Duty Report (HTML `.xls`), full/part day, OD vs WFH | `looks_like_onduty`, `parse_rows` |
| `holiday_list.py` | HR's yearly holiday PDF (one page per region); Delhi/HO page for Module 1; stored in `app_setting['holiday_calendar']` | `read_pdf`, `save`, `head_office_holiday`, `company_holiday`, `holidays_on` |
| `settings_store.py` | Rules/email overrides in `app_setting['rules'/'email']` | `get_rules`, `get_email_settings`, `valid_email` |

### 6.2 Master data & routing
| File | Responsibility |
|---|---|
| `employees.py` | Employee master: import (add/update only; sheet `Employee_Master` or Employee Amendment), CRUD, mark Left / restore, change history (`employee_change`), `master_lookup`, `read_routing_extras` (sheets `Recipient_Master`, `Email_Routing_Config`, `Employee_Coverage`), HOD name normalisation, `team_of` (= local-part of team-lead email) |
| `routing.py` | Per-employee `Route` (detail recipient + summary recipient + issue), `recipients()` one per address + Director + HR, per-recipient switches (`mail_recipient`), workbook application, routing overview/coverage check |

### 6.3 Output
| File | Responsibility |
|---|---|
| `mail.py` | `build_plan` (MailItem per recipient, supersede/duplicate logic), `render` (HTML, text, Excel roster, dashboard), `send_items` (duplicate guard, test redirect banner, BCC, retries, EmailLog, audit), `approve` |
| `mailer.py` | Gmail API transport / `.eml` outbox; `build_message` (MIME, inline logo CID) |
| `gmail_auth.py` | One-time OAuth (PKCE + state) on `http://localhost:8765/oauth2callback`; writes refresh token to `.env` |
| `render.py`, `daily_excel.py`, `excel_report.py`, `pack30.py`, `month_insights.py`, `branding.py` | Dashboards (Jinja + inline JS kit), Excel workbooks (XlsxWriter), 30-day pack, month-end insight calculations, logo/favicons |
| `reports.py` | Date-range attendance report with filters; employee report; Excel |
| `templates/` | `mail.html`, `dashboard.html`, `monthly.html`, `monthly_dashboard.html`, shared `_apis_kit.css/js`, `_dash_style.css`, `_icons.html` |

### 6.4 Jobs & month-end
| File | Responsibility |
|---|---|
| `jobs.py` | Lock file, `job_run` history, alert email, `run_daily` (inbox), SQLite `backup` (online backup + integrity_check + prune) |
| `monthly.py` | `generate` (monthly MailItems keyed `MONTHLY:*`, `monthly_summary`, archive xlsx + sha256), `check_cleanup`, `cleanup` |

**Failure handling:** `FileError` for any unusable input (message shown verbatim); `AlreadyUploaded` → 409; `EmployeeError` → 422; Gmail → `MailError` captured per item.

## 7. `sales/` — Module 2, Field Sales (Bizom)

| File | Responsibility |
|---|---|
| `bizom.py` | Recognise & parse Attendance, Attendance & EOD, Call Variance, multi-day AttendanceReport (by columns); code/name normalisation; photo links; lat/lng |
| `analysis.py` | Person-day status (PRESENT/LATE/HALF_DAY/LEAVE/WEEK_OFF/ABSENT), warning signs (`WARNINGS`), summary, off-day detection |
| `service.py` | Upload pipeline (see SYSTEM_ARCHITECTURE §7); raw files not stored; history import |
| `verify.py` | Independent re-read of the attendance file and person-by-person comparison before emails |
| `geo.py` | Store locations/devices/calls/outlets; location warning signs; day map; case review (`sales_case`); calibration sample; `purge`; `visible_codes` (per-login scoping by email for non-HR users) |
| `photos.py` | Download selfies from allow-listed Bizom S3 hosts, SHA-256 + 64-bit pHash, YuNet face count, brightness/sharpness, EXIF time, ORB+RANSAC pair confirmation; photos never stored |
| `ml.py` | DBSCAN usual places, IsolationForest unusual-day score, risk 0–100 into `sales_day_score` |
| `learning.py` | Beta(a,b) reliability per sign from HR reviews, LogisticRegression; state in `app_setting['sales_learning']` |
| `trust.py` | FACT vs JUDGMENT signs; which signs may appear in emails |
| `checks.py`, `patterns.py`, `insights.py` | Email/dashboard check sections, count-based personal patterns, 30-day pack |
| `routing.py` | Recipients by levels (manager, ASM, zonal, HOD) + Director + HR exceptions; one email per address |
| `mail.py`, `report.py`, `reports.py`, `monthly.py` | Plan/render/send emails, daily view (email/Excel/dashboard), date-range reports, month-end |
| `staff.py`, `staffcheck.py`, `holiday_states.py`, `calendar.py` | Staff list import/CRUD, staff-list problems with proof, GPS-suggested holiday state per person, HR-confirmed holiday calendar |
| `feedback.py` | HMAC-signed 21-day "Was this right?" links; answers stored as case reviews |
| `jobs.py`, `backfill.py` | Inbox daily job (`sales_inbox`, files deleted after processing), bulk history load (no emails) |
| `config.py` | `SalesRules`, `SalesEmail` (stored as `app_setting['sales_rules'/'sales_email']`) |
| `models/face_detection_yunet_2023mar.onnx` | Bundled OpenCV face detector (see `sales/models/README.md`) |

**Differences from Module 1 that matter:**
- Field Sales `test` mode + `test_recipient` **really sends** via Gmail to the tester (`sales/mail.py:142-154`); `pilot_live` addresses really receive mail while mode is `test`.
- No writes to `audit.user_activity_log` anywhere in `sales/` (verified: 0 calls to `record_activity`).
- No `email_log` rows: the Field Sales send log *is* `sales_mail_item`.
- Duplicate-per-day guard applied at plan time only (`sales/mail.py:63`), not re-checked at send time.

## 8. `database/`

- `connection.py`: `build_url` (credentials only from env), `create_db_engine` (SQLite pragmas; MSSQL pool + `fast_executemany`), `session_scope` (commit/rollback), `check_database`.
- `models/`: `security.py`, `audit.py`, `daily.py`, `sales.py` (see `DATABASE_REFERENCE.md`).
- `migrations/`: Alembic env uses the app engine; `render_as_batch` on SQLite.
- `migrate.py`: `upgrade_to_head`, `head_revision`.
- `schema/`: empty (`.gitkeep`).

## 9. `monitoring/health.py`

Checks for `main.py check`: `check_python` (3.12), `check_configuration`, `check_storage` (probe-file writability of storage and logs), `check_db` (reachable + revision vs head), `check_email` (mail configuration; detail `NOT VERIFIED`). No metrics, tracing or APM (`NOT FOUND`).

## 10. `frontend/`

| Area | Files | Calls |
|---|---|---|
| Shell, auth | `main.tsx`, `App.tsx`, `auth/AuthContext.tsx`, `components/Layout.tsx`, `pages/LoginPage.tsx`, `pages/ModulesPage.tsx` | `/v1/auth/*` |
| API client | `api/client.ts` (adds `X-APIS-Request: 1`, `credentials: include`, 401 listeners), `api/useApi.ts`, `api/types.ts` | — |
| Module 1 pages | `HomePage`, `UploadPage`, `InsightsPage`, `MailPage`, `EmailsPage`, `ReportsPage` (+ EmployeeReport), `EmployeesPage`, `AutomationPage`, `SettingsPage`, `DatabasePage` | `/v1/overview`, `/v1/days*`, `/v1/upload/options`, `/v1/routing*`, `/v1/mail/*`, `/v1/emails`, `/v1/reports/*`, `/v1/employees*`, `/v1/jobs*`, `/v1/monthly*`, `/v1/settings*`, `/v1/db/tables*` |
| Module 2 pages | `sales/SalesLayout.tsx`, `pages.tsx` (overview, upload, day, mail, staff, settings), `geo.tsx` (cases, calibration, map), `photos.tsx`, `routing.tsx`, `more.tsx` (reports, employee, email log, automation) | `/v1/sales/*` |
| Shared components | `components/ui.tsx`, `charts.tsx`, `icons.tsx`, `insights30.tsx`, `feedback.tsx`, `HolidayListCard.tsx` (`/v1/holidays*`), `Brand.tsx` | |
| Email preview | `<iframe sandbox="">` pointing at `/v1/mail/{id}/preview` (server also sends a sandbox CSP) | |

## 11. `deploy/`

`install.ps1` (venv, packages, `.env` from template, `init-db`), `register_tasks.ps1` (`-System` / `-User` / `-CurrentUser`), `register_sales_tasks.ps1`, `start_web.ps1` (pythonw), `run_*.ps1` wrappers, `backup_database.ps1`, `common.ps1`, `iis/web.config`, `env/.env.production.example`. See `DEPLOYMENT_GUIDE.md`.

## 12. `demo/`

`synthetic.py` builds Pocket HRMS-shaped workbooks with invented people; `builder.py` creates `storage/demo/` DB with 10 days. Never touches the real DB.
