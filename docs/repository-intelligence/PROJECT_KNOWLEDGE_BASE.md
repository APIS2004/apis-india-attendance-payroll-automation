# Project Knowledge Base — central reference for future sessions

Read this first. It condenses the other ten documents in this folder and points to them for detail. Evidence is from commit `6743297`; markers `NOT VERIFIED` / `INFERRED` / `NOT FOUND` / `ACCESS REQUIRED` as elsewhere.

---

## 1. How the application works (60-second version)

1. HR exports yesterday's attendance from **Pocket HRMS** (Head Office) and/or **Bizom** (Field Sales).
2. Files arrive by **UI upload**, **CLI** (`main.py upload`), **folder watcher** (`main.py watch`) or the **scheduled inbox job** (`main.py run-daily` 09:30 / `sales-run-daily` 10:00).
3. The app identifies each file **by its columns**, refuses anything unexpected, and computes a status per person per day using rules editable in Settings.
4. Each person is attached to managers via an HR-maintained master (Head Office: `employee`, Field Sales: `sales_employee`) **by employee code only**.
5. The app plans **one email per recipient per day** (team lead / HOD / Director / HR exceptions; Field Sales: manager / ASM / zonal / HOD / Director / HR) — each contains only that recipient's people, with Excel + interactive HTML attachments.
6. Emails are sent immediately (Auto) or after HR approves them (Manual), via the **Gmail API**, or saved as `.eml` in test mode.
7. Month-end: monthly emails, permanent summary, archive workbook; later a guarded clean-up of old daily rows.
8. Field Sales additionally scores each person-day for "needs checking" (GPS, selfie, activity signs + ML risk) and learns from HR's reviews.

## 2. Where things are implemented (lookup table)

| Question | Answer |
|---|---|
| How is a Head Office day counted? | `daily/analysis.py: classify` (+ `apply_permissions`, `apply_onduty`, `apply_holiday_list`) |
| Attendance % formula (HO) | `daily/analysis.py: _present_equivalent / summarize` — (PRESENT + ON_DUTY + WFH + MISSING_PUNCH if rule + 0.5·HALF_DAY) ÷ (all − NOT_TRACKED − WEEK_OFF − HOLIDAY) |
| Who receives whom (HO) | `daily/routing.py: _route`, `recipients` |
| Email content (HO) | `daily/mail.py: build_plan` (what), `render` (how), templates `daily/templates/mail.html` |
| Sending, retries, duplicate guard | `daily/mail.py: send_items`, `daily/mailer.py: send/_gmail` |
| Upload pipeline (HO) | `daily/service.py: identify → process_files → _analyse → plan_and_maybe_send` |
| File safety checks | `ingestion/file_inspector.py` |
| Pocket HRMS layout parsing | `ingestion/reshapers.py`, `daily/permissions.py`, `daily/onduty.py` |
| Employee master import / Left | `daily/employees.py` |
| Scheduled daily job | `daily/jobs.py: run_daily`, `main.py run-daily` |
| Month-end & cleanup | `daily/monthly.py: generate / check_cleanup / cleanup` |
| Backup / restore | `daily/jobs.py: backup`, `main.py cmd_restore` |
| Holiday list (both modules) | `daily/holiday_list.py`, API `api/routers/holidays.py` |
| Field Sales counting | `sales/analysis.py`; parsing `sales/bizom.py` |
| Field Sales routing | `sales/routing.py` |
| Field Sales location / selfie / ML | `sales/geo.py`, `sales/photos.py`, `sales/ml.py`, `sales/learning.py`, `sales/trust.py` |
| Settings storage | `app_setting` keys `rules`, `email` (HO, `daily/settings_store.py`), `sales_rules`, `sales_email` (`sales/config.py`), `holiday_calendar`, `sales_learning` |
| Sign-in / permissions | `security/*`, `api/deps.py`, `api/sessions.py`, `config/security.yaml` |
| Screens | `frontend/src/pages/*` (HO), `frontend/src/sales/*` (FS); nav from `api/navigation.py` |

