# Pocket HRMS Attendance API Field Mapping

Verified against `GET https://api.pockethrms.com/api/EmployeeMaster/GetAttendanceAPI?FromDate=2026-11-26&ToDate=2026-11-26` (`698` rows returned, matching `698 / 698` `Live` employees in Employee Master).

## 1. Verified API Fields Returned

| API Field | Type | Non-Empty (of 698) | Format / Observed Values | Mapped Column | Notes |
|---|---|---|---|---|---|
| `EmployeeCode` | `str` | `698` | Uppercase employee code | `employee_code` | Exact 100% match with Employee Master `Code`. |
| `EmployeeName` | `str` | `698` | Full name string | `employee_name` | Useful fallback display name. |
| `Designation` | `str \| None` | `685` | Designation or `"-"` | `designation` | `"-"` normalized to `null`. |
| `Grade` | `str \| None` | `686` | Grade or `"-"` | `grade` | `"-"` normalized to `null`. |
| `Date` | `str` | `698` | `dd/MM/yyyy` (e.g. `26/11/2026`) | `attendance_date` | Parsed cleanly to ISO `YYYY-MM-DD`. |
| `InTime` | `str` | `516` time / `182` `"-"` / `3` `"Unswiped"` | `HH:MM`, `"-"`, or `"Unswiped"` | `in_time`, `in_raw` | `"-"`, `""` -> `null`; `"Unswiped"` preserved as flag/status without inventing a timestamp. |
| `OutTime` | `str` | `516` time / `182` `"-"` / `43` `"Unswiped"` | `HH:MM`, `"-"`, or `"Unswiped"` | `out_time`, `out_raw` | `"-"`, `""` -> `null`; `"Unswiped"` preserved as flag/status. |
| `EarlyTime` | `str` | `6` time / `692` `"-"` | `HH:MM` or `"-"` | `early_time` | Duration before shift close, when reported by Pocket HRMS. |
| `LateTime` | `str` | `18` time / `680` `"-"` | `HH:MM` or `"-"` | `late_time` | Late arrival duration, when reported by Pocket HRMS. |
| `TotalWorkingHrs` | `str` | `470` time / `228` `"-"` | `HH:MM` or `"-"` | `total_working_hrs` | Populated when both `InTime` and `OutTime` punches exist. |
| `OTHours` | `str` | `0` time / `698` `"-"` | `HH:MM` or `"-"` | `ot_hours` | Normalized (`"-"` -> `null`). |
| `NormalWorkingHours` | `str` | `470` time / `228` `"-"` | `HH:MM` or `"-"` | `normal_working_hours` | Standard working hours reported by Pocket HRMS. |
| `NormalWorkingHoursWOHO` | `str` | `0` time / `698` `"-"` | `HH:MM` or `"-"` | `normal_working_hours_woho` | Normalized (`"-"` -> `null`). |

## 2. Observed Punch Combinations (`2026-11-26`)

| `InTime` | `OutTime` | `TotalWorkingHrs` | Count | Factual Classification (`punch_state`) |
|---|---|---|---|---|
| `HH:MM` | `HH:MM` | `HH:MM` | `470` | `PUNCHED` (both in & out punches present) |
| `HH:MM` | `Unswiped` | `"-"` | `43` | `SINGLE_PUNCH_OUT_MISSING` (in punch only; out unswiped) |
| `Unswiped` | `TIME` | `"-"` | `3` | `SINGLE_PUNCH_IN_MISSING` (out punch only; in unswiped) |
| `"-"` | `"-"` | `"-"` | `182` | `NO_PUNCH` (no punches recorded by API) |

## 3. Fields Verified Absent from Attendance API

`GetAttendanceAPI` does **not** return:
- Attendance verdict (`Present` / `Absent` / `Half Day` / `Week Off` / `Holiday`)
- Shift name / code
- Leave type or permission approval status

**Rule:** Never fabricate absent, half-day, or leave classifications from `GetAttendanceAPI` alone. When a matching date/employee row also exists in the local `daily.employee_day` table (from HR's Pocket HRMS Attendance Summary + Permission/On-Duty Excel uploads), the Staff Attendance Overview may show that existing HR-verified status alongside the raw Pocket HRMS API punch telemetry, clearly labeled by source.
