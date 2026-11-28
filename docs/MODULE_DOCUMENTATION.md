# Module documentation

Status words as in `docs/architecture/FEATURE_INVENTORY.md` (the full, per-capability list).

## Overview — Command Centre (`/command-centre`)
KPIs for workforce (Pocket HRMS), Head Office attendance (latest Module 1 day), sales (latest Bizom day) and system health;
HR attention list (each item: source, rule, date, link); data health; workforce by department / location / HOD; HOD-wise,
location-wise and reporting-manager attendance; trend. Every number opens the people behind it
(`/api/v1/command-centre/{attendance,workforce,conflicts}`). Code: `command_centre/service.py`.

## Module 1 — Attendance Automation (Head Office / non-sales)
1. Upload the Pocket HRMS **Attendance Summary** (+ **Permission Report**, **On Duty Report**) — or drop them in the inbox.
2. Each employee is classified with the rules in Settings (present, late, left early, missing punch, half day, leave,
   on duty, WFH, absent, week off, holiday, not tracked). Rules are APIS's existing rules; unchanged by this programme.
3. Insights per category / HOD, Excel and HTML dashboard; **Check against Pocket HRMS** card (identity + punches, P6).
4. Emails planned per team lead / HOD / management from the routing master; preview; approve; send (test mode by
   default). Email log, month-end reports, guarded cleanup, reprocess (`recalculate`).
Docs: `docs/modules/MODULE_1_ON_MODULE_3.md`, README "Who gets what".

## Module 2 — Sales Attendance (Bizom)
1. Upload centre: three boxes — **20447** Attendance, **4218** Attendance & EOD, **6472** Call Variance. "Check files"
   shows report, date, rows, people and what is missing before anything is saved. A file in the wrong box is refused.
2. A day with all three reports is complete; with fewer it is saved as **incomplete** and prepares no emails (D3).
3. Each person: status, warning signs with evidence ("for checking, not proof"), location and selfie checks.
4. Every person matched to Pocket HRMS by code; non-matches kept as an exception queue (day page, CSV, Command Centre).
5. Emails per manager / zonal / HOD / Director / HR; approve; send; month-end.
Docs: `docs/BIZOM_REPORT_MAPPING.md`, `docs/bizom/P5_COMPLETENESS_AND_POCKET_MATCHING.md`.

## Module 3 — Staff & Attendance Management
Staff directory (search, filters, sort, paging; department / location / HOD / category / status), employee profile with
change history and punches, daily attendance overview. Data from the Pocket HRMS API only (GET); local routing data is
shown separately with its source. Docs: `docs/POCKET_HRMS_API_INTEGRATION.md`, `docs/DATA_SYNCHRONIZATION.md`.

## Module 4 — Payroll Management
**Pending configuration.** A page with a live data-readiness check (identity, joining / leaving dates, attendance days).
No salary, allowances, PF, ESI, TDS, deductions, payslips or bank files are calculated or shown. Payroll processing starts
only after APIS provides approved salary structures, payroll inputs and statutory / business rules.

## Data Synchronisation — Sync Centre (`/sync-centre`)
Per API: status, last success, last attempt, next run, received / inserted / updated / unchanged / rejected, duration, last
error, history; "Sync now" for authorised users (shares the scheduled job's lock).

## Reports & Analytics
**Analytics & forecast** (`/analytics`, P9): trends, comparison with the previous period, weekday patterns, HOD heat-map, workforce movement and a labelled projection with its backtest error — `docs/analytics/ANALYTICS_AND_FORECAST.md`.
Head Office attendance report (any range; HOD / department / team / manager / category / status), employee report, sales
attendance and employee reports, email logs, **Data sync & quality** (sync report and every open data-quality item; Excel).

## Administration
Users (create, activate / deactivate, role, reset password, end sessions, last sign-in), **Audit log**, Database viewer.

## Settings
Head Office settings (rules, recipients, email) and Sales settings (rules, recipients, email). Administrators only.
