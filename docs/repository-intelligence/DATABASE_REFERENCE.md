# Database Reference

Source of truth: ORM models in `database/models/*.py` and Alembic revisions `database/migrations/versions/0001`–`0019`. No live database was inspected (`ACCESS REQUIRED` for production data/row counts). Whether the models exactly match the migrated schema was **not** checked with `alembic check`/autogenerate (dependencies not installable here — `NOT VERIFIED`); a test (`tests/integration/test_database.py`) exists for this area.

## 1. Engines & schemas

| Profile (`config/database.yaml`) | Backend | Notes |
|---|---|---|
| `dev_sqlite` (default) | SQLite `storage/dev/apis_mis_dev.db` | refused when `APP_ENV=production` |
| `postgresql` | PostgreSQL `apis` on the server (`DB_HOST`, `DB_NAME`, `DB_USER`, `DB_PASSWORD`) | production (the only production profile) |
| `mssql` | SQL Server via pyodbc, Encrypt=yes | `DB_HOST`, `DB_NAME`, `DB_USER`/`DB_PASSWORD` or `DB_TRUSTED_CONNECTION` |

- Logical schemas: `security`, `audit`, `daily` (all Module 1 **and** Module 2 tables live in `daily`). On SQLite they are flattened (`schema_translate_map`), so table names must be globally unique.
- SQLite connection pragmas (`database/connection.py`): `foreign_keys=ON`, `busy_timeout=15000`, `journal_mode=WAL`, `synchronous=NORMAL`.
- Naming convention for constraints (`database/models/base.py`): `pk_%(table)s`, `fk_%(table)s_%(col)s_%(ref)s`, `ix_…`, `uq_…`, `ck_…`.
- `BigId` = BIGINT on SQL Server, INTEGER on SQLite (for autoincrement). `UtcDateTime` = `DateTime(timezone=True)`; naive values read back from SQLite are treated as UTC.

## 2. ER overview

```mermaid
erDiagram
  app_user ||--o{ user_role : has
  app_role ||--o{ user_role : grants
  app_role ||--o{ role_permission : has
  permission ||--o{ role_permission : in
  app_user ||--o{ user_department_access : scoped

  day_upload ||--o{ employee_day : contains
  day_upload ||--o{ email_log : logged
  day_upload ||--o{ mail_item : planned

  sales_day_upload ||--o{ sales_employee_day : contains
  sales_day_upload ||--o{ sales_mail_item : planned
  sales_day_upload ||--o{ sales_call : contains
```

Only the relationships above are enforced with **foreign keys**. Everything else is joined by **business keys without FKs**: `employee_day.employee_code ↔ employee.code`, `mail_recipient.email ↔ employee.team_lead_email/hod_email`, all `sales_*` tables by `code` + `day`, `sales_photo_pair.a_id/b_id ↔ sales_photo.id`, `audit.user_activity_log.user_id` (intentionally no FK so audit survives user changes).

## 3. `security` schema (migration 0001)

| Table | PK | Columns (key ones) | Constraints / indexes |
|---|---|---|---|
| `app_user` | `user_id` int | `username` (unique, stored lower-case), `display_name`, `email`, `password_hash` (bcrypt, null for future SSO), `auth_provider`='LOCAL', `is_active`, `failed_login_count`, `locked_until`, `last_login_at`, `created_at`, `updated_at`, `created_by` | unique `username` |
| `app_role` | `role_id` | `role_code` unique, `description` | |
| `permission` | `permission_id` | `permission_code` unique, `description` | |
| `user_role` | (`user_id`,`role_id`) | `granted_at`, `granted_by` | FKs to `app_user`, `app_role` |
| `role_permission` | (`role_id`,`permission_id`) | | FKs; **fully rewritten by `init-db`** from `config/security.yaml` |
| `user_department_access` | (`user_id`,`department_code`) | `granted_at`, `granted_by` | FK `app_user`; **not used for any data filtering** in current code (verified: `Principal.departments` is only echoed in `/auth/me`) |

## 4. `audit` schema (0001)

