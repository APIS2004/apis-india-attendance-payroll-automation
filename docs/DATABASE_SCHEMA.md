# Database schema

Generated from the SQLAlchemy models (`database/models/`) on 2026-11-28 — it reflects the code, not a guess. One SQLite database
(WAL mode); schema changes only through Alembic migrations (`database/migrations/versions/`, 25 migrations, latest `0025_day_upload_data_source`).
All migrations added in this programme (0021–0025) are additive. `0025` adds `day_upload.data_source` (`FILES` | `API`,
default `FILES`): where a stored Head Office day came from (P13 API mode). The Database page lists 41 tables: these 40 plus `alembic_version` (migration bookkeeping). Every table below lives in the application schema.

Identity rule everywhere: the employee code, trimmed and upper-cased. Pocket HRMS (`pocket_employee`) is the authoritative
employee master; `employee` (Module 1 routing master) and `sales_employee` (Module 2 staff list) hold only routing data that
Pocket HRMS does not have and are compared with it (`workforce.conflicts()`).

## Module 3 — Pocket HRMS data centre

### `pocket_attendance`

Synchronized daily attendance punch/hours records from Pocket HRMS GetAttendanceAPI.

| Column | Type | Null | Key / constraint |
|---|---|---|---|
| `id` | BIGINT | no | PK |
| `employee_code` | VARCHAR | no | unique |
| `employee_name` | VARCHAR | yes |  |
| `designation` | VARCHAR | yes |  |
| `grade` | VARCHAR | yes |  |
| `attendance_date` | DATE | no | unique |
| `in_time` | VARCHAR | yes |  |
| `out_time` | VARCHAR | yes |  |
| `in_raw` | VARCHAR | yes |  |
| `out_raw` | VARCHAR | yes |  |
| `early_time` | VARCHAR | yes |  |
| `late_time` | VARCHAR | yes |  |
| `total_working_hrs` | VARCHAR | yes |  |
| `ot_hours` | VARCHAR | yes |  |
| `normal_working_hours` | VARCHAR | yes |  |
| `normal_working_hours_woho` | VARCHAR | yes |  |
| `punch_state` | VARCHAR | no |  |
| `is_matched` | BOOLEAN | no |  |
| `synced_at` | DATETIME | no |  |

Indexes: `ix_pocket_att_date` (attendance_date); `ix_pocket_att_code` (employee_code)

### `pocket_change`

History of what Pocket HRMS changed: one row per new / changed / missing / returned employee or changed punch day.

| Column | Type | Null | Key / constraint |
|---|---|---|---|
| `id` | BIGINT | no | PK |
| `entity` | VARCHAR | no |  |
| `employee_code` | VARCHAR | no |  |
| `day` | DATE | yes |  |
| `action` | VARCHAR | no |  |
| `changes` | TEXT | yes |  |
| `run_id` | BIGINT | yes |  |
| `occurred_at` | DATETIME | no |  |

Indexes: `ix_pocket_change_code` (entity, employee_code); `ix_pocket_change_occurred` (occurred_at)

### `pocket_day_status` (P11)

Day status from Pocket HRMS Get Attendance: one row per employee code and date (`uq_pocket_day_status_code_date`). Columns:
`employee_code`, `attendance_date`, `status`, `planned_shift`, `shift_time`, `shift_start`, `shift_end`, `in_time`, `out_time`,
`total_working_hrs`, `reporting_manager_code`, `reporting_manager_name`, `apply_type`, `apply_date`, `apply_status`,
`accepted_date`, `accepted_manager_code`, `accepted_manager_name`, `total_working_days`, `is_matched`, `synced_at`.
Changes go to `pocket_change` (entity `DAY_STATUS`). Indexes: `ix_pocket_day_status_date`, `ix_pocket_day_status_rm`.

### `pocket_holiday` (P11)

Holiday calendar from Pocket HRMS Get Holidays: `year`, `location`, `holiday_date` (unique with location), `name`,
`is_optional`, `missing_since` (no longer returned; never deleted), `synced_at`. Index: `ix_pocket_holiday_year`.

### `pocket_reporting_line` (P12)

Reporting manager from the Pocket HRMS employee master. Columns: `employee_code` (PK), `manager_raw`, `manager_code`,
`manager_name`, `synced_at`.

### `pocket_lookup` (P12)

Official category and dropdown lists. Columns: `field`, `item_id`, `name` (unique with field), `missing_since`, `synced_at`.

