# Module 1 data gaps: before and after the Pocket HRMS API

Date: 2026-12-08. Module 1 is the Head Office / Plant daily attendance (`daily/`).

**Tests:** `tests/integration/test_m1_api_gaps.py`. There are 7 tests, one per gap, and all of them pass. They use synthetic data: codes E1 to E9 and example.com addresses. The Pocket HRMS API is replayed with `httpx.MockTransport`, so nothing calls Pocket HRMS. No mail is sent.

The two set-ups compared:

| | Data sources |
|---|---|
| **Before** | HR's uploaded files: the Attendance Summary, the On Duty Report and the Permission Report. Routing comes from HR's routing master. |
| **After** | The Pocket HRMS API: `GetEmployeeMasterfiltered`, `GetAttendanceAPI` and the legacy `GetAttendance`. HR maps each API value once (API mode, `daily/apimode.py`). The routing master is mapped from the API (`workforce/ho_automap.py`). |

## What Module 1 needs per person and day

These are the columns of the Attendance Summary that the counting rules read:
- code, name, category
- date
- shift
- first and last punch
- leave or on-duty code, and its portion (full day or half day)

It also needs:
- the approved permissions (short leave) with their time window;
- for the emails, each person's HOD email and team-lead email (Sub split ID).

## Results

| # | Gap | Before (files) | After (Pocket HRMS API) | Test result | Still missing from the API |
|---|---|---|---|---|---|
| G1 | Day verdict (Present, Absent, Leave, Week off, Holiday) | The Summary gives it | `GetAttendanceAPI` has punches only, so the day is refused ("No Pocket HRMS day status"). With the legacy `GetAttendance`, all 9 people agree with the files (100%). | Pass | The verdict is only in `GetAttendance`, which the vendor catalogue v1.4 labels "legacy". The recommended endpoint does not have it. |
| G2 | Shift | The Summary's Shift Name | `GetAttendanceAPI` has no shift. `GetAttendance` has `PlannedShift`. If `PlannedShift` is blank, a person with no punch and no shift is counted ABSENT instead of NOT TRACKED. | Pass (the difference is shown on purpose) | Shift and shift time in `GetAttendanceAPI`. A documented value for "no shift assigned". |
| G3 | Leave, on duty, half day | The Type and Day columns (e.g. `PL`, `Full Day`) | One free-text `ApplyType` label per person and day (e.g. `PL - FD`). Labels HR has not mapped stop the day. Once mapped, the result matches the files. | Pass | Leave code and portion as separate fields. More than one application per day (the record has a single `ApplyType`). The full list of `ApplyType` values. |
| G4 | Approval of an application | The On Duty Report lists approved applications | The approval is read from `Remarks`, and only when `Remarks` is a single status word. With "Approved by HOD", the on-duty day is treated as not approved and the person shows ABSENT. | Pass (the difference is shown on purpose) | A separate `ApplyStatus` field with a fixed list of values. |
| G5 | Permissions (short leave) | The Permission Report excuses a late arrival (late 15 min becomes 0) | No endpoint carries permissions. A day built from the API alone counts the person late. The uploaded Permission Report still fixes it. | Pass | A permission endpoint with code, date, from time, to time and status. |
| G6 | Email routing (HOD email, team-lead email) | HR's routing master has both | The employee master gives the HOD **name** only. A HOD name already in HR's list borrows HR's email. An unknown HOD name is held for HR (`NO_HOD_EMAIL`). The team-lead email is never filled. | Pass | HOD email (or HOD employee code) and team-lead email. Asking for these tokens returned 400 ("none of the EmployeeFields tokens are configured"). The reporting manager is already covered by `GetEmployeeMasterSP` `POCKETREPORTINGMANAGER` (P12). |
| G7 | Identity and category | From the file | The employee master gives the same code, name and category. Codes join exactly. | Pass, no gap | Data issue seen in production: one employee code appears twice, differing only in letter case. |

## What this means

- **Module 1 can already run from the API (API mode) for G1, G2, G3 and G7**, but only on the legacy `GetAttendance`. HR must map every Status and ApplyType value. If the vendor withdraws that endpoint, API mode stops.
- **G5 (permissions) and G6 (routing emails) cannot be closed from the API today.**
  - The Permission Report stays an upload.
  - The HOD and team-lead emails stay HR's entries in the Routing master.
- **G4 is a silent risk.** An approval written as free text makes a valid on-duty day count as absent. The parallel run (API mode › Compare) shows it, which is why HR should read every difference before switching on.

## Not tested here

- Real production values. Run the server check in `docs/pocket-hrms-integration/P11_NEW_ENDPOINTS.md` first. It lists the actual Status and ApplyType values.
- Plant and Sales punch volumes, holidays (`GetHolidays`), and the 93-day limit of the day-status sync.

## Vendor request

The draft email to Pocket HRMS asking for the missing items is in `docs/pocket-hrms-integration/VENDOR_EMAIL_DRAFT_MODULE_1.md`. It is a draft only and has not been sent.
