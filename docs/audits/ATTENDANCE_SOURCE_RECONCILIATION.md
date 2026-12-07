# Attendance source reconciliation (Pocket HRMS and Bizom)

## Sources

| Source | Adapter | What it gives | Freshness |
|---|---|---|---|
| Pocket HRMS GetAttendanceAPI | `integrations/pockethrms` (sync) | punches, hours | auto-sync every 10 min while the app runs |
| Pocket HRMS GetAttendance | same | day status, shift, applications, reporting manager | same |
| Pocket HRMS master | same | people, category, location, status | each sync |
| Bizom (Selenium export / upload) | `sales/` | Field Sales day status per person | one processed day per morning run |
| Module 1 file | `daily/` | Head Office processed day | morning run |

Source rows are stored as received (`pocket_attendance`, `pocket_day_status`, `sales_employee_day`); figures are computed
from them and nothing is merged silently.

## Checks made (07-Dec-2026)

| Check | Result |
|---|---|
| GetAttendanceAPI vs GetAttendance people (04-Dec) | 733 vs 733, same codes |
| Punch times agree | InTime 733/733, OutTime 732/733 |
| Working hours agree | 733/733 |
| Pocket attendance rows without a master match | 0 of 733 |
| Bizom rows (29-Nov) | 541, no duplicate codes, 1 not in the master |
| Bizom rows belonging to the HO exception list | 1, now excluded from Field Sales |
| Bizom uploads per day | at most 1 current upload per date (394 dates since 01-Nov-2025) |

## History available

| Data | From | Days |
|---|---|---|
| Pocket HRMS punches | 26-Nov-2026 | 12 |
| Pocket HRMS day status | 29-Nov-2026 | 9 |
| Bizom processed days | 01-Nov-2025 | 394 |

Pocket HRMS history in the app starts when syncing started. The API serves older days (31 days per request), so a
back-fill is possible; it is listed as a follow-up and not run without approval because it writes to production.

## Freshness labels on the page

Live (today, synced within the interval), last synced time, "Pocket HRMS has sent nothing for today yet" with the last
day shown, and per-source dates on every Sales figure. The page never claims real time: Pocket HRMS is polled.