### `pocket_salary` (P12, VIEW_PAYROLL)

Latest processed salary per employee and fetch month. Columns: `employee_code`, `fetch_month` (YYYY-MM; unique with
code), `net_pay`, `gross`, `total_deductions`, `has_payroll`, `fetched_at`, `fetched_by`. It holds no bank, identity or
payslip data.

### `pocket_employee`

Synchronized employee master sourced from Pocket HRMS GetEmployeeMasterfiltered.

| Column | Type | Null | Key / constraint |
|---|---|---|---|
| `id` | INTEGER | no | PK |
| `code` | VARCHAR | no | unique |
| `name` | VARCHAR | no |  |
| `first_name` | VARCHAR | yes |  |
| `middle_name` | VARCHAR | yes |  |
| `last_name` | VARCHAR | yes |  |
| `company` | VARCHAR | yes |  |
| `category` | VARCHAR | yes |  |
| `department` | VARCHAR | yes |  |
| `designation` | VARCHAR | yes |  |
| `grade` | VARCHAR | yes |  |
| `branch` | VARCHAR | yes |  |
| `location` | VARCHAR | yes |  |
| `city` | VARCHAR | yes |  |
| `state` | VARCHAR | yes |  |
| `cost_centre` | VARCHAR | yes |  |
| `hod_name` | VARCHAR | yes |  |
| `emp_status` | VARCHAR | no |  |
| `is_active` | BOOLEAN | no |  |
| `date_of_joining` | DATE | yes |  |
| `confirmation_date` | DATE | yes |  |
| `resignation_date` | DATE | yes |  |
| `last_working_date` | DATE | yes |  |
| `missing_since` | DATE | yes |  |
| `work_email` | VARCHAR | yes |  |
| `raw_hash` | VARCHAR | no |  |
| `synced_at` | DATETIME | no |  |
| `created_at` | DATETIME | no |  |
| `updated_at` | DATETIME | no |  |

Indexes: `ix_pocket_employee_loc` (location); `ix_pocket_employee_status` (emp_status); `ix_pocket_employee_hod` (hod_name); `ix_pocket_employee_dept` (department)

### `pocket_sync_run`

Synchronization audit log and latest status/timestamp for Pocket HRMS API syncs.

| Column | Type | Null | Key / constraint |
|---|---|---|---|
| `id` | BIGINT | no | PK |
| `sync_type` | VARCHAR | no |  |
| `target_from` | DATE | yes |  |
| `target_to` | DATE | yes |  |
| `status` | VARCHAR | no |  |
| `records_fetched` | INTEGER | no |  |
| `records_inserted` | INTEGER | no |  |
| `records_updated` | INTEGER | no |  |
| `records_unchanged` | INTEGER | no |  |
| `duplicates_skipped` | INTEGER | no |  |
| `partial_skipped` | INTEGER | no |  |
| `unmatched_count` | INTEGER | no |  |
| `error_kind` | VARCHAR | yes |  |
| `error_message` | VARCHAR | yes |  |
| `triggered_by` | VARCHAR | no |  |
| `started_at` | DATETIME | no |  |
| `finished_at` | DATETIME | yes |  |
| `details` | TEXT | yes |  |

Indexes: `ix_pocket_sync_started` (started_at)

## Module 1 — Attendance Automation

### `app_setting`

| Column | Type | Null | Key / constraint |
|---|---|---|---|
| `key` | VARCHAR | no | PK |
| `value` | TEXT | no |  |
| `updated_by` | VARCHAR | yes |  |
| `updated_at` | DATETIME | no |  |

### `day_upload`

One uploaded day. Re-uploading a date replaces it (the old one is kept, not current).

| Column | Type | Null | Key / constraint |
|---|---|---|---|
| `upload_id` | INTEGER | no | PK |
| `report_date` | DATE | no |  |
| `original_filename` | VARCHAR | yes |  |
| `stored_path` | VARCHAR | yes |  |
| `sha256` | VARCHAR | yes |  |
| `bizom_filename` | VARCHAR | yes |  |
| `bizom_path` | VARCHAR | yes |  |
| `bizom_sha256` | VARCHAR | yes |  |
| `permission_filename` | VARCHAR | yes |  |
| `permission_path` | VARCHAR | yes |  |
| `permission_sha256` | VARCHAR | yes |  |
| `onduty_filename` | VARCHAR | yes |  |
| `onduty_path` | VARCHAR | yes |  |
| `onduty_sha256` | VARCHAR | yes |  |
| `is_current` | BOOLEAN | no |  |
| `employees` | INTEGER | no |  |
| `insights` | TEXT | no |  |
| `rules` | TEXT | no |  |
| `uploaded_by` | VARCHAR | no |  |
| `uploaded_at` | DATETIME | no |  |

