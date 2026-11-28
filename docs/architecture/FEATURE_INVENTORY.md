# Feature inventory — APIS HR Command Centre (phases P3–P9, 2026-11-28)

Status words: **WORKING** (implemented and covered by automated tests on synthetic data), **NEEDS VALIDATION** (works in
tests; must still be checked with real APIS data on the server), **PARTIALLY WORKING**, **NOT IMPLEMENTED**, **OUT OF SCOPE**.
No production data was available to this environment, so nothing is marked as validated against real data.

## Mandatory user journeys

| # | Journey | Status | Evidence / note |
|---|---|---|---|
| 1 | User login | WORKING | `tests/security/test_authentication.py`, `test_user_management.py`, frontend sign-in test |
| 2 | Command Centre loads | WORKING | `tests/integration/test_command_centre.py`, frontend tests |
| 3 | Employee search | WORKING | Staff directory (Module 3) search + code search, `StaffManagementPage.test.tsx`, `test_staff_management.py` |
| 4 | Employee profile | WORKING | Module 3 profile, `test_staff_management.py` |
| 5 | Attendance filtering | WORKING / NEEDS VALIDATION | Command Centre drill-down by status, flag, HOD; Module 3 attendance overview by date |
| 6 | HOD-wise reporting | WORKING | Module 1 HOD scopes, Excel and emails (existing tests); Command Centre HOD-wise attendance and workforce |
| 7 | Bizom 20447 upload | WORKING / NEEDS VALIDATION | named upload box, `test_sales.py`; column mapping to be re-checked with real files |
| 8 | Bizom 4218 upload | WORKING / NEEDS VALIDATION | as above |
| 9 | Bizom 6472 upload | WORKING / NEEDS VALIDATION | as above |
| 10 | Three-file validation | WORKING / NEEDS VALIDATION | a wrong file in a box is refused; decision D3: a day with fewer than three reports is saved as incomplete and prepares no emails (`test_sales_p5.py`, `docs/bizom/P5_COMPLETENESS_AND_POCKET_MATCHING.md`) |
| 11 | Sales employee matching to Pocket HRMS | WORKING / NEEDS VALIDATION | by employee code against Pocket HRMS (active, category Sales); every non-match kept in an exception queue (day page, CSV, Command Centre); counts and emails unchanged (golden test). Code formats to be checked with real data |
| 12 | Daily attendance processing | WORKING | `test_daily.py`, `test_jobs.py` |
| 13 | Monthly report generation | WORKING | `test_jobs.py` |
| 14 | Email preview | WORKING | `test_mail.py`, frontend approve-emails test |
| 15 | Automatic data synchronisation | WORKING / NEEDS VALIDATION | `test_workforce_platform.py`; the scheduled task must be registered on the server (`register_pocket_sync.ps1`) |
| 16 | Manual synchronisation | WORKING | Sync centre "Sync now" (shared lock, 409 when busy), frontend + backend tests |
| 17 | Logout | WORKING | logout now also revokes the token on the server (`test_user_management.py`) |
| 18 | Unauthorized access prevention | WORKING | 401 / 403 tests for every new endpoint; forced password change blocks all other APIs |
| — | Module 4 future-ready state | WORKING | navigation, pending-configuration page, live data-readiness checks; no payroll figures |

## Other capabilities in the brief

| Capability | Status | Note |
|---|---|---|
| Unified shell, 9-section navigation (Administration separate from Settings), breadcrumbs, brand | WORKING | one sidebar for all modules; every existing URL kept |
| Design system clean-up | WORKING | no gradients / glass / decorative animation; shared component styles |
| Data Synchronisation Centre | WORKING | per-API status, last / next sync, counts, duration, last error, history |
| Bootstrap `root` account with forced password change | WORKING | `APP_BOOTSTRAP_PASSWORD` in `.env`; policy enforced on the new password |
| Sign-in rate limiting | WORKING | 10 failures / 10 min per client, plus per-account lockout |
| User management (2–3 users) | WORKING | create, activate / deactivate, role, reset password, end sessions, last sign-in |
| Workforce analytics (department / location / HOD / category / status) | WORKING | Command Centre, from Pocket HRMS |
| Monthly attendance trend | WORKING | Head Office trend on the Command Centre; month-end reports in Module 1 |
| HR attention list with source, rule, date and drill-down | WORKING | `command_centre/service.py: attention()` |
| Data-quality checks (Pocket HRMS vs local masters) | WORKING | `workforce.conflicts()` |
| HOD / Management data scoping (see only own department) | NOT IMPLEMENTED | the Management role currently sees all data read-only; needs a decision on how users map to HODs |
| Global employee search in the top bar | WORKING | P9: folded into Quick search (Ctrl+K) |
| Notification centre | NOT IMPLEMENTED | the HR attention list plays this role |
| Audit log page (Administration) | WORKING | P7b, `GET /api/v1/admin/audit` (Administrators); Module 2 changes now audited (SEC-05) |
| Data-synchronisation and data-quality reports, Excel | WORKING | P7b, Reports → Data sync & quality (`test_p7_gaps.py`) |
| Location-wise attendance, reporting-manager summary | WORKING / NEEDS VALIDATION | P7b, Command Centre; location from Pocket HRMS, manager from the routing master; drill-down to people |
| Bizom file check before processing | WORKING / NEEDS VALIDATION | P7b, "Check files": report, date, rows, people, missing reports; saves nothing, no personal data |
| Analytics & forecast (trends, period comparison, weekday, HOD heat-map, workforce movement, labelled projection with backtest) | WORKING / NEEDS VALIDATION | P9, `docs/analytics/ANALYTICS_AND_FORECAST.md`; projection quality to be judged on real history |
| Quick search (Ctrl+K) for pages and employees | WORKING | P9, `p7.test.tsx`, UAT journey 6 |
| Command Centre change vs previous day | WORKING | P9 |
| Responsive layout (390 / 768 px) | WORKING | P9 audit: no horizontal overflow on 34 pages |
| Performance at 2,500 employees × 31 days | MEASURED | P7c, `tools/perf_check.py`, `docs/quality/PERFORMANCE.md` |
| Module 1 on the workforce service | WORKING / NEEDS VALIDATION | phase P6: each day checked against Pocket HRMS (identity + punches), Insights card, CSV, Command Centre item; counting unchanged (D2, golden test) — `docs/modules/MODULE_1_ON_MODULE_3.md` |
| CDC / incremental sync | OUT OF SCOPE (not supported) | see `docs/pocket-hrms-integration/CDC_INVESTIGATION.md`; 15-minute fallback in place |
| Payroll processing | OUT OF SCOPE | until APIS approves rules and data |
