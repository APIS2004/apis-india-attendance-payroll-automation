# P11: the extra Pocket HRMS APIs

Source: the vendor document "Pocket HRMS Attendance APIs - Reference" (Pocket HRMS Product, 25-Nov-2026). It lists eight
GET endpoints. They use the same key as before, sent as `authorization: <key>` with no `Bearer` prefix. This app already
called two of them; P11 adds the rest.

> **Update from the vendor catalogue v1.4:** the catalogue labels `GetAttendance` as "legacy". It still "remains
> available for existing integrations", and `GetAttendanceAPI` is the recommended endpoint. Day status relies on the
> legacy endpoint because only it is documented with status, shift and application fields. Ask Pocket HRMS whether it
> stays, or whether `GetAttendanceAPI` can return those fields. If it is withdrawn, only the P11 day-status sync stops
> (shown as a warning). Punches, the employee master and Module 1 are unaffected.

## What the app does with each endpoint

| Endpoint | In the app | Where HR sees it |
|---|---|---|
| `GetAttendance` | Synced every 15 minutes, 07:00–22:00 IST, for yesterday and today, after the punch sync. Stored in `pocket_day_status`. | Sync Centre: "Get Attendance API (day status)". Head Office day: "Check against Pocket HRMS" › "Day status". Staff profile: the latest day status and the reporting manager. Directory: the reporting manager. |
| `GetHolidays` | Synced once a day for the current year. Stored in `pocket_holiday`. | Sync Centre: "Get Holidays API". Holiday list (Head Office) › "Pocket HRMS holiday calendar", with differences from HR's list. |
| `GetPunchStatus` | Called live when HR clicks "Check live" on a staff profile. Not stored. | Staff profile: "Punched in now". |
| `GetLeaveData`, `GetHolidayAPI`, `GetEmployeeMasterSP`, `GetEmployeeConfig` | Probe tool only. | — |

Manual runs: Sync Centre › "Sync day status" and "Sync holidays". The API equivalents are `POST /api/v1/staff/sync/day-status` and `POST /api/v1/staff/sync/holidays`. Both share the sync lock, so they never overlap a scheduled run.

## What has not changed (decision D2 still holds)

Module 1 still counts from the uploaded Attendance Summary, OD sheet and Permission file. That covers statuses, counts,
recipients and emails. The new day check only **compares** the files with the API.

For each day it shows:
- **Cross-tab of statuses:** each Module 1 status against each Pocket HRMS `Status`, with the number of people.
- **Cross-tab of applications:** each Module 1 status against Pocket HRMS `ApplyType` and its approval status.
- **Per-person differences:**
  - Shift differs.
  - Application only in Pocket HRMS.
  - Application only in the files.
  - No day-status record.

These cross-tabs are the evidence HR needs to approve a mapping, for example `"Half Day Present"` → Module 1 half day, or
`"OD - FH"` approved → on duty, first half. No mapping is assumed in the code.

## Server check, before HR approves anything

Run these on the server and send the output back. The commands are read-only. They print only field names, counts and
category values (Status, ApplyType, shift names, location). They never print names, codes, remarks text or the token.

```
python tools\pocket_hrms_probe.py --env-file <app>\.env day-status --param FromDate=<a recent date> --param ToDate=<same date> --values
python tools\pocket_hrms_probe.py --env-file <app>\.env holidays --param year=2026 --values
python tools\pocket_hrms_probe.py --env-file <app>\.env punch-status --param Employeecode=<one code>
python tools\pocket_hrms_probe.py --env-file <app>\.env employee-config --values
python tools\pocket_hrms_probe.py --env-file <app>\.env employee-sp --header EmployeeFields=CODE,DEPARTMENT,CATEGORY,ShiftList --header Take=5
python tools\pocket_hrms_probe.py --env-file <app>\.env leave --param Employeecode=<one code>
```

Questions the output answers:
1. Is the response a plain list, and are the field names exactly as in the reference? The parser tolerates differences in letter case and a `{"data": [...]}` wrapper.
2. What are all the `Status` and `ApplyType` values? Do leave, WFH and **permissions** appear in `ApplyType`?
3. Is `Remarks` always an approval word (Approved, Pending, …)? Any free text is counted and never stored.
4. How does a week off appear?

## Next steps after the check

1. Compare 2–4 already-uploaded days in the Head Office day check, using "Sync day status" for those dates (up to 93 days at a time).
2. HR approves the mapping for each Pocket HRMS `Status` and `ApplyType` value.
3. Only then build a day from the API: a scheduled build with HR confirmation before any HOD email goes out, with upload kept as the fallback.

   The Permission upload stays unless step 2 of the server check shows the API carries permissions with their time window.
