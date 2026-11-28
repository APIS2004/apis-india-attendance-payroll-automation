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