Indexes: `ix_day_upload_date` (report_date)

### `employee`

Employee master maintained by HR (imported from the HR Excel, edited in the app).

| Column | Type | Null | Key / constraint |
|---|---|---|---|
| `id` | INTEGER | no | PK |
| `code` | VARCHAR | no | unique |
| `name` | VARCHAR | no |  |
| `department` | VARCHAR | yes |  |
| `date_of_joining` | DATE | yes |  |
| `hod_name` | VARCHAR | yes |  |
| `hod_email` | VARCHAR | yes |  |
| `team_lead_email` | VARCHAR | yes |  |
| `also_to` | VARCHAR | yes |  |
| `reporting_manager` | VARCHAR | yes |  |
| `status` | VARCHAR | no |  |
| `routing_issue` | VARCHAR | yes |  |
| `exit_date` | DATE | yes |  |
| `source` | VARCHAR | no |  |
| `created_at` | DATETIME | no |  |
| `updated_at` | DATETIME | no |  |
| `updated_by` | VARCHAR | yes |  |

Indexes: `ix_employee_hod` (hod_name)

### `employee_change`

Every create / update / leave / restore / import change, with old and new values.

| Column | Type | Null | Key / constraint |
|---|---|---|---|
| `id` | BIGINT | no | PK |
| `employee_code` | VARCHAR | no |  |
| `action` | VARCHAR | no |  |
| `changes` | TEXT | yes |  |
| `actor` | VARCHAR | no |  |
| `occurred_at` | DATETIME | no |  |

Indexes: `ix_employee_change_code` (employee_code)

### `job_run`

One run of an unattended job (daily / monthly / backup / cleanup), for the Automation screen.

| Column | Type | Null | Key / constraint |
|---|---|---|---|
| `id` | BIGINT | no | PK |
| `job` | VARCHAR | no |  |
| `target` | VARCHAR | yes |  |
| `trigger` | VARCHAR | no |  |
| `status` | VARCHAR | no |  |
| `summary` | TEXT | yes |  |
| `error` | VARCHAR | yes |  |
| `started_by` | VARCHAR | no |  |
| `started_at` | DATETIME | no |  |
| `finished_at` | DATETIME | yes |  |

Indexes: `ix_job_run_started` (started_at)

### `mail_recipient`

Per-recipient switch and display name (Recipient_Master sheet). Absent = active, name derived.

| Column | Type | Null | Key / constraint |
|---|---|---|---|
| `id` | INTEGER | no | PK |
| `email` | VARCHAR | no | unique |
| `name` | VARCHAR | yes |  |
| `active` | BOOLEAN | no |  |
| `effective_from` | DATE | yes |  |
| `effective_to` | DATE | yes |  |
| `updated_by` | VARCHAR | yes |  |

### `monthly_summary`

Month-end result: kept permanently, even after that month's daily rows are cleaned up.

| Column | Type | Null | Key / constraint |
|---|---|---|---|
| `month` | VARCHAR | no | PK |
| `days` | INTEGER | no |  |
| `employees` | INTEGER | no |  |
| `attendance_pct` | VARCHAR | yes |  |
| `summary` | TEXT | no |  |
| `archive_path` | VARCHAR | yes |  |
| `archive_sha256` | VARCHAR | yes |  |
| `status` | VARCHAR | no |  |
| `generated_by` | VARCHAR | no |  |
| `generated_at` | DATETIME | no |  |
| `cleaned_at` | DATETIME | yes |  |

### `email_log`

| Column | Type | Null | Key / constraint |
|---|---|---|---|
| `id` | BIGINT | no | PK |
| `upload_id` | INTEGER | no | FK → day_upload.upload_id |
| `scope` | VARCHAR | no |  |
| `recipients` | VARCHAR | no |  |
| `subject` | VARCHAR | no |  |
| `mode` | VARCHAR | no |  |
| `status` | VARCHAR | no |  |
| `error` | VARCHAR | yes |  |
| `outbox_file` | VARCHAR | yes |  |
| `sent_by` | VARCHAR | no |  |
| `sent_at` | DATETIME | no |  |

