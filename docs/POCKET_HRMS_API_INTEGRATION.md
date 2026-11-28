# Pocket HRMS API integration

Detailed evidence and field maps: `docs/pocket-hrms-integration/` — `API_INTEGRATION.md`, `EMPLOYEE_MASTER_MAPPING.md`,
`ATTENDANCE_FIELD_MAPPING.md`, `API_TEST_RESULTS.md`, `CDC_INVESTIGATION.md`.

## Endpoints (GET only — the application never writes to Pocket HRMS)

| API | URL | Parameters used (verified) |
|---|---|---|
| Employee Master | `https://api.pockethrms.com/api/EmployeeMaster/GetEmployeeMasterfiltered` | none required; `EmployeeFields` exists (unknown tokens → 400) |
| Attendance | `https://api.pockethrms.com/api/EmployeeMaster/GetAttendanceAPI` | `FromDate=YYYY-MM-DD`, `ToDate=YYYY-MM-DD` |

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

## What the API does not provide (verified)

No leave, shift, permission, half-day or attendance-status field; no reporting-manager field. Module 1 therefore keeps the
file uploads for counting (decision D2) and uses the API to check them (`daily/reconcile.py`). **Question for Pocket
HRMS:** API documentation, rate limits, and whether endpoints with leave / shift / reporting manager exist.

## Probing tool (read-only)

`tools/pocket_hrms_probe.py employee|attendance --env-file .env [--param K=V]` prints structure only (field names,
types, counts), never values or the token.
