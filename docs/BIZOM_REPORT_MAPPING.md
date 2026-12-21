# Bizom report mapping (Module 2)

Source of truth: `sales/bizom.py` (reader and parser). Column names below are the ones the parser reads, compared
case-insensitively after trimming; any other column is ignored. Built from Bizom sample exports — **NEEDS VALIDATION**
against current real exports (use "Check files" on the upload page: it shows what each file was read as).

## Recognising a report

A report is recognised by its header row (any of the first 10 rows) containing all of these columns:

| Report ID | Report | Signature columns |
|---|---|---|
| 20447 | Bizom Attendance report | `Emp Id`, `Status`, `Attendance Time`, `Time Spent In Market` |
| 4218 | Bizom Attendance & EOD report | `User_Name`, `For_Date`, `EOD_Time`, `Status` |
| 6472 | Bizom Call Variance report | `Call_ID`, `Call_Start_Time`, `Distance_Variance(Mtrs)` |
| — | Attendance history (multi-day, imported separately) | `Emp Id`, `For Date`, `Attendance Time`, `IMEI` |

Each daily report must cover exactly one date; otherwise it is refused. Files: `.csv` (UTF-8 or Windows-1252) or `.xlsx`;
max 25 MB and 200,000 rows; the same file inspection as Module 1 (no macros, encrypted, fake or corrupted workbooks,
archives or binary CSV).

## 20447 — Attendance report

| Column | Used as |
|---|---|
| `Date` | report date (single date required) |
| `Emp Id` | employee code (upper-cased; must look like two letters + digits, e.g. `SL00157`, else the row is skipped and counted) |
| `Emp Name`, `Emp Designation`, `Zone`, `Reporting_Manager`, `ASM/RSM` | display and routing hints |
| `Status`, `Leave Details`, `Present_Type` | attendance status, leave type, work place |
| `Attendance Time`, `First Transaction Time`, `Last Transaction Time`, `END TIME` | times (HH:MM) |
| `Time Spent In Market` | minutes in market |
| `KM_traveled`, `Variance(Metres)` | distance checks |
| `Photograph Status`, `Attendance Image` | selfie present / photo link (selfie checks) |
| `Location` | attendance location (kept 6 months for location checks) |
| `User_Status` | inactive users |

Not read and never stored: `Phone No`, `Users Id`, `Distributor`, `BEAT PLAN`.

## 4218 — Attendance & EOD report

| Column | Used as |
|---|---|
| `For_Date` | report date |
| `User_Name` | person (joined to 20447 by name when `Employee_Id` is absent) |
| `Employee_Id` | employee code when present |
| `Status` (`Marked`), `Attendance_Time`, `EOD_Time` | day-end checks |
| `Location`, `EOD_Location`, `Attendance_Image` | attendance / day-end location, photo link |

## 6472 — Call Variance report

| Column | Used as |
|---|---|
| `Call_Start_Date` | report date |
| `EMP_Id` (or `User_Name`) | employee code |
| `Call_ID`, `Call_Start_Time`, `Call_End_Time`, `Total_Time_Spent` | calls, short calls, first / last call |
| `Call_Status` (`PC` = productive), `Order_Type` (`Telephonic`), `Reason_Category_Name` (beat jump), `Order_Value` | call summary |
| `Distance_Variance(Mtrs)`, `Call_Latitude`, `Call_Longitude` | far calls, impossible moves (used in memory) |
| `Outlet_Id`, `Outlet_Name`, `Beat_ID`, `Beat_Name`, `Outlet Category` / `Outlet_Type`, `Outlet_Pincode`, `Outlet_Latitude`, `Outlet_Longitude` | outlet register for the day map |

Not read: `Outlet_Mobile_No`.

## Completeness and matching

- All three reports of the same day = complete; fewer = saved as **incomplete**, no emails (decision D3).
- Every person is matched to the Pocket HRMS employee master by code: `MATCHED`, `NOT_SALES_CATEGORY`,
  `INACTIVE_IN_POCKET`, `NOT_IN_POCKET`, `NAME_DIFFERS` (information). Nobody is dropped.
- Warning signs are documented rules with their evidence and are worded "for checking, not proof"; none is labelled fraud.
  Rules and thresholds: Sales settings and `docs/repository-intelligence/MODULE_REFERENCE.md`.

## Automatic download (Selenium)

`main.py sales-fetch-bizom` (and `sales-run-daily --fetch-bizom`, which the scheduled task runs) downloads **yesterday's**
three reports from reports.bizom.in into the Field Sales inbox, so they no longer need to be downloaded and uploaded by
hand. Code: `sales/bizom_fetch.py`. Steps per report: sign in → `/reports/view/<id>` → date picker **Yesterday** (the range
must then read `<T-1> to <T-1>`, else the report is refused) → Update menu → **Download** → the file, from the browser's
download folder or Bizom's *Recent Downloads* list → `.csv.zip` unzipped in memory → checked to be that report and that
date → saved as `bizom_<id>_<YYYY-MM-DD>.csv`.

Bizom's own names for the IDs: **20447** Attendance report, **4218** Call Variance Report, **6472** Attendance And EOD
Report (files are recognised by their columns, so the names do not affect processing).

Needs Google Chrome on the server (Selenium finds the matching driver itself) and `BIZOM_USERNAME` / `BIZOM_PASSWORD` in
`.env`. If Bizom asks for an OTP, signs in wrongly or does not produce a report, HR gets an alert email naming the
report(s); the day is then completed by uploading the missing file(s) by hand as before.