Indexes: `ix_email_log_upload` (upload_id)

### `employee_day`

| Column | Type | Null | Key / constraint |
|---|---|---|---|
| `id` | BIGINT | no | PK |
| `upload_id` | INTEGER | no | FK → day_upload.upload_id |
| `employee_code` | VARCHAR | no |  |
| `employee_name` | VARCHAR | yes |  |
| `category` | VARCHAR | no |  |
| `department` | VARCHAR | yes |  |
| `hod_name` | VARCHAR | yes |  |
| `team` | VARCHAR | yes |  |
| `reporting_manager` | VARCHAR | yes |  |
| `shift_name` | VARCHAR | yes |  |
| `in_time` | VARCHAR | yes |  |
| `out_time` | VARCHAR | yes |  |
| `punches` | INTEGER | no |  |
| `work_minutes` | INTEGER | yes |  |
| `leave_type` | VARCHAR | yes |  |
| `day_portion` | VARCHAR | yes |  |
| `status` | VARCHAR | no |  |
| `late_minutes` | INTEGER | no |  |
| `early_minutes` | INTEGER | no |  |
| `flags` | VARCHAR | yes |  |
| `source` | VARCHAR | yes |  |
| `bizom_status` | VARCHAR | yes |  |
| `designation` | VARCHAR | yes |  |
| `hq` | VARCHAR | yes |  |
| `permission` | VARCHAR | yes |  |
| `on_duty` | VARCHAR | yes |  |

Indexes: `ix_employee_day_upload` (upload_id); `ix_employee_day_code` (employee_code)

### `mail_item`

One planned email for one recipient and one day. Content is rendered from the stored lists.

| Column | Type | Null | Key / constraint |
|---|---|---|---|
| `id` | BIGINT | no | PK |
| `upload_id` | INTEGER | no | FK → day_upload.upload_id |
| `report_date` | DATE | no |  |
| `recipient_key` | VARCHAR | no |  |
| `recipient_name` | VARCHAR | no |  |
| `role` | VARCHAR | no |  |
| `to_addrs` | VARCHAR | yes |  |
| `cc_addrs` | VARCHAR | yes |  |
| `subject` | VARCHAR | no |  |
| `content` | TEXT | no |  |
| `counts` | TEXT | no |  |
| `status` | VARCHAR | no |  |
| `note` | VARCHAR | yes |  |
| `attempts` | INTEGER | no |  |
| `outbox_file` | VARCHAR | yes |  |
| `created_at` | DATETIME | no |  |
| `approved_by` | VARCHAR | yes |  |
| `sent_at` | DATETIME | yes |  |

Indexes: `ix_mail_item_day` (report_date, recipient_key)

## Module 2 — Sales Attendance (Bizom)

### `sales_case`

The review of one person's day that needs checking: open / checked - OK / action taken, with a note.

| Column | Type | Null | Key / constraint |
|---|---|---|---|
| `id` | INTEGER | no | PK |
| `code` | VARCHAR | no | unique |
| `day` | DATE | no | unique |
| `status` | VARCHAR | no |  |
| `note` | VARCHAR | yes |  |
| `reason` | VARCHAR | yes |  |
| `reviewed_by` | VARCHAR | yes |  |
| `reviewed_at` | DATETIME | yes |  |

### `sales_day_score`

The learned scores of one person-day: how unusual it is for that person (0-1), whether it counts as an unusual day,

| Column | Type | Null | Key / constraint |
|---|---|---|---|
| `id` | BIGINT | no | PK |
| `code` | VARCHAR | no | unique |
| `day` | DATE | no | unique |
| `anomaly` | FLOAT | yes |  |
| `unusual` | BOOLEAN | no |  |
| `risk` | INTEGER | no |  |
| `reasons` | TEXT | yes |  |

Indexes: `ix_sales_day_score_day` (day)

### `sales_day_upload`

One processed Bizom day (attendance report, plus optional EOD and call reports).

| Column | Type | Null | Key / constraint |
|---|---|---|---|
| `upload_id` | INTEGER | no | PK |
| `report_date` | DATE | no |  |
| `is_current` | BOOLEAN | no |  |
| `attendance_file` | VARCHAR | yes |  |
| `eod_file` | VARCHAR | yes |  |
| `calls_file` | VARCHAR | yes |  |
| `sha256` | VARCHAR | yes |  |
| `people` | INTEGER | no |  |
| `summary` | TEXT | no |  |
| `uploaded_by` | VARCHAR | no |  |
| `uploaded_at` | DATETIME | no |  |

