# Pocket HRMS API integration

Detailed evidence and field maps: `docs/pocket-hrms-integration/` — `API_INTEGRATION.md`, `EMPLOYEE_MASTER_MAPPING.md`,
`ATTENDANCE_FIELD_MAPPING.md`, `API_TEST_RESULTS.md`, `CDC_INVESTIGATION.md`.

## Endpoints (GET only — the application never writes to Pocket HRMS)

| API | URL | Parameters used (verified) |
|---|---|---|
| Employee Master | `https://api.pockethrms.com/api/EmployeeMaster/GetEmployeeMasterfiltered` | none required; `EmployeeFields` exists (unknown tokens → 400) |
| Attendance | `https://api.pockethrms.com/api/EmployeeMaster/GetAttendanceAPI` | `FromDate=YYYY-MM-DD`, `ToDate=YYYY-MM-DD` |

### Added in phase P11 (from the vendor's "Pocket HRMS Attendance APIs - Reference", 25-Nov-2026)

| API | URL | Used for | Status |
|---|---|---|---|
| Get Attendance (day status) | `…/GetAttendance` | `FromDate`, `ToDate` (≤ 30 days per call; longer ranges are split), optional `Employeecode`. Status, planned shift, punches, reporting manager, the day's leave / OD / WFH application | **synced** every 15 min with the punches (`pocket_day_status`); compared with Module 1 in the day check |
| Get Holidays | `…/GetHolidays` | `year`, optional `location` | **synced** once a day (`pocket_holiday`); shown next to HR's holiday list |
| Get Punch Status | `…/GetPunchStatus` | `Employeecode` (required) → true / false | **live** on the employee profile when HR clicks "Check live"; not stored |
| Get Leave Data | `…/GetLeaveData` | leave balances | probe only (not needed for attendance) |
| Get Holidays (simple) | `…/GetHolidayAPI` | current financial year | probe only (Get Holidays covers it) |
| Get Employee Data | `…/GetEmployeeMasterSP` | `EmployeeFields`, `Take`/`OffSet` paging, `ModifiedDate` ("changed since"), `ShiftList` | probe only: a possible incremental master sync later; the current full sync stays (it is what detects employees no longer returned) |
| Get Employee Config | `…/GetEmployeeConfig` | the company's employee field names | probe only |

### Vendor catalogue "Pocket HRMS API" v1.4 (generated from their OpenAPI specification)

The full catalogue has 28 endpoints. It changes or adds these facts:

- **`GetAttendance` is labelled "legacy"**: it "remains available for existing integrations", and `GetAttendanceAPI` is
  the recommended attendance endpoint. The catalogue lists no response fields for either. Day status (status, shift,
  applications) is documented only for the legacy endpoint, in the 25-Nov reference. **Question for Pocket HRMS:** will
  `GetAttendance` stay, or can `GetAttendanceAPI` return the same status / shift / application fields?
- **Employee master:** `GetEmployeeMasterFiltered`, the endpoint already used, takes these headers:
  - `EmployeeCode`
  - `Filter` (an expression)
  - `ModifiedDate` (`>=dd/MM/yyyy`: "changed since")
  - `Take` / `OffSet`

  `GetEmployeeMasterSP` is the recommended one, with a `FilterParams` JSON filter that includes
  `POCKETREPORTINGMANAGER`. The hourly full sync stays: it is one call, and the full list is what detects people no
  longer returned. "Changed since" is noted as an option, not needed at this size.
- **Staging server:** `https://essapistaging.pockethrms.com/`. The probe takes `--staging`.
- **Errors:**
  - 400 has a `message` field.
  - 401 means the key is missing.
  - 404 means not found.
  - 500 means a server error *or a missing or invalid key*.

  The client already treats a 500 as "server error or rejected token" and never retries a 401.
- **Lookups:** `GetCategories` and `GetComboValues` return dropdown IDs and names. They are probe only.

**Used since P12** (details: `docs/pocket-hrms-integration/P12_CATALOGUE_FEATURES.md`): Get Employee Data
(`GetEmployeeMasterSP`, reporting manager), Get Categories and Get Combo Values (official lists), `ModifiedDate` in the
client, Get Latest Salary (`VIEW_PAYROLL` only), Get Timesheet Report / Get Projects / Get Clients (live), and Get Expense
Report (live, `VIEW_PAYROLL` only). `POCKET_HRMS_ENVIRONMENT=staging` points every call at the staging server.

