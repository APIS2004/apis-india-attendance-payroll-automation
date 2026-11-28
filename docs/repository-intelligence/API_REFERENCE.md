# API Reference

Base: same origin as the SPA. JSON API under **`/api/v1`**. Generated OpenAPI is available at `/api/docs` and `/api/openapi.json` when `APP_ENV != production` (`api/main.py`).

## 0. Cross-cutting rules

| Rule | Detail | Source |
|---|---|---|
| Authentication | `auth.mode=local`: httpOnly cookie `apis_mis_session` (JWT HS256, sliding `idle_timeout_minutes`=30). `auth.mode=none`: every request is the configured local operator (roles `[ADMIN]` by default), loopback only | `api/deps.py`, `api/sessions.py` |
| Authorization | Every route declares `Depends(require(Perm.X))`; permissions reloaded from DB per request | `api/deps.require` |
| CSRF | `POST/PUT/PATCH/DELETE` to `/api/*` must send header `X-APIS-Request: 1`, else **403 "Missing request header"** | `api/main.py security_middleware` |
| Headers | `X-Content-Type-Options: nosniff`, `Referrer-Policy: same-origin`, default CSP (self + OSM tiles + Bizom S3 images), `Cache-Control: no-store` on `/api/*` | same |
| Errors | `{"detail": "..."}`. 401 not signed in, 403 missing permission ("Not authorised") or CSRF, 404, 409 conflict (already uploaded / job locked / not resendable), 422 validation (plain-language message), 400 generic `AppError`, 502 test-email failure, 500 unhandled | routers |
| Upload limits | Module 1: `uploads.max_file_size_mb`=25, extensions `.xlsx .csv .xls(HTML)`. Module 2: 25 MB per file (`sales/service.MAX_MB`), history import 60 MB | |
| HTML downloads | Dashboards: `CSP: default-src 'none'; script-src 'unsafe-inline'; … sandbox allow-scripts`. Email previews: `sandbox` (no scripts) + `frame-ancestors 'self'` | `api/routers/mail.py`, `sales.py`, `daily.py` |

Permission legend: **VI** = VIEW_INSIGHTS, **UP** = UPLOAD_AND_SEND, **MS** = MANAGE_SETTINGS, **ME** = MANAGE_EMPLOYEES. Roles (`config/security.yaml`): ADMIN = all five; HR = VI, UP, ME; VIEWER = VI.

---

## 1. Meta & auth (`api/main.py`, `api/routers/auth.py`)

| Method | Path | Perm | Request | Response / notes |
|---|---|---|---|---|
| GET | `/api/health` | none | — | `{"status":"ok"\|"not_ready"}` (DB reachable + migrations applied). No detail |
| POST | `/api/v1/auth/login` | none | `{username, password}` | `Me` + sets cookie. 404 when not `local` mode; 401 generic failure; lockout after 5 failures |
| POST | `/api/v1/auth/logout` | none | — | 204, clears cookie, audits LOGOUT (token itself not revoked — stateless JWT) |
| GET | `/api/v1/auth/me` | signed in | — | `Me {user_id, username, display_name, roles, permissions, departments, navigation[], environment, app_name, idle_timeout_minutes, auth_mode}` |

## 2. Module 1 — Head Office

### 2.1 Upload & days (`api/routers/daily.py`)
| Method | Path | Perm | Request | Response / notes |
|---|---|---|---|---|
| GET | `/upload/options` | UP | — | `{default_mode, wait_for_permission, mode, test_recipient, test_cc, can_import_master, employees}` |
| POST | `/days/upload` | UP (+ME for `master`) | multipart: `master?`, `hrms?`, `permission?`, `onduty?`, `files[]?`, `file?`, `replace` bool, `send_mode` `''\|auto\|manual` | Day payload + `{send_note, mail[], auto_sent, master_import, send_mode}`. Max 3 attendance files. A multi-date On Duty Report alone → history re-analysis `{onduty_history}`. 409 if kind already uploaded for the date without `replace`; 422 on file errors. **May send emails synchronously (auto)** → `daily/service.py`, `daily/mail.py` |
| GET | `/days` | VI | — | Last 400 current days: date, employees, attendance_pct, files present, absent, late, emails, email_failed |
| GET | `/days/{date}` | VI | — | `{upload_id, report_date, file, permission_file, onduty_file, uploaded_by/at, employees, insights, emails[], rows[]}` |
| GET | `/days/{date}/pack?scope=ALL` | VI | scope: `ALL`, a Category, or `HOD:<name>` | 30-day pack (`daily/pack30.py`) |
| GET | `/days/{date}/excel?scope=` | VI | | `.xlsx` |
| GET | `/days/{date}/dashboard?scope=` | VI | | sandboxed `.html` |
| POST | `/days/{date}/recalculate` | UP | — | Re-runs analysis from stored files with current rules + master (new `day_upload` row). **Fails if raw files were removed by cleanup** |
| GET | `/emails` | VI | — | Last 500 `email_log` rows |

