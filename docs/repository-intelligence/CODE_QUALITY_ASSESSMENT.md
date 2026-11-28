# Code Quality & Engineering Assessment

Scope: all Python packages, the frontend source and deployment scripts at commit `6743297`. Observations are verified by reading code unless marked otherwise. This is an assessment — **nothing was refactored**.

Classification used (as requested): **Fatal architectural flaw · Critical production risk · Solvable engineering problem · Optimization opportunity · Optional improvement**.

## 1. Strengths (verified)

1. **Clear business rules in code and docstrings.** Each module opens with a plain-language contract (e.g. `daily/analysis.py`, `daily/routing.py`, `sales/analysis.py`, `sales/ml.py`); README tables match the implemented rules.
2. **Safe-by-default behaviour:** never guess a recipient (HR hold queue), once-per-recipient-per-day guard, render-everything-before-sending in the daily job, Permission-Report gate, test redirect with banners, guarded cleanup (archive hash + later backup required), restore keeps the previous DB.
3. **Strong configuration model:** frozen, `extra="forbid"` Pydantic settings with environment-specific invariants.
4. **Idempotent jobs:** file lock, `job_run` history, abandoned-run detection, SHA-based "new file" detection.
5. **Independent self-check** of Field Sales uploads (`sales/verify.py` re-reads the source with a separate reader).
6. **Data-minimisation discipline** (free text dropped, raw Bizom files never kept, photos analysed in memory).
7. **Testability:** `create_app(settings, engine, frontend_dist)` factory, `SLEEP` patch point in mail, isolated env fixtures, synthetic data generator.
8. **Portability:** same models on SQLite and SQL Server via schema translation and `BigId` variant.
9. Pinned dependencies with an explicit "change one pin at a time" policy.

## 2. Engineering weaknesses — summary table

| ID | Issue | Class | Impact |
|---|---|---|---|
| CQ-01 | **FIXED 2026-11-28 (P7a):** each email's outcome is committed before the next send. External side effects (Gmail sends, file writes/deletes) inside uncommitted DB transactions | **Critical production risk** | Duplicate or unrecorded emails after a late failure |
| CQ-02 | Long-running work inside synchronous HTTP requests | Solvable engineering problem | Timeouts via IIS, SQLite write lock held for minutes |
| CQ-03 | **FIXED 2026-11-28 (P7a):** superseded rows and every path cleaned, files removed after commit, clear 409 on recalculate. Cleanup leaves `onduty_path` and superseded rows behind | Solvable engineering problem (bug) | `recalculate` 500 on cleaned days; retention gap |
| CQ-04 | **FIXED 2026-11-28 (P7a):** token reused; a possibly delivered send is never retried automatically. Gmail retry can double-send; new OAuth token per message | Solvable engineering problem | Duplicate emails on timeouts; extra latency/quota |
| CQ-05 | Module 2 diverges from Module 1 safety patterns (audit, send-time duplicate guard, test semantics, file inspection) | Solvable engineering problem | Inconsistent guarantees between modules |
| CQ-06 | Documentation drift | Solvable engineering problem | Operators follow wrong ports/paths/assumptions |
| CQ-07 | JSON-in-TEXT aggregates and per-day snapshots | Optimization opportunity | No SQL-level querying; recompute requires raw files |
| CQ-08 | Very large modules with mixed concerns (HTML in f-strings, Excel layout, business logic) | Optional improvement | Harder review/change |
| CQ-09 | Duplicate implementations across `daily` and `sales` | Optional improvement | Fixes must be made twice |
| CQ-10 | Dead / unused code and dependencies | Optional improvement | Noise; install weight |
| CQ-11 | **FIXED:** CI pipeline. No lint/format/type-check config for Python; no CI | Solvable engineering problem | Regressions caught only by manual test runs |
| CQ-12 | SQLite single-writer + single process | Optimization opportunity (scalability ceiling) | Adequate for current size; limits concurrency |
| CQ-13 | **FIXED 2026-11-28 (P7a):** scripts register a monthly day-1 trigger and a scheduled run skips a month already generated. "Monthly" scheduled tasks are registered with a **daily** trigger; no day-of-month guard in code | Solvable engineering problem (ops) | Previous month regenerated every day: archive rewritten, `generated_at` reset, unsent month-end emails superseded/re-planned (sent ones stay DUPLICATE — no re-send) |

No **fatal architectural flaw** was found: the monolith + SQLite + scheduled-CLI design is appropriate for a one-operator intranet tool of this size.

## 3. Details