**Not used, by decision.** The application and the probe never call these endpoints; the client refuses them by name
before any request is made:

| Endpoint | Why it is never called |
|---|---|
| `GetESSPassword` | Returns an employee's self-service password. |
| `GetEmployeeLending` | Returns bank account, PAN, address, mobile number and six salary slips. |
| `EmployeeCreation`, `UpdateMultipleEmployeeFields`, `UploadEmployeeDocument`, `saveMonthlyInput`, `SaveSeparation` | They write to Pocket HRMS. This application is read-only (decision D1). |

Timesheets, projects, clients and expense reports are outside the attendance programme and are not used.

The reference gives field names and samples, not a schema. Parsing is tolerant (letter case, a wrapped list) and every
new endpoint is checked on the server with `tools/pocket_hrms_probe.py` before HR relies on it (see
`docs/pocket-hrms-integration/P11_NEW_ENDPOINTS.md`). A failure of a P11 endpoint is a **warning** in the Sync Centre,
Command Centre and monitor; the employee master and punch syncs, and Module 1, do not depend on them.

**Never stored** from Get Attendance: check-in / check-out location, latitude, longitude, device id, leave balance.
`Remarks` is kept only when it is an application-status word (Approved, Pending, Rejected, Cancelled, …); any other text is
dropped and only counted in the run details.

Verified on the server with the real token (2026-11-26): 2,469 employees in one response; 698 attendance rows for one day.
Pagination, rate limits, `UpdatedSince` / `ModifiedAfter`, webhooks: **not found / not verified** (see CDC investigation).

## Authentication and secrets

- Header `Authorization: <token>` — the raw token, **no** "Bearer" prefix (verified).
- Token only in the server's `.env` as `POCKET_HRMS_AUTH_TOKEN`. Never in code, Git, the frontend, browser responses,
  logs or error messages (`integrations/pockethrms/auth.py` masks it in `repr`; errors are redacted; tested in
  `tests/unit/test_pockethrms_client.py`). All calls originate from the backend.

## Client behaviour (`integrations/pockethrms/client.py`)

| Situation | Handling |
|---|---|
| Timeout / network error | retried twice with back-off (0.5 s, 1 s); then a failed run, nothing changed |
| 429 / 502 / 503 / 504 | retried as above |
| 401 / 403 | `AUTH_FAILED`, not retried; Sync Centre and the monitor show "token rejected" |
| Invalid JSON / wrong shape / empty employee list | rejected; nothing changed |
| Fewer than 50 % of the known employees (once ≥ 20 known) | treated as **partial**: rows are upserted, nobody is marked missing |
| Duplicate codes (`SL00157` / `sl00157`) | one kept, all listed in the run details for HR |

Timeouts: connect 10 s, read 30 s.

## Stored data

`pocket_employee` (one row per code; content hash; `missing_since` instead of deleting), `pocket_attendance` (one row
per code and date; raw and parsed punches; factual `punch_state` only — the API has no present / absent verdict),
`pocket_change` (old → new values of every change), `pocket_sync_run` (every run with counts and errors). Schema:
`docs/DATABASE_SCHEMA.md`.

## What the APIs provide for Module 1 (updated in P11)

The two original endpoints have no leave, shift, permission, half-day or attendance-status field. **Get Attendance** (P11)
adds day status, planned shift, the day's leave / OD / WFH application with its approval, and the reporting manager.
Since P13, Module 1 has an **API mode** (`docs/modules/MODULE_1_API_MODE.md`): once HR maps every Pocket HRMS value, a
day can be built from Get Attendance instead of the Attendance Summary and On Duty uploads. Until then, or with API mode
off, Module 1 counts from the uploaded files (decision D2); the day check (`daily/reconcile.py`) shows the evidence for that decision as a cross-tab. Still unknown: whether
**permissions** (short leave with a time window) and the exact time window of a part-day OD come through the API, how a
week off appears, and what the API returns when one person has two applications on one day.

## Probing tool (read-only)

`tools/pocket_hrms_probe.py employee|attendance --env-file .env [--param K=V]` prints structure only (field names,
types, counts), never values or the token.