Indexes: `ix_sales_day_upload_date` (report_date, is_current)

### `sales_device`

The phone used to mark attendance, as a scrambled code (never the IMEI itself). Kept 6 months.

| Column | Type | Null | Key / constraint |
|---|---|---|---|
| `id` | BIGINT | no | PK |
| `code` | VARCHAR | no | unique |
| `day` | DATE | no | unique |
| `device` | VARCHAR | no |  |

Indexes: `ix_sales_device_day` (day, device)

### `sales_employee`

Field sales staff list (from HR): who should mark attendance in Bizom, and who their managers are.

| Column | Type | Null | Key / constraint |
|---|---|---|---|
| `id` | INTEGER | no | PK |
| `code` | VARCHAR | no | unique |
| `name` | VARCHAR | no |  |
| `designation` | VARCHAR | yes |  |
| `zone` | VARCHAR | yes |  |
| `hq` | VARCHAR | yes |  |
| `channel` | VARCHAR | yes |  |
| `manager_name` | VARCHAR | yes |  |
| `manager_email` | VARCHAR | yes |  |
| `asm_name` | VARCHAR | yes |  |
| `asm_email` | VARCHAR | yes |  |
| `zonal_name` | VARCHAR | yes |  |
| `zonal_email` | VARCHAR | yes |  |
| `hod_name` | VARCHAR | yes |  |
| `hod_email` | VARCHAR | yes |  |
| `date_of_joining` | DATE | yes |  |
| `holiday_state` | VARCHAR | yes |  |
| `holiday_state_by` | VARCHAR | yes |  |
| `status` | VARCHAR | no |  |
| `exit_date` | DATE | yes |  |
| `source` | VARCHAR | yes |  |
| `updated_by` | VARCHAR | yes |  |
| `updated_at` | DATETIME | no |  |

### `sales_history_day`

Attendance status per person per day from Bizom's multi-day AttendanceReport (days without a full daily upload).

| Column | Type | Null | Key / constraint |
|---|---|---|---|
| `id` | BIGINT | no | PK |
| `code` | VARCHAR | no | unique |
| `day` | DATE | no | unique |
| `status` | VARCHAR | no |  |
| `present_type` | VARCHAR | yes |  |
| `leave` | VARCHAR | yes |  |

Indexes: `ix_sales_history_day_day` (day)

### `sales_job_run`

History of Field Sales jobs (daily from the inbox, month-end), separate from Module 1's job history.

| Column | Type | Null | Key / constraint |
|---|---|---|---|
| `id` | INTEGER | no | PK |
| `job` | VARCHAR | no |  |
| `target` | VARCHAR | yes |  |
| `trigger` | VARCHAR | no |  |
| `status` | VARCHAR | no |  |
| `summary` | TEXT | yes |  |
| `error` | VARCHAR | yes |  |
| `started_by` | VARCHAR | no |  |
| `started_at` | DATETIME | no |  |
| `finished_at` | DATETIME | yes |  |

Indexes: `ix_sales_job_run_started` (started_at)

### `sales_location`

Where someone marked attendance (ATT) or ended the day (EOD) on a day. Kept 6 months.

| Column | Type | Null | Key / constraint |
|---|---|---|---|
| `id` | BIGINT | no | PK |
| `code` | VARCHAR | no | unique |
| `day` | DATE | no | unique |
| `kind` | VARCHAR | no | unique |
| `lat` | FLOAT | no |  |
| `lng` | FLOAT | no |  |
| `time` | VARCHAR | yes |  |
| `source` | VARCHAR | no |  |

Indexes: `ix_sales_location_day` (day)

### `sales_outlet`

Outlets seen in Call Variance reports: name, beat and fixed location (business data, no phone numbers).

| Column | Type | Null | Key / constraint |
|---|---|---|---|
| `outlet_id` | VARCHAR | no | PK |
| `name` | VARCHAR | no |  |
| `beat_id` | VARCHAR | yes |  |
| `beat_name` | VARCHAR | yes |  |
| `category` | VARCHAR | yes |  |
| `pincode` | VARCHAR | yes |  |
| `lat` | FLOAT | yes |  |
| `lng` | FLOAT | yes |  |
| `updated_at` | DATETIME | no |  |

### `sales_photo`

