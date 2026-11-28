# Testing report — APIS HR Command Centre (release R1, phases P1–P8)

Date: 2026-11-28. Code: branch `feature/p7-quality-security` (contains the whole stack). All runs on **synthetic data**;
no production system, data, Pocket HRMS account or mailbox was used. Real-data validation is listed in §6.

## 1. Automated suites (final run)

| Suite | Command | Result |
|---|---|---|
| Backend unit, security, integration | `python -m pytest tests -p no:cacheprovider` (Linux) | **315 passed, 1 failed** — `test_cli_backup_and_restore` relies on Windows file locking; it fails on Linux on `main` too and passes on the Windows CI runner |
| Frontend type check | `npm run typecheck` | clean |
| Frontend unit / component | `npx vitest run` | **38 passed** (8 files) |
| Frontend production build | `npx vite build` | OK |
| Python static analysis | `bandit -r … -ll` | 0 medium / high issues |
| Python dependencies | `pip-audit -r requirements.txt --strict` | no known vulnerabilities |
| npm dependencies | `npm audit --audit-level=high` | 0 vulnerabilities |
| GitHub CI (Windows backend, frontend, security incl. gitleaks, smoke) | on the stacked PRs into `develop` | green on the data-platform and Command Centre PRs; stacked PRs run CI when retargeted to `develop` |

## 2. Coverage of the brief's test areas (§14)

| Area | Where |
|---|---|
| 14.1 Regression of Modules 1 and 2 (processing, Excel, HTML, emails, preview, history, reprocess) | `test_daily.py`, `test_jobs.py`, `test_mail.py`, `test_reports.py`, `test_sales*.py`; **golden tests**: Module 1 outputs identical with and without Pocket HRMS (`test_m1_reconcile.py`), Module 2 counts and emails unchanged by matching (`test_sales_p5.py`) |
| 14.2 Pocket HRMS: valid / invalid auth, timeout, network, invalid JSON, empty, partial, unexpected schema, duplicates, large response, date filter | `test_pockethrms_client.py`, `test_staff_management.py`, `test_workforce_platform.py`; 77,500-record response in `tools/perf_check.py` |
| 14.3 Bizom: three reports, one missing, wrong format, wrong columns, empty, duplicate file, duplicate records, unmatched, invalid date, re-upload, failure | `test_sales.py`, `test_sales_p5.py`, `test_p7_fixes.py` (inspection), `test_p7_gaps.py` (file check) |
| 14.4 Auth: login, logout, invalid credentials, password change, unauthorised API, roles, session expiry, bootstrap | `test_authentication.py`, `test_authorization.py`, `test_user_management.py`, `test_sales_audit.py`, UAT journeys 1, 2, 16, 17 |
| 14.5 UI: navigation, search, filters, sorting, pagination, drill-downs, forms, modals, exports, error / empty states, responsive | `App.test.tsx`, page tests, UAT journeys 3–18 |
| 14.6 Performance | `docs/quality/PERFORMANCE.md` |

## 3. UAT — end-to-end in a real browser (Chromium, Playwright)

Kit: `tools/uat/` (synthetic loader + walkthrough). Environment: sign-in mode, bootstrap `root`/`root`, production UI build,
three Head Office days, one complete and one incomplete Bizom day, Pocket HRMS loaded through the real sync code with a
mock API. **18 / 18 journeys passed**; no 5xx answer from the server. Browser console showed only the expected 401 / 403
answers of the access checks below.