### 3.1 CQ-01 — Side effects inside DB transactions (Critical production risk)
- **Evidence:** `api/deps.get_db` wraps each request in `session_scope` (commit at the end). `POST /days/upload` (auto mode) → `service.plan_and_maybe_send` → `mail.send_items` → `mailer.send` (Gmail) — all before commit. Same for `/days/{d}/mail/approve`, `/mail/{id}/resend`, `/jobs/daily` (`daily/jobs._daily` runs sends inside session B), Module 2 approve/resend, and month-end approve.
- **Failure scenario:** Gmail accepts N emails, then a later step raises or the final commit fails (SQLite `database is locked` after the 15 s busy timeout while the scheduled job writes, disk full, process killed). The transaction rolls back: `mail_item` returns to PENDING, `email_log` rows vanish. Next approve/run sends again → recipients get duplicates, and the audit trail lacks the first send.
- **Mitigation present:** low probability per request; per-item `flush()`.
- **Direction:** commit each item's state transition (e.g. "SENDING" → "SENT") in its own short transaction around each send; or an outbox table processed by a worker.

### 3.2 CQ-02 — Long work in HTTP requests
- Approve sends ~31 emails sequentially, each rendering Excel + dashboard, obtaining a token and sending; failures add `sleep(2)`, `sleep(4)` per item (`daily/mail.py: SLEEP(2 ** attempt)`).
- `/jobs/daily`, `/sales/jobs/daily`, `/monthly`, `/sales/monthly/generate`, `/sales/photos/run` (up to 1000 downloads), `/sales/learning/switch` (re-checks 62 days + photo check + rescore), Field Sales upload (`ml.rescore` with scikit-learn) all run in the request.
- With SQLite, the request's write transaction blocks the scheduled job (and vice versa) for the duration. IIS/ARR default proxy timeout (`NOT VERIFIED` — not set in `web.config`) may cut the browser off while work continues.

### 3.3 CQ-03 — Cleanup bugs (verified)
- `daily/monthly.cleanup` nulls `stored_path`, `permission_path`, `bizom_path` but **not `onduty_path`** (`daily/monthly.py:1004`), while it `rmtree`s the whole `storage/uploads/<date>` folder. `service.recalculate` then tries to read the On Duty file → `FileNotFoundError` → HTTP 500. Days without an On Duty Report fail differently: all paths are None, `process_files` raises `FileError("Choose a file to upload.")`, and because the `recalculate` route only catches `LookupError` (`api/routers/daily.py:206-213`) this also surfaces as an HTTP 500 rather than a clear message. Either way, a cleaned day cannot be recalculated — expected, but not reported cleanly.
- `_days()` selects only `is_current=True` uploads, so `employee_day` rows of **superseded** uploads in the cleaned month are not deleted — daily attendance data outlives the retention policy.
- `rmtree` happens before the DB commit: if the commit fails, files are gone while rows/paths remain.

### 3.4 CQ-04 — Gmail transport
- `daily/mailer._gmail` requests a new OAuth access token **for every message** (token is valid ~1 h).
- `send_items` retries on any `MailError`, including `httpx` timeouts — a send that Gmail accepted but whose response timed out is sent again (`INFERRED`, standard at-least-once behaviour).
- No Gmail rate-limit/backoff handling beyond the fixed retry.

### 3.5 CQ-05 — Module divergence (verified)
| Aspect | Module 1 | Module 2 |
|---|---|---|
| Audit log | yes | **none** |
| Send log | `email_log` | `sales_mail_item` only |
| Duplicate guard at send | `_already_delivered` re-check | plan-time only |
| Retries | `retry_attempts` with back-off | single attempt |
| Test mode | `.eml` only; test address redirect also respects mode | test address and `pilot_live` **really send** |
| File inspection | `inspect_file` | not used |
| Settings PUT | full body, `extra=forbid`, audited | partial merge, not audited |
| Permissions | resend MS, settings read MS | resend UP, settings read VI, case write VI |

Some differences may be intentional (e.g. testing "really receives" — documented in commit `4460487`), but they are not documented as a cross-module policy.

