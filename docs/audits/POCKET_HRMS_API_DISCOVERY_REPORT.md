# Pocket HRMS API discovery report (Command Centre)

Run on 07-Dec-2026 from the production PC with the production token (read from the server `.env`, never printed).
Every row marked **Yes** under Tested was an actual HTTP request whose response was decoded and counted. Tooling:
`tools/pocket_hrms_probe.py` (structure only) plus a throw-away analyser that printed counts only. No employee values,
tokens, passwords, bank or salary data were printed or stored.

## Inventory

| Endpoint | Method | Tested | HTTP | Records | Important fields | Result / decision |
|---|---|---|---|---|---|---|
| GetEmployeeMasterfiltered | GET | Yes | 200 | 2,503 (all statuses) | Code, FName..LName, Category, Department, Designation, Location, GRADE, HOD, EmpStatus, DateOfJoining | **Used** (master sync, one call) |
| GetEmployeeMasterFiltered (capital F) | GET | Yes | 200 | identical bytes to lowercase | same | Path is case-insensitive; app keeps the support spelling |
| GetEmployeeMasterSP | GET | Yes | 200 | paged | CODE, CATEGORY, CATEGORYString, EmpStatus | **Used** for reporting manager (POCKETREPORTINGMANAGER) |
| GetEmployeeMaster (legacy) | GET | Yes | 200 | 12.5 MB in 3.1 s | full record | Not used: heavy, superseded |
| GetEmployeeConfig | GET | Yes | 200 | 91 fields | FieldName, Labelname, FieldType | Used to validate EmployeeFields |
| GetComboValues | GET | Yes | 200 | 24 lists | dropdown id + name | **Used** (lookups) |
| GetCategories | GET | Yes | 200 | 4 (ids 1,2,3,5) | id -> name | **Used** (lookups) |
| GetAttendanceAPI | GET | Yes | 200 | 733 for 04-Dec; 21,990 for 30 days | InTime, OutTime, Early/LateTime, TotalWorkingHrs, OTHours | **Used** (punches) |
| GetAttendance | GET | Yes | 200 | 733 for 04-Dec | Status, PlannedShift, ApplyType, ReportingManagerCode, geo | **Used** (day status) |
| GetPunchStatus | GET | Yes | 200 | Boolean | - | Staff page only; never used to mark anyone absent (see below) |
| GetLeaveData | GET | Yes | 200 | 15 rows for one person | LeaveType, ApplyForDate, LeaveBalance, approval | Available; not needed by the Command Centre today |
| GetHolidays | GET | Yes | 200 | 312 | holidayDate, isOptional, location (24 groups) | **Used**; carries no holiday name |
| GetHolidayAPI | GET | Yes | 200 | 312 | HolidayDate, HolidayReason, HolidayType | Not used yet: it has the holiday **names** the app lacks |
| GetProjectMasterDetails / GetProjectDetails / GetSubProjectDetails / GetClientDetails | GET | Yes | 200 | 0 (empty list) | - | Tenant has no project data; nothing to integrate |
| GetManagerTimesheetReport | GET | No | - | - | - | Needs manager filters; no Command Centre purpose |
| GetLastMonthSalary, GetEmployeeLending, ExpenseHRReports | GET | No | - | - | - | Payroll / bank data: no Command Centre purpose (rule) |
| GetESSPassword | GET | No | - | - | - | Never called; blocked in code (`BLOCKED_ENDPOINTS`) |
| EmployeeCreation, UpdateMultipleEmployeeFields, UploadEmployeeDocument, saveMonthlyInput, SaveSeparation | POST | No | - | - | - | Writes: blocked in code and in the probe |

## Employee master: verified behaviour (differs from the support note)