`user_activity_log(activity_id BigId PK, occurred_at, user_id, username, action, outcome, detail TEXT JSON redacted)`; indexes on `occurred_at`, `user_id`. Append-only by convention (no update/delete path in code). Actions written by code (grep of literal `record_activity` calls): `LOGIN`, `LOGOUT`, `DAY_UPLOAD`, `MAIL_PLAN`, `MAIL_SEND`, `EMPLOYEE_CREATE`, `EMPLOYEE_UPDATE`, `EMPLOYEE_LEFT`, `EMPLOYEE_RESTORE`, `EMPLOYEE_IMPORT`, `SETTINGS_RULES`, `SETTINGS_EMAIL`, `TEST_EMAIL`, `ONDUTY_HISTORY`, `HOLIDAY_LIST`; outcomes `SUCCESS`, `FAILED`, `DENIED`. Calls with non-literal action names, if any, are `NOT VERIFIED`. **Module 2 writes nothing here.**

## 5. `daily` schema — Module 1 (Head Office)

| Table | Purpose | Key columns | Notes |
|---|---|---|---|
| `day_upload` | One processed day (re-upload creates a new row; the old one gets `is_current=False`) | `upload_id` PK, `report_date`, `is_current`, file triplets `original_filename/stored_path/sha256` (Attendance Summary), `permission_*`, `onduty_*`, legacy `bizom_*`, `employees`, `insights` TEXT JSON (all scopes, highlights, sources), `rules` TEXT JSON (rules used), `uploaded_by`, `uploaded_at` | index `report_date`. **No unique constraint** on (`report_date`, `is_current`) — "one current row per date" is enforced only in code |
| `employee_day` | One employee on one uploaded day | `id`, `upload_id` FK, `employee_code`, `employee_name`, `category`, `department`, `hod_name`, `team`, `reporting_manager`, `shift_name`, `in_time`/`out_time` "HH:MM", `punches`, `work_minutes`, `leave_type`, `day_portion`, `status` (PRESENT, MISSING_PUNCH, ON_DUTY, WFH, HALF_DAY, LEAVE, ABSENT, WEEK_OFF, HOLIDAY, NOT_TRACKED), `late_minutes`, `early_minutes`, `flags` CSV (LATE, FLEXI, LEFT_EARLY, SHORT_HOURS, LONG_HOURS, MISSING_PUNCH, PERMISSION, PERMISSION_PENDING, ON_DUTY_APPROVED, ON_DUTY_PENDING, ALWAYS_PRESENT), `source`, `bizom_status`, `designation`, `hq`, `permission` text, `on_duty` text | indexes `upload_id`, `employee_code`. Master attributes are **snapshotted** per day |
| `app_setting` | Key/value JSON settings shared by both modules | `key` PK, `value` JSON, `updated_by`, `updated_at` | keys verified: `rules`, `email`, `holiday_calendar`, `sales_rules`, `sales_email`, `sales_learning` |
| `email_log` | Delivery audit for Module 1 sends | `upload_id` FK, `scope` (recipient key), `recipients` (incl. "BCC: …"), `subject`, `mode` TEST/LIVE, `status`, `error`, `outbox_file`, `sent_by`, `sent_at` | index `upload_id` |
| `employee` | Employee master | `code` unique (upper-case), `name`, `department`, `date_of_joining`, `hod_name`, `hod_email`, `team_lead_email` ("Sub split ID"), `also_to` (0010), `reporting_manager`, `status` ACTIVE/LEFT, `routing_issue` (0005), `exit_date`, `source` IMPORT/MANUAL, audit columns | index `hod_name`. Never deleted — Left instead |
| `employee_change` | Field-level change history | `employee_code`, `action`, `changes` JSON `{field:[old,new]}`, `actor`, `occurred_at` | index `employee_code` |
| `mail_recipient` | Per-recipient on/off switch & display name (Recipient_Master) | `email` unique lower-case, `name`, `active`, `effective_from/to`, `updated_by` | |
| `mail_item` | One planned email per recipient per day (also month-end with `recipient_key` `MONTHLY:…`) | `upload_id` FK, `report_date`, `recipient_key` (email / DIRECTOR / HR), `recipient_name`, `role`, `to_addrs`, `cc_addrs`, `subject`, `content` JSON (codes per section), `counts` JSON, `status` (PENDING, SENT, SAVED, FAILED, HELD, DISABLED, DUPLICATE, SUPERSEDED, TEST_SENT), `note`, `attempts`, `outbox_file`, `created_at`, `approved_by`, `sent_at` | index (`report_date`,`recipient_key`). Content is **re-rendered from stored rows** at send/preview time |
| `job_run` | Job history (DAILY, MONTHLY, BACKUP, CLEANUP) | `job`, `target`, `trigger`, `status` (RUNNING/SUCCESS/PARTIAL/FAILED/SKIPPED), `summary` JSON, `error`, `started_by`, `started_at`, `finished_at` | index `started_at` |
| `monthly_summary` | Permanent month-end result | `month` PK "YYYY-MM", `days`, `employees`, `attendance_pct`, `summary` JSON, `archive_path`, `archive_sha256`, `status` GENERATED/ARCHIVED/CLEANED, `generated_by/at`, `cleaned_at` | survives cleanup |

