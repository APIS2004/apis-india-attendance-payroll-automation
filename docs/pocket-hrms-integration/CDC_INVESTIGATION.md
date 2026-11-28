# Pocket HRMS — change data capture (CDC) investigation

Date: 2026-11-28. Question: can the application fetch only what changed, instead of polling?

## 1. Evidence

| Capability | Employee Master API | Attendance API | Evidence |
|---|---|---|---|
| Public API documentation | **NOT FOUND** | **NOT FOUND** | Web search returned no Pocket HRMS developer documentation |
| Date range (`FromDate` / `ToDate`) | not applicable | **VERIFIED** — `?FromDate=YYYY-MM-DD&ToDate=YYYY-MM-DD` returns that range | `ATTENDANCE_FIELD_MAPPING.md` (2026-11-26 run, 698 rows) |
| Field selection (`EmployeeFields`) | **VERIFIED to exist** — unknown field tokens return 400 "none of the EmployeeFields tokens are configured for this company" | — | `EMPLOYEE_MASTER_MAPPING.md` §2 |
| `UpdatedSince` / `ModifiedAfter` / `LastModified` filter | **NOT VERIFIED** | **NOT VERIFIED** | not documented; not yet probed on the server |
| Last-modified field in records | **NOT FOUND** (no such field among the returned fields) | **NOT FOUND** | field lists in the mapping documents |
| Pagination / delta tokens | **NOT FOUND** — one array per call (2,469 employees in one response) | **NOT FOUND** | mapping documents |
| Webhooks / event notifications | **NOT FOUND** | **NOT FOUND** | nothing in the responses or any document |
| Rate limits | **NOT VERIFIED** | **NOT VERIFIED** | not documented; no 429 seen |

## 2. Conclusion

No officially supported CDC, delta or webhook mechanism is available. The fallback in the brief is used:
**automatic synchronisation every 15 minutes** (implemented in phase P2, `integrations/pockethrms/autosync.py`):

- **Attendance** is fetched incrementally by date — only yesterday and today, every 15 minutes from 07:00 to 22:00 IST
  (`FromDate`/`ToDate`, the one verified narrowing parameter).
- **Employee master** is fetched in full about hourly (no narrowing parameter exists) and changes are detected on our side:
  each record's normalised content is hashed (`raw_hash`); only new / changed / missing / returned records are written, and
  each change is stored with old and new values in `pocket_change`. This is application-side change capture.
- Overlap is prevented by one cross-process lock; a failed or partial response changes nothing (see `DATA_ARCHITECTURE.md`).
- Volume: about 110 API calls a day (vs about 1,440 with the earlier 2-minute loop).

## 3. How to verify further (on the server, read-only)

`tools/pocket_hrms_probe.py` sends GET requests and prints only structure:

```powershell
.\.venv\Scripts\python.exe tools\pocket_hrms_probe.py employee --env-file .env
.\.venv\Scripts\python.exe tools\pocket_hrms_probe.py employee --env-file .env --param UpdatedSince=2026-11-27
.\.venv\Scripts\python.exe tools\pocket_hrms_probe.py employee --env-file .env --param ModifiedDate=2026-11-27
```

If a filter is honoured, the record count drops sharply compared with the unfiltered call; if it is ignored, the count is
the same. Only a parameter confirmed this way (or in Pocket HRMS's own documentation) may be used. Ask Pocket HRMS for
their API document, rate limits and whether webhooks exist.