### 2.2 Mail (`api/routers/mail.py`)
| Method | Path | Perm | Request | Notes |
|---|---|---|---|---|
| GET | `/routing` | VI | — | Routing overview: routes, recipients, coverage, HR queue (`daily/routing.overview`) |
| PUT | `/routing/recipients` | MS | `{email, active?, name?}` | Upserts `mail_recipient` |
| GET | `/days/{date}/mail` | VI | — | `{report_date, mode, approval_required, test_recipient, test_cc, items[], status{}, planned}` |
| POST | `/days/{date}/mail/plan` | UP | — | Re-plan (supersedes unsent; already-sent recipients become DUPLICATE) |
| POST | `/days/{date}/mail/approve` | UP | `{ids?: int[]}` | Sends sendable items (all or the given ids) **synchronously**; `sent_now` |
| POST | `/mail/{id}/resend` | **MS** | — | Forced resend (overrides once-per-day guard). 409 for HELD/DISABLED/SUPERSEDED |
| GET | `/mail/{id}/preview` | VI | — | Rendered HTML (logo inlined), sandbox CSP |
| GET | `/mail/{id}/attachment/{excel\|dashboard}` | VI | — | Attachment bytes |

### 2.3 Employees (`api/routers/employees.py`)
| Method | Path | Perm | Request | Notes |
|---|---|---|---|---|
| GET | `/employees` | VI | — | Master + summaries |
| POST | `/employees` | ME | `EmployeeIn {code, name, department, date_of_joining, hod_name, hod_email, team_lead_email, also_to, reporting_manager, …}` | 201 |
| PUT | `/employees/{code}` | ME | `EmployeeIn` | code in body cannot rename (test `test_employees.py:167`) |
| POST | `/employees/{code}/left` | ME | `{exit_date}` | Mark Left |
| POST | `/employees/{code}/restore` | ME | — | |
| GET | `/employees/{code}/history` | VI | — | `employee_change` rows |
| POST | `/employees/import` | ME | multipart `file` | Add/update only; applies routing workbook sheets |
| GET | `/employees/export` | VI | — | `.xlsx` with import columns |

### 2.4 Reports (`api/routers/reports.py`)
Query params for attendance: `from`, `to` (default range from data), `hod`, `department`, `team`, `manager`, `category`, `status`, `source`, `q`.

| Method | Path | Perm | Notes |
|---|---|---|---|
| GET | `/reports/attendance?days=bool` | VI | By employee; `days=true` adds day rows (truncated at 5000) |
| GET | `/reports/attendance/excel` | VI | `.xlsx` |
| GET | `/reports/employee/{code}?from&to` | VI | 404 unknown code |
| GET | `/reports/employee/{code}/excel` | VI | filename sanitised to alphanumerics |