| # | Journey | Result | Evidence |
|---|---|---|---|
| 1 | Wrong password refused | PASS | message shown, no detail |
| 2 | Bootstrap root/root must change password; APIs blocked until then | PASS | 403 before, 200 after |
| 3 | Command Centre loads with real numbers, location and manager panels | PASS | |
| 4 | KPI tile and data check open exactly the people behind the number | PASS | Missing punch 2 = 2 rows; Status differs 3 = 3 rows |
| 5 | Every menu page opens (33 pages, Administrator) | PASS | screenshots |
| 6 | Top-bar employee search | PASS | 1 result |
| 7 | Head Office insights show the Pocket HRMS check | PASS | punch difference listed |
| 8 | Bizom "Check files": missing report warned, complete set OK, nothing saved | PASS | |
| 9 | Bizom complete day processed; Pocket HRMS match panel | PASS | |
| 10 | Incomplete Bizom day flagged, no emails | PASS | 0 emails |
| 11 | Email preview without sending | PASS | 12 planned, preview 200 |
| 12 | Excel / CSV exports (attendance report, sync, data quality, day, reconciliation) | PASS | all 200 with the right type |
| 13 | Payroll shows no salary figures | PASS | pending configuration |
| 14 | Administrator creates a Management / HOD user | PASS | |
| 15 | Audit log records sign-ins, Module 2 changes, user changes | PASS | |
| 16 | Sign-out revokes the session | PASS | 401 after |
| 17 | Management / HOD user is read-only | PASS | no admin / upload pages; settings, audit, users, upload 403 |
| 18 | Phone layout (390 px) | PASS | no horizontal overflow |

Three first-run failures were defects in the UAT script itself (wrong search term for the synthetic codes, a click on a
heading instead of a button, a too-broad locator); each was fixed in the script and the whole run repeated from a clean
database. No application defect was found by the UAT.

## 4. Defects found and fixed during P7–P8

| ID | Defect | Fix |
|---|---|---|
| NEW-01 | CSV exports could hand Excel a formula | `core/safecsv.py`, browser export too |
| CQ-01 / 04 | email outcome could be rolled back after Gmail accepted it; retry could double-send | commit per email; no automatic retry when it may have been delivered |
| CQ-03 | cleanup left superseded rows and a file path; recalculate then failed with 500 | fixed; clear 409 |
| CQ-13 | scheduled month-end could re-run | guard |
| SEC-05 / 06 / 04 | Module 2 not audited; Bizom xlsx not inspected; settings readable by viewers | fixed |
| P7c | 38 MB staff attendance response | capped list |

## 5. Not executed

UAT on the APIS staging server (ACCESS REQUIRED: run `tools/uat/` there) · real Pocket HRMS / Bizom data · live Gmail
delivery (must not be tested with real recipients) · IIS / TLS · Windows Task Scheduler registration.

## 6. Must be validated with real data after release (NEEDS VALIDATION)

Bizom column layouts of current exports (use "Check files") · Pocket HRMS category value for field sales ("Sales") ·
code formats (Bizom vs Pocket HRMS) · how often file punches differ from the API · first scheduled Pocket HRMS sync runs
on the server.

## 7. Phase P9 (analytics and usability) — 2026-11-28

| Check | Result |
|---|---|
| Backend `pytest tests` | 323 passed, 1 failed (the Windows-only backup / restore test) |
| Frontend `vitest` | 42 passed; typecheck and production build OK |
| New tests | `test_analytics_forecast.py` (method, range, withheld forecast, skipped weekdays), `test_analytics.py` (API on 5 weeks of real Module 1 processing, sales, workforce), `AnalyticsPage.test.tsx` (tiles and change wording, keyboard tooltip, table view, scope, heat-map drill-down, withheld projection, workforce) |
| UAT walkthrough (`tools/uat/`) | 18 / 18 passed after the change (journey 6 now uses Quick search) |
| Responsive audit | every menu page (34) at 390 px and 768 px: no horizontal page overflow |
| Defect found by the UAT and fixed | Quick search offered inactive employees but the Staff directory opened filtered to active ones (empty list); it now opens with all statuses |

## 8. Phase P10 (final UI polish) — 2026-11-28

| Check | Result |
|---|---|
| Page audit, 34 pages × desktop / phone (`tools/uat/page_audit.js`) | axe WCAG 2.1 AA violations 297 → **0**; console / API errors 0; overflow 0; broken text 0 |
| Frontend `vitest` | 44 passed (2 new: filter panel, notice body); typecheck and build OK |
| Backend `pytest tests` | 323 passed, 1 failed (the Windows-only backup / restore test) — no backend change in P10 |
| UAT walkthrough | 18 / 18 passed |

Details: `docs/audit/P10_UI_AUDIT.md`.
