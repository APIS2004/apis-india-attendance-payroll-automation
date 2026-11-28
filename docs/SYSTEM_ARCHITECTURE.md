# System architecture — APIS HR Command Centre

Workforce Intelligence | Attendance Operations | HR Analytics. Internal application for 2–3 HR users at APIS India Limited.
Detail: `docs/repository-intelligence/SYSTEM_ARCHITECTURE.md` (original audit), `docs/architecture/DATA_ARCHITECTURE.md`.

## 1. Shape

One Windows server, one process, one SQLite database. No microservices, no message broker, no second database.

```
Browser (React SPA, one shell, 9 menu sections)
   │  HTTPS (IIS reverse proxy)            cookie session + CSRF header
   ▼
FastAPI app  (api/)  ── security middleware: Host check, CSRF, audit of Module 2 changes, security headers
   ├─ Module 1  daily/          Attendance Automation (Pocket HRMS file exports → statuses → reports → emails)
   ├─ Module 2  sales/          Sales Attendance (Bizom reports 20447 / 4218 / 6472 → statuses → emails)
   ├─ Module 3  workforce/ + integrations/pockethrms/   central employee & attendance data (Pocket HRMS API)
   ├─ Module 4  (frontend only) Payroll — pending configuration, no calculations
   ├─ command_centre/           KPIs, HR attention, data health, drill-downs (stored data only)
   ├─ api/routers/admin.py, data_reports.py   audit log, sync and data-quality reports
   └─ security/  monitoring/  core/
   ▼
SQLite (WAL)  data\database\attendance.db  — 35 tables (docs/DATABASE_SCHEMA.md)

Windows Task Scheduler (separate processes, cross-process file locks)
   main.py pocket-sync (15 min) · run-daily · sales-run-daily · monthly · sales-monthly · backup · monitor · GitHub auto-sync
```

## 2. Module boundaries

| Module | Owns | Reads from shared services | Never |
|---|---|---|---|
| M1 | `day_upload`, `employee_day`, `employee` (routing overlay), `mail_*`, `job_run`, `monthly_summary` | `workforce` (identity check, P6) | takes statuses or emails from Pocket HRMS (D2) |
| M2 | `sales_*` tables, `sales_employee` (routing overlay) | `workforce` (employee matching, P5) | drops an unmatched person |
| M3 | `pocket_employee`, `pocket_attendance`, `pocket_change`, `pocket_sync_run` | Pocket HRMS API (GET only) | writes to Pocket HRMS |
| Command Centre | nothing (read-only) | all of the above | shows a number that is not stored |

Modules 1 and 2 use Module 3 through the backend service `workforce/` (`person`, `people`, `routing`, `classification`,
`punches`, `conflicts`), never through Module 3's frontend. No circular imports: `workforce` imports models only.

## 3. Identity

Employee code, trimmed and upper-cased, in every module (`workforce.norm_code`). Pocket HRMS is authoritative (decision
D1). The two local masters keep only what Pocket HRMS does not have (team-lead / HOD / manager emails, Sub split ID,
routing issues, field-sales zonal chain); every difference with Pocket HRMS is listed for HR, none is resolved silently.

## 4. Decisions (approved)

D1 Pocket HRMS identity + routing overlays · D2 Module 1 keeps file uploads, API used for reconciliation · D3 a Bizom day
with fewer than three reports is saved as incomplete and prepares no emails · D4 sync by scheduled job (attendance every
15 min 07:00–22:00 IST, master hourly) · D5–D7 defaults. Record: `docs/architecture/PLATFORM_ASSESSMENT_AND_PLAN.md`.

## 5. Frontend

React 19 + Vite + TypeScript. One `Layout` (sidebar, breadcrumb, employee search, user chip). Menu is server-driven
(`api/navigation.py`) and filtered by permission: Overview · Attendance Automation · Sales Attendance · Staff & Attendance ·
Payroll · Data Synchronisation · Reports · Administration · Settings. Shared components in `frontend/src/components/ui.tsx`.
