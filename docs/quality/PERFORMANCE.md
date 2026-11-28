# Performance at APIS scale (phase P7c)

Measured 2026-11-28 with `tools/perf_check.py` (re-runnable on the server: `python tools/perf_check.py`): **2,500
employees × 31 days** of synthetic data in a throwaway SQLite database; Pocket HRMS replaced by a local mock (so network
time is not included); one 4-core Linux container. Production is a Windows server: absolute numbers will differ.

| Step | Seconds | Note |
|---|---:|---|
| Pocket HRMS employee sync (first, all new) | 1.10 | 2500 employees |
| Pocket HRMS employee sync (repeat, unchanged) | 0.33 | content hash: nothing rewritten |
| Pocket HRMS attendance sync | 22.77 | 77,500 records, 31 days in one call |
| Pocket HRMS attendance sync (repeat, unchanged) | 5.62 | 15-minute job steady state |
| Module 1 day processing (one day) | 2.23 | average of 31 days; slowest 2.53s; 2500 employees |
| Command Centre summary | 0.74 | all KPIs, breakdowns, attention, checks |
| Module 1 day check against Pocket HRMS | 1.58 | 2500 people, identity + punches |
| Module 1 month-end generation | 42.30 | 31 days, archive + emails planned |
| API: Command Centre | 1.99 | HTTP 200, 8 KB |
| API: Staff directory (first page) | 0.14 | HTTP 200, 24 KB |
| API: Staff directory search | 0.15 | HTTP 200, 24 KB |
| API: Staff attendance, one day | 0.35 | HTTP 200, 1236 KB |
| API: Staff attendance, whole month | 4.87 | HTTP 200, 2473 KB |
| API: Head Office day insights | 0.13 | HTTP 200, 990 KB |
| API: Attendance report, whole month | 6.79 | HTTP 200, 845 KB |
| API: Data-quality report | 1.89 | HTTP 200, 523 KB |

Peak Python memory: 457 MB (whole run, all data in one process) · database file: 23 MB for a month at full scale.

## Findings and actions

| Finding | Action |
|---|---|
| Staff attendance for a whole month returned **38 MB** (77,500 rows) to the browser | **Fixed:** the list is capped (default 5,000, `limit` up to 20,000) with the true total and a notice; counts still cover every row. Now 2.5 MB |
| 15-minute attendance sync, steady state: 5.6 s for 5,000 unchanged records | acceptable (runs as a background task, never blocks the app); no change |
| Month-end generation 42 s | runs as the scheduled month-end job; when started from the Automation screen the request takes that long (CQ-02, known) — acceptable for 2–3 users |
| Attendance report for a whole month 6.8 s; Command Centre 2 s | acceptable for 2–3 users; not optimised without a demonstrated need |
| Day processing 2.2 s for 2,500 employees | fine |

No optimisation was made without a measurement showing a need (brief §14.6).