## 3. Critical business rules (verified in code)

### 3.1 Head Office counting (defaults from `config/settings.yaml`, overridable in Settings)
- Office opens 09:30; **late only after 11:00** (`flexi_until`) — late minutes counted from 11:00; 09:30–11:00 = on time with `FLEXI` flag.
- **8 h mandatory** from the person's own punch-in; < 8 h = `SHORT_HOURS`; > 11 h = `LONG_HOURS`.
- **Left early** = out before 19:30 **and** under 8 h worked; minutes = min(19:30 − out, 8 h − worked).
- Type precedence: on-duty codes (LD, OD) → WFH codes (WFH, WH) or a WFH remark → week-off codes → holiday codes → leave with "half" in Day → other leave → punches (≥2 PRESENT, 1 MISSING_PUNCH) → no punch: shift "Shift Not Assigned" ⇒ NOT_TRACKED else ABSENT.
- Pocket HRMS `A`/`P` verdicts are ignored as leave codes — the app decides from punches.
- **Always-present codes** (Directors HO0034, HO0077, HO0098): never absent/late/early/short/missing; a recorded leave still shows.
- Exclusion regexes skip test/dummy codes (`^test$`, `DUMMY`, `^CAND-`, `^A001$`, `^VACANT`).
- Field-sales staff (Category in `out_of_scope_categories`, default `Sales`) **not in the master** are dropped from Module 1.
- **Approved permission** excuses LATE if the window starts ≤ 11:15 and arrival ≤ end + 15 min; excuses LEFT_EARLY if the window starts ≥ 12:00 and they left ≥ start − 15 min; also removes SHORT_HOURS. **Pending** = shown, excuses nothing. Rejected/cancelled ignored.
- **Approved full-day On Duty / WFH** converts PRESENT/MISSING_PUNCH/ABSENT/NOT_TRACKED/ON_DUTY/WFH to ON_DUTY or WFH and clears lateness flags; leave/half-day/week-off/holiday are kept; part-day works like a permission window.
- **HR holiday list** (Delhi/HO page): on a listed holiday, people without punch/Type become HOLIDAY; if Pocket HRMS marks a holiday that is not listed, it is only reported.
- Employees marked **Left** with `exit_date` before the report date are dropped from that day.

### 3.2 Head Office routing
- Detail recipient = Sub split ID (team-lead email) → else HOD email → no HOD and no Sub split ⇒ Director.
- Summary recipient = the HOD email (only if exactly one).
- Held for HR (never guessed): `routing_issue` containing `HOD_EMAIL_CONFLICT`/`HOLD`, invalid or multiple Sub split emails, two HOD emails, HOD name without email.
- Codes in the attendance file but not in the master ⇒ HR exception list.
- One email per address; a team lead who is also HOD gets one combined email; `also_to` adds extra recipients.
- HR email only on days with something to act on; Director/HR emails can be switched off entirely (not prepared).
- Per-recipient switch with effective dates (`mail_recipient`).
- HOD CC on team emails is **off** (needs HR approval).

### 3.3 Sending rules
- Once per recipient per day (`DUPLICATE`), except an admin **Resend** (MS permission).
- Re-upload re-plans; unsent items become `SUPERSEDED`.
- `wait_for_permission` (Settings, default true) — no emails until the day's Permission Report is in; the scheduled job also honours `jobs.permission_required`.
- In live mode only real sends count as delivered; test-mode `.eml` saves and test-address sends don't block a later real send.
- Test recipient: every email goes only there, subject `[TEST]`, red banner naming the real recipients.
- `always_bcc` on every email (not in test).
- Daily job renders **every** email before sending **any**.