An attendance selfie's fingerprint (the photo itself is never stored) and its warning signs. Kept keep_months.

| Column | Type | Null | Key / constraint |
|---|---|---|---|
| `id` | BIGINT | no | PK |
| `url` | VARCHAR | no | unique |
| `kind` | VARCHAR | no |  |
| `code` | VARCHAR | no |  |
| `day` | DATE | no |  |
| `att_time` | VARCHAR | yes |  |
| `status` | VARCHAR | no |  |
| `error` | VARCHAR | yes |  |
| `tries` | INTEGER | no |  |
| `sha256` | VARCHAR | yes |  |
| `phash` | VARCHAR | yes |  |
| `width` | INTEGER | yes |  |
| `height` | INTEGER | yes |  |
| `size_kb` | INTEGER | yes |  |
| `faces` | INTEGER | yes |  |
| `brightness` | FLOAT | yes |  |
| `sharpness` | FLOAT | yes |  |
| `exif_time` | VARCHAR | yes |  |
| `flags` | VARCHAR | yes |  |
| `evidence` | TEXT | yes |  |
| `fetched_at` | DATETIME | yes |  |

Indexes: `ix_sales_photo_day_code` (day, code); `ix_sales_photo_status` (status); `ix_sales_photo_sha` (sha256)

### `sales_photo_pair`