### 2.5 Automation (`api/routers/automation.py`)
| Method | Path | Perm | Request | Notes |
|---|---|---|---|---|
| GET | `/jobs` | VI | — | Job history + inbox state |
| POST | `/jobs/daily` | UP | `{report_date?, send_mode?}` | Runs `daily/jobs.run_daily` **inside the HTTP request**; 409 if locked |
| POST | `/jobs/backup` | MS | — | SQLite online backup |
| GET | `/monthly` | VI | — | `monthly_summary` list |
| POST | `/monthly` | UP | `{month: YYYY-MM, send_mode?}` | Generate month-end |
| GET | `/monthly/{month}` | VI | — | Items + summary |
| POST | `/monthly/{month}/approve` | UP | `{ids?}` | Send month-end emails |
| GET | `/monthly/{month}/archive` | MS | — | Archive `.xlsx` |
| POST | `/monthly/{month}/cleanup` | MS | `{confirm}` | Preview (BLOCKED/PREVIEW) or perform cleanup |

### 2.6 Settings, overview, database
| Method | Path | Perm | Notes |
|---|---|---|---|
| GET | `/settings` | MS | `{rules, email, secrets:{GMAIL_*: bool}, categories, public_url}` — secret **presence** only, never values |
| PUT | `/settings/rules` | MS | full `Rules` body (`extra=forbid`); audited with full detail |
| PUT | `/settings/email` | MS | full `EmailSettings`; addresses normalised + validated; live requires sender; audited |
| POST | `/settings/test-email` | MS | `{to}` → sends a test email in current mode; 502 on Gmail error |
| GET | `/overview` | VI | Home screen KPIs (latest 14 days), issues, setup checklist |
| GET | `/db/tables` | MS | Table list with row counts (reflected from live DB) |
| GET | `/db/tables/{name}?q&sort&direction&limit≤500&offset` | MS | Read-only rows; secret-like columns masked |
| GET | `/db/tables/{name}/csv` | MS | ≤ 200 000 rows, UTF-8 BOM |

## 3. Shared — holiday list (`api/routers/holidays.py`)

| Method | Path | Perm | Notes |
|---|---|---|---|
| GET | `/holidays` | VI | Stored years/regions |
| POST | `/holidays/preview` | MS | multipart PDF → parsed pages, no save |
| POST | `/holidays/upload` | MS | Save year; applied to both modules; audited `HOLIDAY_LIST` |
| PUT | `/holidays/{year}/fix` | MS | `{region, old, new?, name?}` correct/remove a line |

## 4. Module 2 — Field Sales (`api/routers/sales.py`, prefix `/api/v1/sales`)

| Method | Path | Perm | Notes |
|---|---|---|---|
| GET | `/days` | VI | Current days |
| POST | `/upload` | UP | multipart `files[]` (≤3), `replace`, `expect[]` (ATTENDANCE/EOD/CALLS per box; wrong report refused 422) → day view. Plans emails |
| GET | `/days/{date}` | VI | Day view incl. rows, warnings, teams, mail, geo, risk |
| GET | `/days/{date}/pack` | VI | 30-day pack |
| GET | `/days/{date}/excel` / `/dashboard` | VI | HR view `.xlsx` / sandboxed `.html` |
| GET | `/days/{date}/mail` | VI | Items |
| POST | `/days/{date}/mail/plan` | UP | Re-plan |
| POST | `/days/{date}/mail/approve` | UP | `{ids?}` send synchronously |
| POST | `/mail/{id}/resend` | **UP** (Module 1 equivalent needs MS) | Forced resend |
| GET | `/mail/{id}/preview`, `/mail/{id}/attachment/{kind}` | VI | sandboxed |
| GET | `/staff`, `/staff/export`, `/staff/issues`, `/staff/states` | VI | Staff list / export / problems with proof / holiday-state suggestions |
| POST | `/staff/import` | ME | multipart `file`, `preview` bool (shows joiners/changes before saving) |
| POST | `/staff`, PUT `/staff/{code}`, POST `/staff/{code}/left`, `/staff/{code}/restore` | ME | CRUD |
| POST | `/staff/states/accept`, PUT `/staff/{code}/state` | ME | Accept sure GPS suggestions / set state; re-applies the year's holidays |
| GET | `/routing` | VI | Routing dashboard |
| GET | `/settings` | **VI** (Module 1 needs MS) | `{rules, email}` incl. Director/HR addresses, pilot list |
| PUT | `/settings/rules`, `/settings/email` | MS | **Partial** bodies merged into current; **not audited** |
| GET | `/reports/attendance?start&end&q&hod&team`, `/reports/attendance/excel`, `/reports/employee/{code}` | VI | Note param names `start`/`end` (Module 1 uses `from`/`to`) |
| GET | `/emails` | VI | Field Sales email log (from `sales_mail_item`) |
| GET | `/jobs` | VI | Inbox listing + history |
| POST | `/jobs/daily` | UP | `{day?, send}`; 500 returns exception text |
| GET | `/monthly`, `/monthly/{month}` | VI | |
| POST | `/monthly/generate` | UP | `{month?}` |
| POST | `/monthly/{month}/approve` | UP | `{ids?}` |
| GET | `/geo/{date}` | VI | Location summary |
| GET | `/map/{date}/{code}` | VI + scoped | 404 if not visible to the login (`geo.visible_codes`) |
| GET | `/cases?start&end&status&hod&kind` | VI + scoped | Review list |
| PUT | `/cases/{date}/{code}` | **VI** + scoped | `{status, note?, reason?}` — a write with view permission |
| POST | `/history` | UP | Multi-day AttendanceReport (≤60 MB) |
| GET | `/photos?start&end&sign` | VI + scoped | Selfie checks overview |
| POST | `/photos/run` | UP | `{limit≤1000}` downloads & checks photos **inside the request** |
| GET | `/learning` | VI | Learning summary |
| POST | `/learning/relearn` | MS | Relearn + re-risk |
| GET | `/calibration?n=10..200` | VI + scoped | Calibration sample |
| POST | `/learning/switch` | MS | `{code, off}`; rechecks up to 62 days synchronously |
| GET | `/holidays` | VI | Calendar state |
| PUT | `/holidays/{day}` | MS | `{kind: holiday\|working\|clear, name}` |