### 3.6 CQ-06 — Documentation drift (verified)
- README: "Pocket HRMS is the only source (Bizom is no longer used)" — true for Module 1 only; Module 2 is entirely Bizom-based and not described in the README.
- `database/models/sales.py` and `sales/geo.py` docstrings say location data is kept **6 months**; `SalesRules.keep_months` default is **12** (comment: "12 since 2026-11-22: training").
- `docs/DEPLOYMENT.md`: app on port 8000, folders under `D:\`; `start.bat`/`stop.bat` use port **8001**; `enable_always_on_boot.bat` hard-codes `C:\APIS_Attendance_Automation\…`; `register_tasks.ps1 -System` opens 8000 directly whereas DEPLOYMENT §6 says the app listens only on 127.0.0.1 behind IIS.
- DEPLOYMENT §5 restore = manual file copy; `main.py restore` (safer, integrity-checked) exists but is not mentioned there.
- `config/settings.yaml` line for `out_of_scope_categories` has a misplaced comment ("# Directors (Amit, Prem, Vimal Anand)…" belongs to `always_present_codes`).
- `pyproject.toml` name/description ("Intelligent HR MIS Platform") vs README ("APIS Daily Attendance") vs app name ("APIS HR Internal Portal").
- README references tag `v0.5.0-full` and docstrings reference a PRD/Build brief — not present in the clone.

### 3.6a CQ-13 — Month-end tasks run daily (verified)
- `deploy/scripts/register_tasks.ps1` registers "APIS Monthly Summary" with `New-ScheduledTaskTrigger -Daily -At $MonthlyTime` (10:00); `register_sales_tasks.ps1` does the same for "APIS Field Sales Monthly" (10:30). Script comments say "1st of the month".
- `main.py monthly` → `daily/monthly.generate(month=None → previous month)` has no "already generated / not the 1st" guard; `sales/monthly.generate` likewise. Both supersede unsent items and mark already-sent recipients DUPLICATE, so recipients are not re-mailed, but HR's pending approvals are replaced daily and the archive/summary are rewritten for the whole following month.

### 3.7 CQ-07 — Data model trade-offs
- Daily aggregates (`day_upload.insights`) and Field Sales summaries are JSON blobs; reporting across days re-reads rows or parses JSON in Python.
- Employee master attributes are snapshotted into `employee_day` at upload time — correct for history, but routing changes need `recalculate`, which needs the raw files (gone after cleanup).
- No unique constraint enforcing one `is_current` row per date (code-enforced only); a race between the UI and the scheduled job could create two current rows (`INFERRED`; SQLite serialisation makes it unlikely).

### 3.8 CQ-08/09 — Size and duplication
- Largest files: `daily/monthly.py` 1009 lines (KPIs, Excel layout, HTML, cleanup in one module), `sales/report.py` 846, `daily/mail.py` 845, `daily/templates/monthly_dashboard.html` 847, `api/routers/sales.py` 674 (contains business logic such as `sign_switch` loops and `_cases_range`).
- Parallel implementations: mail plan/send (`daily/mail.py` vs `sales/mail.py`), jobs (`daily/jobs.py` vs `sales/jobs.py`), reports, monthly, settings stores, staff/employee masters, email validation (`daily/settings_store.valid_email` vs `sales/config.valid_email`).

### 3.9 CQ-10 — Dead / unused (verified by grep)
- `ingestion/file_reader.read_for_dataset` (no callers) → its helper path `read_table` used only by it.
- `ingestion/checksum.sha256_file` (no callers).
- `daily/service.process_upload`, `upload_and_send`, `read_file` — used only by tests.
- `pandas` pinned in `requirements.txt` but never imported.
- Legacy Bizom columns on `day_upload`/`employee_day` (`bizom_*`, `source`, `bizom_status`, `hq`) kept "for old days".
- `EmailSettings.always_cc` "kept for old settings; not shown".
- Reserved logical schemas `staging`, `hr`, `attendance`, `reporting` with no tables; `database/schema/` empty; `tests/regression/` and `tests/fixtures/` empty.
- `security.user_department_access` table exists but has no effect.

### 3.10 Error handling
- Expected errors are typed (`FileError`, `UploadError`, `EmployeeError`, `MailError`, `JobLocked`) and mapped to 4xx with user-readable messages — good.
- No global handler for unexpected exceptions (FastAPI default 500, logged by Uvicorn); job wrappers do catch-all + alert.
- Some broad `except Exception` (`daily/jobs.run_daily`, `api/routers/sales.job_daily`, `sales/feedback.read`) — acceptable at boundaries.

### 3.11 Performance & scalability
- Current scale (hundreds of HO employees; field staff likely low thousands — `NOT VERIFIED`) fits SQLite comfortably.
- Hot spots: per-request full scans in Python (`routing.routes()` loads every employee per plan; `geo.visible_codes` scans all `sales_employee` per call; `/days` executes one `EmailLog` query per listed day — N+1 up to 400 queries; `_known_categories` parses 30 JSON blobs).
- ML retraining (`ml.rescore`) and photo comparisons run on every upload in-request.
- Memory: uploads read fully into memory (≤25/60 MB), Excel built in memory — fine at this size.

### 3.12 Naming & conventions
- Consistent snake_case Python, short helper names, plain-language user messages, dates `dd-Mon-YYYY`, 12-hour display times, durations `h:mm`.
- Mixed status vocabularies (`SENT/SAVED/TEST_SENT/…`) defined as module constants — good — but duplicated per module.
- Frontend: TypeScript `strict`, `noUnused*`; page components grouped by module; types in `api/types.ts`, `sales/types.ts`.

## 4. Technical debt register (prioritised)

1. CQ-01 transactional sends (critical).
2. CQ-03 cleanup bugs and CQ-13 daily-firing month-end tasks (small, contained fixes).
3. CQ-05 align Module 2 audit/permissions/inspection.
4. CQ-02 move long work off the request path (or at least out of the write transaction).
5. CQ-11 add CI running `pytest` + `npm test` + type checks.
6. CQ-06 reconcile docs (README Module 2 section, ports, paths, retention).
7. CQ-04 cache access tokens; idempotent send design.
8. CQ-10 remove dead code/deps when convenient.
