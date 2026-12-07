# Unified attendance data model

The canonical fields of the brief, mapped to what exists. Only fields confirmed in live responses are mapped.

| Canonical field | Pocket HRMS (HO, Plant, exception Sales) | Bizom (Field Sales) |
|---|---|---|
| employee_code | master `Code` / attendance `EmployeeCode` (trimmed, upper) | export code (same rule) |
| employee_name | master FName MName LName | export name |
| attendance_date | GetAttendanceAPI `Date`, GetAttendance `AttendanceDate` | report date |
| employee_category | master `Category` | Sales |
| attendance_source | POCKET_HRMS | BIZOM (unless on the exception list) |
| source_location / canonical_location | master `Location` / `canon()` + aliases | zone / HQ |
| department, designation, grade | master `Department`, `Designation`, `GRADE` (kept as sent) | designation |
| shift, scheduled_start/end | GetAttendance `PlannedShift`, `PlannedShiftTime` | - |
| in_time, out_time, working_hours | GetAttendanceAPI `InTime`, `OutTime`, `TotalWorkingHrs` | attendance time, first/last activity, market minutes |
| attendance_status | GetAttendance `Status` (Present, Absent, Punch Invalid) + punches | Bizom status (Present, Late, Half day, Leave, Week off, Absent) |
| application_type | GetAttendance `ApplyType` | leave type |
| reporting_manager | SP `POCKETREPORTINGMANAGER`, else GetAttendance `ReportingManagerCode` | manager name |
| hod | master `HOD` | HOD name |
| last_synced_at | `pocket_sync_run.finished_at` | upload time |

Source rows are kept in their own tables; computed views never overwrite them. Statuses are not invented: a state the
source does not give (for example permission or on-duty from Bizom) stays absent.
