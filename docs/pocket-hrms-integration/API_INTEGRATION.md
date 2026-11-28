# Pocket HRMS API Integration Architecture & Specification

This document records the verified API contract discovered directly against the live Pocket HRMS endpoints for **APIS India Limited** (`2026-11-28`).

## 1. Endpoints

| API | Method | URL | Purpose |
|---|---|---|---|
| Employee Master | `GET` | `https://api.pockethrms.com/api/EmployeeMaster/GetEmployeeMasterfiltered` | Retrieve full employee directory with explicit `EmployeeFields` header |
| Attendance | `GET` | `https://api.pockethrms.com/api/EmployeeMaster/GetAttendanceAPI` | Retrieve daily punch/hours telemetry by `FromDate` / `ToDate` (and optional `EmployeeCode`) |

Both endpoints are **read-only `GET`** APIs. Official employee master edits remain controlled in Pocket HRMS.

## 2. Authentication (Verified)

- **Configuration Variable:** `POCKET_HRMS_AUTH_TOKEN` (environment / `.env` only; never committed, logged, or exposed to the frontend).
- **Required Header Format:**
  ```http
  Authorization: <POCKET_HRMS_AUTH_TOKEN>
  ```
- **Important:** Pocket HRMS expects the **raw token** directly in `Authorization`, **not** `Authorization: Bearer <token>`.
  - `Authorization: Bearer <token>` returns HTTP `500` with an empty body.
  - Missing `Authorization` header returns HTTP `400` (`{"success":false,"message":"Authorization is required."}` on Employee Master; `{"message":"Authorization not received"}` on Attendance).
  - Invalid `Authorization` token returns HTTP `500` with an empty body.

## 3. Request Parameters & Headers

### Employee Master (`GetEmployeeMasterfiltered`)
- **Required Header:** `EmployeeFields` — comma-separated list of configured field names (e.g. `Code,FName,MName,LName,Department,Designation,...`).
  - Missing `EmployeeFields`: HTTP `400` (`{"success":false,"message":"EmployeeFields header is required — pass at least one field."}`).
  - Wildcards (`*`, `ALL`) or invalid field names only: HTTP `400` (`{"success":false,"message":"No valid fields requested — none of the EmployeeFields tokens are configured for this company."}`).
  - Unrecognized fields mixed with at least one valid field are silently omitted from the JSON objects.
- **Pagination / Filtering:** Not supported by the endpoint. Passing `page`/`limit`, `PageNo`/`PageSize`, `Code`, `EmpCode`, `EmployeeCode`, or `EmpStatus` always returns all `2,469` records in a single JSON array.

### Attendance (`GetAttendanceAPI`)
- **Query Parameters:**
  - `FromDate` (`YYYY-MM-DD`, optional; defaults to today)
  - `ToDate` (`YYYY-MM-DD`, optional; defaults to today)
  - `EmployeeCode` (optional string; filters response to that single employee)
- **Format Guard:** `dd/MM/yyyy` query values return HTTP `400` (`{"message":"Invalid From Date format."}`). Use ISO `YYYY-MM-DD`.
- **Pagination:** Not paginated; returns a JSON array for the requested date range (`~698` rows per day).

## 4. Resilience & Error Classification

The centralized `PocketHRMSClient` classifies failures without ever misinterpreting an error or malformed payload as an empty workforce:
- **Authentication / Configuration Error:** Missing `POCKET_HRMS_AUTH_TOKEN`, HTTP `401`, or HTTP `400` with authorization-required messages.
- **Authorization Error:** HTTP `403`.
- **Timeout Error:** Connect or read timeout (`httpx.TimeoutException`).
- **Network Error:** DNS/socket/connection failures (`httpx.RequestError`).
- **Server Error:** HTTP `5xx` (including Pocket HRMS `500` on rejected tokens, handled with bounded retries only on transient `502`/`503`/`504`/transport errors).
- **Invalid Response:** Non-JSON payload, non-list JSON body, or missing required identifier keys.
- **Empty Response:** Valid HTTP `200` returning `[]` — rejected for Employee Master sync so existing synchronized records are never wiped.
- **Partial Response:** Records missing `Code` / `EmployeeCode` or `Date` are skipped and counted in `partial_skipped` warnings rather than silently corrupting the store.