| Topic | Support note | Observed | Decision |
|---|---|---|---|
| Header `authorization: <token>` | no Bearer | missing -> 400 "Authorization is required."; wrong -> **500, empty body** | A 500 is first treated as an auth problem (unchanged) |
| `EmployeeFields` | required | missing -> 400 with a clear message; `DepartmentString` alone -> key absent | Always sent |
| `*String` fields | request raw + String | `DepartmentString`, `DesignationString`, `LocationString` are **not returned**; `Department`, `Designation`, `Location`, `Category` already come as names | Store the names returned; no numeric IDs exist in this response |
| `OffSet` | 1-based (1, 201, 401 ...) | 0-based **row skip**: OffSet 0 and 1 share 199 of 200 rows; paging from 1 returned 2,502 and dropped exactly the first employee; paging from 0 returned all 2,503 | Pages start at 0; the main sync uses one un-paged call |
| `Take` | 200 | honoured | - |
| `EmpStatus: Live` | filters to Live | **ignored**: Live, live, LIVE, ALL and a query parameter all return every status | Active = record's `EmpStatus == "Live"`, decided in code |
| Without Take/OffSet | - | returns everything in one call (1.06 MB, 0.8 s) | The sync uses this; it also detects people who disappear |
| `ModifiedDate` | `dd/MM/yyyy - dd/MM/yyyy` | range works (01/11-06/12: 766 rows); `>=dd/MM/yyyy` gives the same; ISO -> 400 "Use dd/MM/yyyy - dd/MM/yyyy" | App's `>=` form verified |
| Reporting manager | not confirmed | `POCKETREPORTINGMANAGER` is configured (GetEmployeeConfig); the filtered call does not return it, GetEmployeeMasterSP does (filled for 638 of 733 Live, as a name, not a code); GetAttendance carries `ReportingManagerCode` for 638 of 733 | Manager from SP / day status (existing) |

### Status and data quality (Live = 733 of 2,503)

- EmpStatus: Live 733, Resignation 1,601, Separation 122, Suspension 38, Termination 5, Other 2, Abscond 1, Expired 1.
- Codes: 2,503 rows, 2,502 distinct case-insensitively (one code exists in two cases, both inactive; the sync keeps one).
- Category of Live people: Sales 551, Head Office 93, Plant 88, and 1 test record in a fourth category.
- Live people with no email in either field: **45** (support estimated about 55). Nobody is excluded for it.
- Live blanks: Location 167, HOD 14, GRADE 13, Department 6. 129 distinct locations.
- GRADE holds cadre codes (O 540, M 99, W 40, C 6, D 3) but 32 Live records hold a designation in GRADE instead.
- Location spelling: SAHARANPUR (5) and SAHAANPUR (4).

## Attendance: GetAttendance vs GetAttendanceAPI (04-Dec-2026)

| | GetAttendanceAPI | GetAttendance |
|---|---|---|
| Rows / people | 733 | 733 (same codes, 0 only in one) |
| Date parameter | `yyyy-MM-dd` (`dd/MM/yyyy` -> 400) | `yyyy-MM-dd` |
| Unique fields | Early/LateTime, OTHours, NormalWorkingHours(WOHO), Grade, Designation | Status, PlannedShift(Time), ApplyType/Date, Accepted*, ReportingManager*, LeaveBalance, TotalWorkingDays, check-in/out location and coordinates, DeviceId |
| InTime / OutTime | agree on 733 / 732 of 733 | |
| TotalWorkingHrs | equal on all 733 | |
| Status words | - | Present 503, Absent 171, Punch Invalid 59 |
| Range limit | 35 days -> 400 "cannot exceed 31 days"; 30 days -> 200 (21,990 rows) | same rule |

Decision (unchanged, now verified): punch times and hours from GetAttendanceAPI; day status, shift, applications and
reporting manager from GetAttendance. The "legacy" label in the catalogue does not make GetAttendance redundant: it is
the only source of Status, shift and applications. The app requests at most 30 days per call.

GetPunchStatus returned `false` both for a real employee and for a code that does not exist, so `false` cannot mean
"has not punched". The Command Centre never uses it; the Staff page shows it only as a hint.

## Follow-ups found

1. GetHolidayAPI has holiday names (`HolidayReason`) for the same 312 dates: it can fill the missing holiday names.
2. HR data fixes in Pocket HRMS: 32 GRADE values that are designations, 167 Live people with no location, the
   SAHAANPUR spelling, the test and candidate records.
3. Tell Pocket HRMS support that OffSet is 0-based and EmpStatus is ignored on this tenant, so their note can be corrected.
