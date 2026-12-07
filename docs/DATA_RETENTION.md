# Data retention matrix (verified against the code, 2026-11-28)

Written in answer to the review finding "six-month / twelve-month retention contradiction". The cause was two screens
quoting a fixed "6 months" while the setting (`keep_months`, Sales settings) had been raised to **12** on 22-Nov-2026.
Both screens now read the configured value (`GET /api/v1/sales/retention`); nothing else quotes a number.

**What still needs APIS:** HR / legal approval of the periods below (they are the current settings, not an approved policy).

## Module 2 — field sales (Bizom)

| Data | Why | Where | Who can see | Kept | How it is deleted |
|---|---|---|---|---|---|
| Attendance and day-end locations (lat / lng) | location checks, usual start point | `sales_location` | HR, HODs (own team) | `keep_months` (12) | `sales.geo.purge`, run after every Bizom upload |
| Call points (time, distance, lat / lng) | outlet-visit checks, day map | `sales_call` | as above | `keep_months` | same purge |
| Attendance selfie **links** (URL on Bizom's server) | selfie checks | `sales_employee_day.photo_url` | as above | `keep_months` | same purge sets the link to empty |
| Selfie **fingerprints** and image checks (hash, size, faces, brightness, camera time) | "same photo" / quality checks | `sales_photo`, `sales_photo_pair` | as above | `keep_months` | same purge (pairs removed with their photos since this fix) |
| Phone **device code** — a keyed hash of the IMEI (device identifier), not reversible | "same phone as another person" | `sales_device` | as above | `keep_months` | same purge |
| Per-person day status, warning signs, risk score, reviews | attendance reports, review history | `sales_employee_day`, `sales_day_score`, `sales_case` | HR / HODs | kept (attendance history) | not deleted automatically |
| Outlet register (outlet name, beat, fixed outlet location) | day map | `sales_outlet` | HR | kept (business data, no personal data) | — |
| **Never stored** | | | | | |
| Phone numbers (`Phone No`), outlet mobile numbers | not read by the parser | — | — | — | — |
| Raw IMEI | only its keyed hash | — | — | — | — |
| Pocket HRMS Get Attendance: check-in / check-out location, latitude, longitude, device id, leave balance, free-text remarks | not read into the database (P11) | — | — | — | — |
| Selfie images | only links + fingerprints | — | — | — | — |
| Uploaded Bizom files | read in memory; only the file **name** is stored. Inbox files are deleted after a complete day | — | — | — | — |

## Pocket HRMS salary and reports (P12)

| Data | Kept | Who sees it | Deletion |
|---|---|---|---|
| Latest processed salary: net, gross and total deductions per employee and fetch month (`pocket_salary`) | Until HR decides a period; **needs HR approval** | VIEW_PAYROLL only (Admin by default). Every view and refresh is audited. | Not deleted automatically. |
| Timesheets, projects, clients, expense claims | **Not stored.** Fetched live on each request. | Timesheets: VIEW_INSIGHTS. Expenses: VIEW_PAYROLL. | — |
| Bank account, PAN, address, mobile, payslips, self-service passwords | **Never fetched.** The client refuses these endpoints. | — | — |

## Attendance data: rolling 90-day window (all three sources)

Decided on 2026-12-07: PostgreSQL holds attendance data from **01-Dec-2026** on (the cutover loaded nothing older), and
from then on only the last **90 days**. Every night the day that falls out of the window is archived, then removed, by
the application itself. The first day to go is 01-Dec-2026: archived on the night of 01-Mar-2027 and removed on the
night of 02-Mar-2027.

| Setting (`config/settings.yaml`, `jobs`) | Value | Meaning |
|---|---|---|
| `attendance_keep_days` | 90 | today and the 89 days before it are kept |
| `attendance_keep_from` | 2026-12-01 | nothing before this day is kept |
| `attendance_retention_auto` | true | the 23:30 backup task runs the removal after every successful backup. `ATTENDANCE_RETENTION_AUTO=false` in `.env` stops it |

What is covered (a row belongs to the day of its attendance date):

| Source | Tables |
|---|---|
| Module 1 (biometric upload) | `employee_day` (by upload day), `permission_entry`, `permission_day_status` |
| Pocket HRMS | `pocket_attendance` (punches), `pocket_day_status` |
| Field Sales (Bizom) | `sales_employee_day`, `sales_call`, `sales_location`, `sales_device`, `sales_case`, `sales_day_score`, `sales_history_day`, `sales_photo`, `sales_photo_pair` |
| Raw source versions | `ingest.raw_record` of the above sources, once no older day is left |

Kept: upload records (`day_upload`, `sales_day_upload`), month-end summaries, mail logs, employees, the audit log.

How a day is removed (`daily/retention.py`):

1. **Archive.** Every row of the day is written to a zip (one JSONL file per table plus a manifest) under
   `storage/archive/attendance/`, read back and checked; the zip's SHA-256 and row counts go into a job record (`ATT_ARCHIVE`).
2. **Wait for a backup.** Nothing is deleted until a database backup has finished after the archive. The task backs up
   first and runs retention after, so a day is archived one night and removed the next: at most 92 days are stored.
3. **Delete.** Only if the row counts are unchanged and the zip still has the recorded SHA-256; otherwise the day is
   archived again. The deletion is recorded as `ATT_DELETE`. Stored upload files of that day are removed with it.

The zips stay in `storage/archive/attendance/` (a few MB a day); they are the way to look up a removed day.

Commands:

- `python main.py attendance-retention` shows the plan (each older day, its row count and what would happen) and changes nothing.
- `python main.py attendance-retention --confirm` archives and deletes as above.
- `python main.py attendance-retention --auto` is what `deploy/scripts/backup_database.ps1` runs after every successful
  backup; it does nothing while `attendance_retention_auto` is `false`.

The Bizom location purge (`sales.keep_months`, 12) still runs, but the 90-day window removes those rows sooner.
`jobs.keep_months` now only guards the Module 1 month-end cleanup (`main.py cleanup`). Tests: `tests/integration/test_retention.py`.

## Other modules

| Data | Kept | Deletion |
|---|---|---|
| Module 1 daily rows (`employee_day`) and stored upload files | 90 days, see the attendance section above; the month-end Excel archive is unchanged | guarded cleanup (`main.py cleanup --month … --confirm`) after the archive and a backup exist |
| Module 1 month-end summary and archive | kept | — |
| Page-use counts (`page_view_daily`: day, page, role, number of opens - **no user id or name**) | kept; about 120 small rows a day at most | not deleted automatically; Administrators see the totals under Administration › Page use |
| HR Assistant usage (audit `AI_CHAT`: user, provider, model, usage counts, masked counts - **no question or answer text**); conversations themselves are not stored, only kept in the open browser tab | as the audit log | not deleted automatically (see `docs/modules/HR_ASSISTANT.md`) |
| Raw source versions (`ingest.raw_record`: each distinct version of a Pocket HRMS answer, and the parsed rows of each upload) | Pocket HRMS sources: 395 days after a version was last seen (decision D5); uploaded files: as long as their day | `python main.py ingest-prune` (schedule it with the nightly tasks) |
| Ingest batch log (`ingest.ingest_batch`: source, times, counts, file name and SHA-256, never file contents) | as the audit log | not deleted automatically |
| Data-quality issues (`ingest.dq_issue`) | open until resolved; closed ones kept as history | not deleted automatically |
| Row history (`audit.row_change`: old and new values of master and hand-typed tables, secrets masked) | as the audit log | not deleted automatically |
| APISIQ answer cache (`ai.answer_cache`: answer text of single data questions, no question text) | `ai.answer_cache_minutes` (default 15) | expired entries removed on the next store |
| APISIQ "Wrong answer" reports (`ai.ai_feedback`: the masked question and the user's note, never the answer) (D9) | until reviewed; confirmed ones become evaluation cases | by an administrator |
| APISIQ shadow comparisons (`ai.shadow_result`: figures, tools, timings and a hash of the question) | for the gate window | not deleted automatically |
| Request timings (`ops.latency_daily`: per route and day, no user or parameters) | indefinitely (small) | - |
| Pocket HRMS employees and punches | kept (`missing_since` instead of deleting) | — |
| Pocket HRMS change history (`pocket_change`) | kept | — |
| Pocket HRMS sync run log | 30 days | `prune_run_log` after each sync |
| Database backups | 30 days (`backup_keep_days`) | backup job prunes older copies |
| Audit log | kept | — |

## Important consequence

A database backup is a copy of everything at that moment, so location / device / selfie data can survive in a backup for
up to **30 days after** it was purged from the live database. If APIS's policy needs a hard limit, set
`keep_months` 1 month shorter than the limit or shorten `backup_keep_days`.

## Verification

`tests/integration/test_sales_geo.py` (purge of locations, calls, device codes, links), `tests/integration/test_review_findings.py`
(retention value everywhere; photo pairs purged with their photos).
