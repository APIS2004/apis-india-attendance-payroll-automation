# Pocket HRMS API Discovery & Test Results

Executed read-only `GET` probes on `2026-11-28` using `POCKET_HRMS_AUTH_TOKEN` stored in `.env` (token values redacted).

## 1. Authentication & Error-Handling Probes

| Endpoint | Request Condition | HTTP Status | Observed Response |
|---|---|---|---|
| `GetEmployeeMasterfiltered` | Missing `Authorization` header | `400` | `{"success":false,"message":"Authorization is required."}` |
| `GetEmployeeMasterfiltered` | `Authorization: Bearer <token>` | `500` | Empty body (`len=0`) |
| `GetEmployeeMasterfiltered` | Invalid `Authorization` token | `500` | Empty body (`len=0`) |
| `GetEmployeeMasterfiltered` | Valid `Authorization: <token>` (no `EmployeeFields`) | `400` | `{"success":false,"message":"EmployeeFields header is required — pass at least one field."}` |
| `GetEmployeeMasterfiltered` | Valid `Authorization: <token>` + invalid `EmployeeFields: *` | `400` | `{"success":false,"message":"No valid fields requested — none of the EmployeeFields tokens are configured for this company."}` |
| `GetEmployeeMasterfiltered` | Valid `Authorization: <token>` + valid `EmployeeFields` | `200` | JSON array of `2,469` employee objects |
| `GetAttendanceAPI` | Missing `Authorization` header | `400` | `{"message":"Authorization not received"}` |
| `GetAttendanceAPI` | Invalid `Authorization` token | `500` | Empty body (`len=0`) |
| `GetAttendanceAPI` | `FromDate=26/11/2026&ToDate=26/11/2026` | `400` | `{"message":"Invalid From Date format."}` |
| `GetAttendanceAPI` | `FromDate=2026-11-26&ToDate=2026-11-26` | `200` | JSON array of `698` attendance objects |

## 2. Dataset & Identifier Validation

- **Employee Master (`GetEmployeeMasterfiltered`):**
  - Total records returned: `2,469`
  - Distinct `Code` values (case-insensitive): `2,468`
  - Duplicate found: `SL00157` (`Resignation`, `2017-03-08`) and `sl00157` (`Separation`, `2016-10-01`)
  - Status breakdown (`EmpStatus`): `Live` (`698`), `Resignation` (`1,601`), `Separation` (`123`), `Suspension` (`38`), `Termination` (`5`), `Other` (`2`), `Abscond` (`1`), `Expired` (`1`).
- **Attendance (`GetAttendanceAPI`):**
  - `2026-11-26` (1 day): `698` rows
  - `2026-11-25` to `2026-11-26` (2 days): `1,396` rows (`698 × 2`)
  - `2026-11-01` to `2026-11-02` (2 days): `1,384` rows
  - `EmployeeCode` query filter (`?EmployeeCode=A001`): `1` row (`200`)
  - Identifier overlap (`2026-11-26`): `698 / 698` attendance rows matched `Live` employees in Employee Master (`0` unmatched).

## Re-running the discovery on the server

`tools/pocket_hrms_probe.py` repeats these read-only GET checks from the server (standard library only; token from
`POCKET_HRMS_AUTH_TOKEN` in the environment or `--env-file`). It prints response structure only (status, timing, field
names, value types, counts, masked code/date shapes), never employee values or the token; `tests/unit/test_pocket_hrms_probe.py`
enforces that. Example: `.\.venv\Scripts\python.exe tools\pocket_hrms_probe.py employee --env-file .env` (`--auth none|invalid`
shows the failure responses; `--param name=value` adds query parameters).
