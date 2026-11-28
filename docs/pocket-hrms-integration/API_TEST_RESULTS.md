# Pocket HRMS API — test results

Only **read-only GET** requests are made. Real employee data returned by the APIs is never committed; this file records
structure, status codes and counts only.

## Session 1 — 2026-11-28 (no token available)

Environment: Claude Code cloud environment `apis-india-attendance-payroll-automation` (allowed host `api.pockethrms.com`).

| # | Request | Auth sent | Result |
|---|---|---|---|
| 1 | `GET https://api.pockethrms.com/api/EmployeeMaster/GetEmployeeMasterfiltered` | none | **HTTP 400**, `Content-Type: application/json; charset=utf-8`, `Server: Kestrel` (ASP.NET Core), body `{"success":false,"message":"Authorization is required."}` |
| 2 | `GET https://api.pockethrms.com/api/EmployeeMaster/GetAttendanceAPI` | none | **HTTP 400**, same headers, body `{"message":"Authorization not received"}` |

| 3 | Employee Master, `Authorization: invalid-token-for-probe` | invalid | **HTTP 500**, empty body, no content type (probe run 2026-11-28) |
| 4 | Attendance, `Authorization: invalid-token-for-probe` | invalid | **HTTP 500**, empty body, no content type |

Findings (verified):
- **An invalid token gives HTTP 500 with an empty body** on both endpoints (not 401/403). The client must report
  "authentication failed or server error" for this case and must never treat it as an empty employee list. Whether a
  correctly formatted but revoked token behaves the same is not yet known.
- Both hosts reachable over HTTPS from the backend side.
- A missing credential is reported as **HTTP 400, not 401**. The client must therefore classify authentication failures
  from the **response body**, not from the status code alone.
- The two endpoints use **different error envelopes**: Employee Master has `success` + `message`; Attendance has `message` only.
- Both messages refer to "Authorization", consistent with the header format confirmed by APIS: `Authorization: <token>` (no prefix).

Not yet verified (needs the token): authenticated response structure, field names and types, employee identifier,
pagination, filter and date parameters, behaviour with an invalid token, response size and timing.

Token handling: the token is read only from the environment variable `POCKET_HRMS_AUTH_TOKEN` (cloud session, later the
server's `.env`). It must never be printed, logged, committed or sent to the frontend.

## How the authenticated tests are run

The token lives only in the server's `.env`. The read-only probe `tools/pocket_hrms_probe.py` (standard library only,
GET only, prints structure but never values or the token) is run **on the server** and its output pasted back.
Tests: `tests/unit/test_pocket_hrms_probe.py` prove that names, emails, phone numbers, codes, dates and the token never
appear in its output.

## Test plan

1. Confirm `POCKET_HRMS_AUTH_TOKEN` is present (length only, never the value).
2. Employee Master: GET with `Authorization: <token>`; record status, top-level JSON shape, record count, field names and
   value types (from a structure summary, not raw values), duplicate / missing identifiers.
3. Same with a deliberately invalid token → document the invalid-token response.
4. Attendance: GET with the token and no parameters → record what the API says is required; then try the date / employee
   parameters the API's own messages point to; record field names and types.
5. Probe paging/filter parameters only where responses indicate support.
6. Write `API_INTEGRATION.md`, `EMPLOYEE_MASTER_MAPPING.md`, `ATTENDANCE_FIELD_MAPPING.md` from the verified results,
   then implement the client and module.