Dropped table: `recipient` (created 0002, dropped 0005 in favour of `mail_recipient`).

## 6. `daily` schema — Module 2 (Field Sales, migrations 0008–0019)

| Table | Purpose | Key columns / constraints |
|---|---|---|
| `sales_employee` | Field staff list (HR) | `code` unique, `name`, `designation`, `zone`, `hq`, `channel`, `manager_name/email`, `asm_name/email`, `zonal_name/email`, `hod_name/email`, `date_of_joining`, `holiday_state`, `holiday_state_by` (0019), `status`, `exit_date`, `source`, `updated_by/at` |
| `sales_day_upload` | One processed Bizom day | `report_date`, `is_current` (index on both), file **names** only (`attendance_file`, `eod_file`, `calls_file`), `sha256` (comma-joined, 40-char prefixes), `people`, `summary` JSON (counts, warnings, verify result, off_day), `uploaded_by/at` |
| `sales_employee_day` | Person-day | FK `upload_id`; status (PRESENT, LATE, HALF_DAY, LEAVE, WEEK_OFF, ABSENT), times, `market_minutes`, `km`, call counters, `order_value`, `flags`, `geo_flags`, `geo_evidence` JSON, `photo_url`, `present_type` (0017), `in_master` |
| `sales_mail_item` | Planned/sent Field Sales email = the send log | FK `upload_id`, `report_date` (index), `recipient_key`, `role`, `to/cc`, `subject`, `content`, `counts`, `status`, `attempts`, `outbox_file`, `sent_at`, `approved_by` |
| `sales_job_run` | Field Sales job history | as `job_run` |
| `sales_location` | ATT/EOD lat/lng per person-day | unique (`code`,`day`,`kind`), index `day`; source DAY/HISTORY |
| `sales_device` | Phone as HMAC code (never the IMEI) | unique (`code`,`day`), index (`day`,`device`) |
| `sales_call` | Outlet visit with location | FK `upload_id`; index (`day`,`code`) |
| `sales_outlet` | Outlet master from Call Variance (no phone numbers) | `outlet_id` PK; kept permanently |
| `sales_case` | HR (or email-link) review of a flagged person-day | unique (`code`,`day`); status OPEN/OK/ACTION, `note`, `reason` (0017), `reviewed_by/at` |
| `sales_history_day` | Status per person-day from Bizom multi-day report | unique (`code`,`day`), `present_type` (0017) |
| `sales_photo` | Selfie fingerprint (photo never stored) | unique `url`; indexes `status`, (`day`,`code`), `sha256`; `phash`, size, faces, brightness, sharpness, `exif_time`, `flags`, `evidence` |
| `sales_day_score` | Learned anomaly/risk per person-day | unique (`code`,`day`); `anomaly`, `unusual`, `risk` 0–100, `reasons` |
| `sales_photo_pair` | Confirmed/unconfirmed look-alike selfie pairs | unique (`a_id`,`b_id`), `points` (ORB/RANSAC matches) |

Dropped table: `sales_claim` (created 0012, dropped 0014).

## 7. Migration history