### 3.4 Field Sales
- Status from Bizom: present (≤10:30), late (10:31–13:59, counts present), half day (≥14:00), leave, week off, absent; staff on the list but not in the file = absent (`not_marked_is_absent`).
- Attendance % = (present + late + ½ half day) ÷ (everyone − week off).
- Sundays/holidays are off; a day where < 40 % marked "looks like a holiday" and its emails wait until HR confirms (the app never decides a holiday itself).
- Promoters (`^AP`) excluded unless `include_promoters`; `^VACANT`, `^TEST` excluded.
- Warning signs are "needs checking, never fraud"; FACT vs JUDGMENT signs (`sales/trust.py`) decide which may appear in emails.
- Raw Bizom files are never stored; inbox files are deleted after processing; GPS/device/call/selfie data purged after `keep_months` (12).
- IMEI stored only as HMAC code; selfies only as fingerprints.

## 4. Important architectural decisions (as evidenced)

| Decision | Evidence / rationale in repo |
|---|---|
| Single Windows server, SQLite WAL, Task Scheduler; no Docker/queue | `docs/DEPLOYMENT.md` header |
| Web app and jobs are separate processes | DEPLOYMENT: a failing job never takes the web app down |
| Two independent modules sharing infrastructure | `sales/__init__.py` docstring |
| EMP_CODE as the only join key | `daily/routing.py` docstring, README |
| Never send to an assumed recipient — HR hold queue | `daily/routing.py` |
| Gmail API as the only transport, `gmail.send` scope | `daily/mailer.py`, README |
| Settings in DB override YAML; secrets only in env | `core/config.py`, `daily/settings_store.py` |
| Data minimisation (no free text, no raw Bizom, no photos) | `ingestion/reshapers.py`, `sales/service.py`, `sales/photos.py` |
| Email content rendered on demand from stored rows (not stored HTML) | `mail_item.content` holds codes only |
| Month-end summary permanent; daily rows cleaned only after archive + backup | `daily/monthly.py` |
| One application user (HR); managers never log in | README "Security notes" |

## 5. Module dependencies — change-impact map

| If you change… | You also affect… |
|---|---|
| `daily/mailer.py` | **both modules'** emails, job alerts, test email |
| `daily/branding.py`, `daily/templates/_apis_kit.*`, `_dash_style.css`, `_icons.html` | Module 1 and Module 2 emails/dashboards (`sales/report.py` loads `daily/templates`) |
| `daily/holiday_list.py` | HO counting (`apply_holiday_list`) and FS off days / holiday states |
| `daily/mail._with_banner` | FS test emails |
| `ingestion/file_reader.py` | both modules' file reading |
| `daily/analysis.py` | every HO number: emails, dashboards, Excel, reports, monthly, pack30 |
| `daily/routing.py` | daily + monthly recipients, routing check screen, HR queue |
| `core/config.py` models | settings validation, stored-settings compatibility (`extra="forbid"` — removing/renaming a field breaks loading old `app_setting` JSON for HO; FS filters unknown keys) |
| `database/models/*` | needs a new Alembic revision; SQLite needs `batch_alter_table`; names must stay unique across schemas |
| `config/security.yaml` | re-synced on `init-db`; navigation visibility |
| Status/flag names (`PRESENT`, `LATE`, `MISSING_PUNCH`, …) | stored in DB rows, JSON insights, JS dashboards, frontend types, tests |
| `api/main.py` middleware | CSRF and CSP for every route incl. map tiles and S3 images |

## 6. Important files and their purposes (top 25)