"Scoped" = for users without UP or MS, results are limited to staff whose manager/ASM/zonal/HOD email equals the login's `app_user.email`.

## 5. Email-link feedback (`api/routers/feedback.py`, no `/api` prefix, no sign-in)

| Method | Path | Notes |
|---|---|---|
| GET | `/feedback/sales/{tok}/{right\|wrong}` | Shows a confirm page only (mail scanners can't answer). 404 page if token invalid/expired (21 days) |
| POST | `/feedback/sales/{tok}/{answer}` | Saves a `sales_case` review as `email:<who>`; never overwrites an HR review. CSP `default-src 'none'; form-action 'self'` |

Tokens: base64url(`code|day|who|exp|hmac_sha256(APP_SECRET_KEY)[:32]`) — `sales/feedback.py`. Links are only generated when `APP_PUBLIC_URL` is a non-localhost http(s) URL **and** `APP_SECRET_KEY` is set.

## 6. Internal service dependencies per area

| API area | Main service modules |
|---|---|
| `/days/upload` | `daily.service` → `ingestion.*`, `daily.analysis`, `daily.permissions`, `daily.onduty`, `daily.holiday_list`, `daily.employees`, `daily.mail` → `daily.routing`, `daily.mailer` |
| `/days/*/mail*`, `/mail/*` | `daily.mail`, `daily.routing`, `daily.render`, `daily.daily_excel`, `daily.mailer` |
| `/jobs*`, `/monthly*` | `daily.jobs`, `daily.monthly`, `daily.month_insights`, `daily.reports` |
| `/sales/upload` | `sales.service` → `sales.bizom`, `sales.analysis`, `sales.geo`, `sales.verify`, `sales.photos`, `sales.ml`, `sales.mail`, `sales.holiday_states`, `sales.staffcheck`, `daily.holiday_list` |
| `/sales/*mail*` | `sales.mail`, `sales.report`, `sales.routing`, `sales.checks`, `sales.feedback`, `daily.mailer` |

## 7. Known API inconsistencies (verified)

1. Resend: Module 1 requires MS, Module 2 requires UP.
2. Settings read: Module 1 requires MS, Module 2 VI.
3. Case review (a write) requires only VI.
4. Report date params: Module 1 `from`/`to`, Module 2 `start`/`end`.
5. Long-running work runs inside HTTP requests (approve/send, `/jobs/daily`, `/sales/photos/run`, `/sales/learning/switch`).
