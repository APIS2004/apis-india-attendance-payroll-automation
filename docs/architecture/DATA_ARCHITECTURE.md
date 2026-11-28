# Data Architecture — central workforce data (Module 3)

Reflects the implementation of phase P2 (`feature/m3-data-platform`). Decisions referenced: D1, D4 in
`PLATFORM_ASSESSMENT_AND_PLAN.md`.

## 1. Sources and ownership

| Data | Owner (authoritative) | Table | Why |
|---|---|---|---|
| Employee identity & organisation: code, names, category, department, designation, grade, location, city, state, cost centre, HOD **name**, status, joining / confirmation / resignation / last working dates, work email | **Pocket HRMS** Employee Master API | `pocket_employee` | D1 |
| Routing for Module 1: team-lead email (Sub split ID), HOD email, also-to, reporting manager, routing issue | HR routing workbook (local overlay) | `employee` | Not available in Pocket HRMS (verified: fields not configured) |
| Routing for Module 2: manager / ASM / zonal / HOD names and emails, holiday state | HR field-sales staff list (local overlay) | `sales_employee` | Not available in Pocket HRMS |
| Punches and hours | Pocket HRMS Attendance API | `pocket_attendance` | Reference only: no shift / leave / permission / verdict in the API |
| Module 1 attendance results (statuses, late, leave, permission, on duty) | Pocket HRMS **file** exports processed by Module 1 rules | `employee_day` | D2: rules need shift, leave and permission data the API lacks |
| Module 2 attendance results | Bizom 20447 / 4218 / 6472 processed by Module 2 rules | `sales_employee_day` | Bizom is the operational source for field sales |

Employee identifier everywhere: Pocket HRMS `Code`, trimmed and upper-cased (`workforce.norm_code`).

## 2. The workforce service (`workforce/`)

Read-only functions every module uses for employee data:

| Function | Returns |
|---|---|
| `person(session, code)` | one `Person` — from Pocket HRMS; a local master only for codes Pocket HRMS does not know (`source` says which) |
| `people(session, category=, active=, include_local_only=)` | everyone, filterable by Pocket HRMS category and active state |
| `routing(session, code)` | `Routing` with the M1 and/or M2 overlay data |
| `classification(session)` | headcount by Pocket HRMS category (Head Office, Plant, Sales, AONE, …) — no hard-coded rules |
| `punches(session, code, start, end)` | Pocket HRMS punches (no verdicts) |
| `conflicts(session)` | NAME / DEPARTMENT / STATUS differences, NOT_IN_POCKET, MISSING_FROM_POCKET, DUPLICATE_CODE — for HR to resolve |

Status in phase P2: available and tested; **Modules 1 and 2 do not call it yet** (phases P5 / P6), so their results are
unchanged.

## 3. Synchronisation (D4)

```
Task Scheduler "APIS Pocket HRMS Sync" (every 15 min)  ─┐
HR "Sync now" (POST /api/v1/staff/sync*)               ─┼─ one cross-process lock "pocket_sync" (storage/locks)
                                                         │
main.py pocket-sync → integrations/pockethrms/autosync.run_scheduled
   ├─ employee master: when the last successful one is ≥ 55 min old (or --employees)
   └─ attendance (yesterday + today): 07:00–22:00 IST (or --attendance)
```

- The sync no longer runs inside the web application.
- **History**: every new / changed / missing / returned employee and every changed punch day is written to
  `pocket_change` as `{field: [old, new]}`; nothing a sync overwrites is lost.
- **No churn**: unchanged rows are not written.
- **Missing employees** get `missing_since` (never deleted). A response with fewer than half of the known employees (once
  ≥ 20 are known) is treated as partial: nobody is marked missing and the run carries a warning.
- **Duplicate codes** (e.g. `SL00157` / `sl00157`) are kept as one record (deterministic choice) **and listed** in the run's
  `details` and in `workforce.conflicts()` for HR.
- **Run log** (`pocket_sync_run`) keeps 30 days; `details` holds duplicate codes, counts and warnings (codes only).
- **Alerts**: `main.py monitor` reports stale data (master > 3 h, attendance > 1 h during 08:00–22:00), a rejected token or a
  partial response; `--alert` emails HR-IT.

## 4. Migration

`0021_pocket_hrms_history.py` — additive: table `pocket_change`, columns `pocket_employee.missing_since`,
`pocket_sync_run.details`.