A pair of selfies whose fingerprints look alike, confirmed (or not) by comparing image details (ORB keypoints +

| Column | Type | Null | Key / constraint |
|---|---|---|---|
| `id` | BIGINT | no | PK |
| `a_id` | BIGINT | no | unique |
| `b_id` | BIGINT | no | unique |
| `points` | INTEGER | yes |  |
| `checked_at` | DATETIME | no |  |

### `sales_call`

One outlet visit with its location (Call Variance report). Kept 6 months.

| Column | Type | Null | Key / constraint |
|---|---|---|---|
| `id` | BIGINT | no | PK |
| `upload_id` | INTEGER | no | FK → sales_day_upload.upload_id |
| `code` | VARCHAR | no |  |
| `day` | DATE | no |  |
| `seq` | INTEGER | no |  |
| `call_id` | VARCHAR | yes |  |
| `start` | VARCHAR | yes |  |
| `end` | VARCHAR | yes |  |
| `duration_s` | INTEGER | yes |  |
| `lat` | FLOAT | yes |  |
| `lng` | FLOAT | yes |  |
| `outlet_id` | VARCHAR | yes |  |
| `beat_id` | VARCHAR | yes |  |
| `distance_m` | FLOAT | yes |  |
| `productive` | BOOLEAN | no |  |

Indexes: `ix_sales_call_upload` (upload_id); `ix_sales_call_day_code` (day, code)

### `sales_employee_day`

One person's day: status, field-work times and the warning signs ("needs checking").

| Column | Type | Null | Key / constraint |
|---|---|---|---|
| `id` | BIGINT | no | PK |
| `upload_id` | INTEGER | no | FK → sales_day_upload.upload_id |
| `code` | VARCHAR | no |  |
| `name` | VARCHAR | no |  |
| `designation` | VARCHAR | yes |  |
| `zone` | VARCHAR | yes |  |
| `manager_name` | VARCHAR | yes |  |
| `zonal_name` | VARCHAR | yes |  |
| `hod_name` | VARCHAR | yes |  |
| `in_master` | BOOLEAN | no |  |
| `status` | VARCHAR | no |  |
| `bizom_status` | VARCHAR | yes |  |
| `leave_type` | VARCHAR | yes |  |
| `attendance_time` | VARCHAR | yes |  |
| `first_activity` | VARCHAR | yes |  |
| `last_activity` | VARCHAR | yes |  |
| `market_minutes` | INTEGER | yes |  |
| `km` | FLOAT | yes |  |
| `eod_time` | VARCHAR | yes |  |
| `attendance_variance_m` | FLOAT | yes |  |
| `photo` | BOOLEAN | yes |  |
| `calls` | INTEGER | yes |  |
| `productive_calls` | INTEGER | yes |  |
| `short_calls` | INTEGER | yes |  |
| `telephonic_calls` | INTEGER | yes |  |
| `beat_jump_calls` | INTEGER | yes |  |
| `far_calls` | INTEGER | yes |  |
| `max_call_distance_m` | FLOAT | yes |  |
| `fast_moves` | INTEGER | yes |  |
| `order_value` | FLOAT | yes |  |
| `flags` | VARCHAR | yes |  |
| `geo_flags` | VARCHAR | yes |  |
| `geo_evidence` | TEXT | yes |  |
| `photo_url` | VARCHAR | yes |  |
| `present_type` | VARCHAR | yes |  |

Indexes: `ix_sales_employee_day_code` (code); `ix_sales_employee_day_upload` (upload_id)

### `sales_mail_item`

One planned / sent Field Sales email (also the send log).

| Column | Type | Null | Key / constraint |
|---|---|---|---|
| `id` | INTEGER | no | PK |
| `upload_id` | INTEGER | no | FK → sales_day_upload.upload_id |
| `report_date` | DATE | no |  |
| `recipient_key` | VARCHAR | no |  |
| `recipient_name` | VARCHAR | no |  |
| `role` | VARCHAR | no |  |
| `to_addrs` | VARCHAR | yes |  |
| `cc_addrs` | VARCHAR | yes |  |
| `subject` | VARCHAR | no |  |
| `content` | TEXT | no |  |
| `counts` | TEXT | yes |  |
| `status` | VARCHAR | no |  |
| `note` | VARCHAR | yes |  |
| `attempts` | INTEGER | no |  |
| `outbox_file` | VARCHAR | yes |  |
| `sent_at` | DATETIME | yes |  |
| `approved_by` | VARCHAR | yes |  |
| `created_at` | DATETIME | no |  |

Indexes: `ix_sales_mail_item_date` (report_date)

## Users, roles and permissions

### `app_role`

| Column | Type | Null | Key / constraint |
|---|---|---|---|
| `role_id` | INTEGER | no | PK |
| `role_code` | VARCHAR | no | unique |
| `description` | VARCHAR | yes |  |

### `app_user`

| Column | Type | Null | Key / constraint |
|---|---|---|---|
| `user_id` | INTEGER | no | PK |
| `username` | VARCHAR | no | unique |
| `display_name` | VARCHAR | no |  |
| `email` | VARCHAR | yes |  |
| `password_hash` | VARCHAR | yes |  |
| `auth_provider` | VARCHAR | no |  |
| `is_active` | BOOLEAN | no |  |
| `failed_login_count` | INTEGER | no |  |
| `locked_until` | DATETIME | yes |  |
| `last_login_at` | DATETIME | yes |  |
| `must_change_password` | BOOLEAN | no |  |
| `session_version` | INTEGER | no |  |
| `password_changed_at` | DATETIME | yes |  |
| `created_at` | DATETIME | no |  |
| `updated_at` | DATETIME | no |  |
| `created_by` | VARCHAR | yes |  |

### `permission`

| Column | Type | Null | Key / constraint |
|---|---|---|---|
| `permission_id` | INTEGER | no | PK |
| `permission_code` | VARCHAR | no | unique |
| `description` | VARCHAR | yes |  |

### `role_permission`

| Column | Type | Null | Key / constraint |
|---|---|---|---|
| `role_id` | INTEGER | no | PK, FK → app_role.role_id |
| `permission_id` | INTEGER | no | PK, FK → permission.permission_id |

### `user_department_access`

Explicit department scope (e.g. for HODs). department_code will gain an FK to

| Column | Type | Null | Key / constraint |
|---|---|---|---|
| `user_id` | INTEGER | no | PK, FK → app_user.user_id |
| `department_code` | VARCHAR | no | PK |
| `granted_at` | DATETIME | no |  |
| `granted_by` | VARCHAR | yes |  |

### `user_role`

| Column | Type | Null | Key / constraint |
|---|---|---|---|
| `user_id` | INTEGER | no | PK, FK → app_user.user_id |
| `role_id` | INTEGER | no | PK, FK → app_role.role_id |
| `granted_at` | DATETIME | no |  |
| `granted_by` | VARCHAR | yes |  |

## Audit

### `user_activity_log`

| Column | Type | Null | Key / constraint |
|---|---|---|---|
| `activity_id` | BIGINT | no | PK |
| `occurred_at` | DATETIME | no |  |
| `user_id` | INTEGER | yes |  |
| `username` | VARCHAR | yes |  |
| `action` | VARCHAR | no |  |
| `outcome` | VARCHAR | no |  |
| `detail` | TEXT | yes |  |

Indexes: `ix_user_activity_log_occurred_at` (occurred_at); `ix_user_activity_log_user_id` (user_id)