| File | Purpose |
|---|---|
| `main.py` | all CLI commands and job entry points |
| `api/main.py` | app factory, middleware, router mounting, SPA serving |
| `api/deps.py` | principal resolution, permission guard |
| `core/config.py` | configuration model + production guards |
| `config/settings.yaml` | defaults incl. counting rules |
| `daily/analysis.py` | HO calculation engine |
| `daily/service.py` | HO upload orchestration |
| `daily/routing.py` | HO routing |
| `daily/mail.py` | HO plan/render/send |
| `daily/mailer.py` | Gmail transport |
| `daily/employees.py` | HO master |
| `daily/jobs.py` | HO daily job, backup, lock, alerts |
| `daily/monthly.py` | HO month-end + cleanup |
| `ingestion/file_inspector.py` | upload safety |
| `ingestion/reshapers.py` | Pocket HRMS layouts |
| `sales/service.py` | FS upload pipeline |
| `sales/analysis.py` | FS counting & warning signs |
| `sales/geo.py` | FS location checks, cases, purge, scoping |
| `sales/ml.py` / `sales/learning.py` | FS models |
| `sales/mail.py` / `sales/routing.py` | FS emails |
| `database/models/daily.py`, `sales.py` | schema |
| `database/migrations/versions/*` | schema history |
| `frontend/src/App.tsx` | SPA routes |
| `frontend/src/api/client.ts` | API client + CSRF header |
| `deploy/scripts/register_tasks.ps1` | production scheduling |

## 7. Development conventions (observed)

- Python 3.12, `from __future__ import annotations`, type hints, dataclasses for value objects, Pydantic for config/IO.
- Module docstring = business contract; keep it accurate when changing behaviour.
- User-facing messages: plain English, dates `dd-Mon-YYYY`, 12-hour times, durations `h:mm`, "this day" (not "today"), Field Sales wording "needs checking" (never "fraud"), and **never name the source app "Bizom" in Field Sales reports** (commit `f2ead33`).
- Errors shown to users are raised as `FileError`/`UploadError`/`EmployeeError` with the final message text.
- Every new route must declare `Depends(require(Perm.X))`; unsafe methods automatically need the CSRF header.
- New tables: model + Alembic revision (`NNNN_slug.py`), SQLite-safe (`batch_alter_table`, schema `None` on SQLite).
- Tests: synthetic data only; use `isolated_env`/`settings`/`engine` fixtures; patch `httpx`/`mail.SLEEP` instead of network.
- Dependencies: change one pin at a time and rerun the full suite (`requirements.txt` header).
- Commits are paired "change" + "Release: …" messages (git log).

## 8. Known limitations (verified unless marked)

1. Sends happen inside uncommitted DB transactions (duplicate-email risk on late failure) — CODE_QUALITY CQ-01.
2. Long-running work in HTTP requests — CQ-02.
3. Cleanup leaves `onduty_path` and superseded rows; recalculate on a cleaned day → 500 — CQ-03.
4. Month-end tasks fire daily — CQ-13.
5. Module 2 has no audit trail and looser permissions — SEC-04/05.
6. No Host-header validation; no-login mode is ADMIN for any local request — SEC-01.
7. VIEWER role sees all Head Office data (no row-level scoping).
8. SQL Server path not covered by tests.
9. Full suite run 2026-11-28: backend 217/218 pass (the failure is the Windows-only DB-in-use check in `main.py restore`, which does not work on Linux), frontend 24/24, type check clean — TESTING_ASSESSMENT §5.
10. No payroll functionality despite the repository name.
11. No Pocket HRMS / Bizom API integration — file exports only.
12. Docs drift (ports, drive letters, retention months, README silent on Module 2).

## 9. Never change without understanding the impact

- **Counting rules & thresholds** (`Rules`, `SalesRules`) — they change every number HR and managers see; stored per upload in `day_upload.rules`.
- **Routing precedence and hold rules** (`daily/routing._route`) — a mistake mails one manager's people to another (privacy breach).
- **Duplicate / supersede logic** (`build_plan`, `send_items`, `delivered_statuses`) — controls "once per recipient per day".
- **Test-mode semantics** (`EmailSettings.mode`, `test_recipient`, Module 2 `pilot_live`) — Module 2 test mode really sends to testers/pilots.
- **Production guards** in `core/config.Settings._environment_rules` and `main.py serve` loopback check.
- **CSRF middleware / CSP** in `api/main.py`.
- **`ingestion/file_inspector.py`** refusals.
- **Cleanup preconditions** (`daily/monthly.check_cleanup`) — the only safeguard before deleting attendance history.
- **Retention / purge** (`sales/geo.purge`, `keep_months`) — personal-data retention commitments.
- **`APP_SECRET_KEY`** — rotating it logs everyone out, invalidates feedback links **and changes every device code** (breaks shared-phone detection history).
- **Status/flag string constants** — persisted in DB and consumed by JS dashboards and the frontend.
- **`config/security.yaml`** — `init-db` rewrites all role grants from it.
- **Migrations already applied** — never edit; add a new revision.