| Rev | Change |
|---|---|
| 0001 | security + audit tables; on SQL Server creates schemas `IF SCHEMA_ID(...) IS NULL` |
| 0002 | daily: `app_setting`, `day_upload`, `recipient`, `email_log`, `employee_day` |
| 0003 | `employee`, `employee_change`; master columns on `employee_day` |
| 0004 | Bizom columns on `day_upload`/`employee_day` (legacy for Module 1) |
| 0005 | `employee.routing_issue`; `mail_recipient`, `mail_item`; drop `recipient` |
| 0006 | Permission Report columns |
| 0007 | `job_run`, `monthly_summary` |
| 0008 | Module 2 core: `sales_employee`, `sales_day_upload`, `sales_employee_day`, `sales_mail_item` |
| 0009 | `sales_job_run` |
| 0010 | `employee.also_to` |
| 0011 | geo columns; `sales_location`, `sales_device`, `sales_call`, `sales_outlet`, `sales_case` |
| 0012 | `sales_history_day`, `sales_claim` |
| 0013 | `sales_photo` |
| 0014 | drop `sales_claim` |
| 0015 | `sales_day_score` |
| 0016 | `sales_photo_pair` |
| 0017 | `present_type` ×2, `sales_case.reason` |
| 0018 | On Duty Report columns on `day_upload` + `employee_day.on_duty` |
| 0019 | `sales_employee.holiday_state`, `holiday_state_by` |

All revisions define `downgrade()`. Migrations run in **one transaction** (`engine.begin()` in `database/migrate.py`).

## 8. Access patterns & transactions

- All access through SQLAlchemy ORM / Core `select()`; the only raw SQL is `SELECT 1` / `SELECT version_num FROM alembic_version` (health) and schema DDL in 0001. No string-built SQL from user input (verified by grep).
- Database screen (`api/routers/database.py`) reflects tables at runtime, validates table/column names against the live schema, masks columns named like password/secret/token, read-only `SELECT` with `LIMIT` (CSV max 200 000 rows).
- Unit of work: one `session_scope` per HTTP request (`api/deps.get_db`) and per job step. No explicit locking; SQLite serialises writers.
- JSON-in-TEXT columns (`insights`, `summary`, `content`, `counts`, `evidence`, `app_setting.value`) are parsed in Python; they cannot be queried/indexed in SQL.

## 9. Data flow (ingestion → presentation), Module 1

```
Pocket HRMS export (.xlsx/.csv/.xls-html)
  → storage/uploads/<date>/<kind>_<sha12>_<name>   (raw file kept until monthly cleanup)
  → employee_day (per-employee snapshot)  +  day_upload.insights (aggregates JSON)
  → mail_item (who gets which codes)      →  render on demand → Gmail / outbox .eml
  → email_log + user_activity_log
  → monthly_summary + archive .xlsx (permanent)  → cleanup deletes employee_day + raw files
```

Module 2: raw Bizom files are **never stored**; only derived rows + fingerprints.

## 10. Retention & deletion (verified)

| Data | Rule | Where |
|---|---|---|
| Module 1 daily rows + raw uploads | Manual guarded cleanup of months older than `jobs.keep_months` (default 2) | `daily/monthly.py: check_cleanup / cleanup` |
| Module 1 superseded uploads' `employee_day` rows | **Not deleted by cleanup** (only current uploads' rows are) | `monthly.cleanup` uses `_days()` which selects `is_current=True` |
| `day_upload.onduty_path` after cleanup | **Not nulled** (stored_path, permission_path, bizom_path are) → stale path to a deleted file | `daily/monthly.py:1004` |
| Field Sales locations, devices, calls, selfie fingerprints, photo URLs | Deleted after `SalesRules.keep_months` (default **12**; some docstrings still say 6) on every upload | `sales/geo.purge`, `sales/photos.purge` |
| SQLite backups | Pruned after `jobs.backup_keep_days` (30) | `daily/jobs.backup` |
| Inbox files | Module 1 moved to `inbox/processed/<date>/` (kept); Module 2 deleted | `daily/jobs._move_done`, `sales/jobs.py:154` |
| Outbox `.eml`, archives, logs | No automatic deletion (`NOT FOUND`) | — |
| Remarks / permission Reason free text | Never stored | `ingestion/reshapers.py`, `daily/permissions.py` |

## 11. Validation

- File level: `ingestion/file_inspector.py` (Module 1 only).
- Row level: date parsing (`analysis.parse_date`), single-date rule, exclusion regexes, code normalisation (upper-case), email validation (`settings_store.valid_email`, `sales/config.valid_email`).
- Settings: Pydantic models with `extra="forbid"` (Module 1 rules/email) — unknown keys rejected; Module 2 merges partial bodies into the existing model.