## 10. Safest way to implement a new feature (recommended procedure)

1. Locate the module via §2; read its docstring contract and tests.
2. Check §5 for cross-module impact (especially shared `daily/*` files used by `sales`).
3. Write/extend a test with synthetic data first (fixtures in `tests/conftest.py`).
4. Schema change ⇒ new Alembic revision, test on SQLite (and MSSQL if supported).
5. New endpoint ⇒ `require(Perm.…)` consistent with the Module 1 equivalent; audit with `record_activity`.
6. Anything that emails ⇒ verify in `mode=test` and with `test_recipient`; keep once-per-day semantics.
7. Run `pytest` + `npm test` + `npm run typecheck`; update README/docstrings and this knowledge base.

## 11. Failure-mode quick answers

| What happens if… | Answer |
|---|---|
| Gmail is down | Each email retried 3× (2 s, 4 s back-off), then FAILED; job PARTIAL + alert (alert itself may fail → recorded "alert not sent"); retry via Approve or next run |
| Permission Report missing | No emails (if `wait_for_permission`); job FAILED with explanation + alert; rerun after dropping the file |
| Same file dropped twice | SHA unchanged ⇒ not reprocessed; moved to processed |
| Two jobs start together | second gets `JobLocked` (exit 4) |
| Process dies mid-job | lock considered stale after 120 min; RUNNING row marked abandoned on next run; DB step rolled back (but already-sent emails were not recorded — CQ-01) |
| Employee not in master | listed in HR exception email; grouped "Not in employee master" |
| Bad / wrong file | 422 with plain message; nothing stored |
| SQLite locked | waits 15 s, then the request/job fails |
| Bizom S3 unreachable | photo items FAILED/retried later (`tries`), uploads unaffected (`INFERRED` from `photos.fetch` statuses) |

## 12. Document map

`PROJECT_OVERVIEW.md` · `TECHNOLOGY_STACK.md` · `SYSTEM_ARCHITECTURE.md` · `MODULE_REFERENCE.md` · `DATABASE_REFERENCE.md` · `API_REFERENCE.md` · `SECURITY_ASSESSMENT.md` · `CODE_QUALITY_ASSESSMENT.md` · `TESTING_ASSESSMENT.md` · `DEPLOYMENT_GUIDE.md` · this file.

## 13. Coverage statement

Read in full or in the relevant parts: `main.py`, `core/*`, `security/*`, `api/*` (all routers), `database/*` (all models, migration summaries), `ingestion/*`, `daily/analysis.py`, `service.py`, `routing.py` (first 200 lines), `mail.py` (plan/send), `mailer.py`, `jobs.py`, `monthly.py` (generate/cleanup), `sales/service.py`, `sales/mail.py` (send), `sales/config.py`, `sales/feedback.py`, parts of `sales/geo.py`, `sales/photos.py`, `sales/ml.py`, `sales/analysis.py`, deployment scripts, configs, frontend client/routes, test fixtures. **Only skimmed (docstrings/signatures):** `daily/render.py`, `daily_excel.py`, `excel_report.py`, `pack30.py`, `month_insights.py`, `reports.py`, `employees.py` internals, `holiday_list.py` parsing, most of `sales/report.py`, `sales/monthly.py`, `sales/patterns.py`, `insights.py`, `checks.py`, `staff*.py`, `calendar.py`, `holiday_states.py`, `bizom.py` parsing, `verify.py`, `learning.py` internals, all HTML/JS templates beyond escaping, and the frontend page components. Statements about those areas come from docstrings and signatures and should be treated as `NOT VERIFIED` in detail.
