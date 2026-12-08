# Data synchronisation (Pocket HRMS → application)

## Method: scheduled polling, because no CDC is supported

`docs/pocket-hrms-integration/CDC_INVESTIGATION.md`: no webhooks, change events, delta tokens, pagination or "modified
since" filter were found. The fallback in the brief is used: **automatic synchronisation every 15 minutes**, optimised.

| | Employee master | Attendance |
|---|---|---|
| When | when the last successful master sync is ≥ 55 min old (≈ hourly) | every 15-minute run, 07:00–22:00 IST |
| What | full list (no narrowing parameter exists) | yesterday + today only (`FromDate` / `ToDate`) |
| Change detection | content hash per employee: unchanged rows are not rewritten; new / changed / missing / returned recorded in `pocket_change` | per code + date upsert; changed punches recorded in `pocket_change` |
| API calls / day | ≈ 24 | ≈ 60 (≈ 110 in total, vs ≈ 1,440 with the earlier 2-minute loop) |

Phase P11 adds two more to the same job and lock: **day status** (Get Attendance, yesterday + today, after the punches,
07:00–22:00 IST, ≈ 60 calls a day) and the **holiday calendar** of the current year (Get Holidays, once a day). Day-status
changes are kept in `pocket_change` (entity `DAY_STATUS`); a holiday no longer returned keeps its row with `missing_since`.

**Re-fetching past days.** Yesterday + today only means a day whose last fetch ran before it ended (a weekend, a stopped
server, a leave approved later) keeps an unfinished copy: missing out-punches, "Absent" for people who came in. So:
- once a day the job re-fetches the **7 days before yesterday** (punches, then day status; `catch_up` in the job's output);
- API mode re-fetches a day before it **builds** it, and its page has **Re-fetch this day from Pocket HRMS** for a comparison
  (`POST /v1/api-mode/refetch`);
- any range by hand: `main.py pocket-sync --from 2026-12-03 --to 2026-12-05` (at most 93 days; exit 4 while another sync runs).
All share the `pocket_sync` lock (`integrations/pockethrms/refetch.py`).

Job: `main.py pocket-sync` (`integrations/pockethrms/autosync.py`), registered by `deploy/scripts/register_pocket_sync.ps1`
(every 15 minutes, least-privilege account). The web application does **not** run a sync thread, so the interactive app is
never blocked by a sync.

## Reliability

- **One sync at a time:** cross-process lock `pocket_sync`, shared by the scheduled job and "Sync now" (409 while busy).
- **Idempotent upserts** keyed by code (and date); re-running a sync changes nothing that did not change.
- **A failed request never deletes or invalidates stored records.** Employees no longer returned get `missing_since`;
  nothing is deleted. A partial response (< 50 % of known) marks nobody missing.
- **Statuses:** SUCCESS, PARTIAL, FAILED, with error kinds `AUTH_FAILED`, `TIMEOUT`, `NETWORK_ERROR`, `SERVER_ERROR`,
  `INVALID_RESPONSE`, `EMPTY_RESPONSE` (`pocket_sync_run.error_kind`).
- **Retries:** timeouts, network errors, 429 / 5xx (see `POCKET_HRMS_API_INTEGRATION.md`).
- **Run log** kept 30 days; change history kept.
- **Monitoring:** `main.py monitor` alerts on stale data (no successful sync in the expected time), a rejected token and
  partial responses.

## Where it is visible

Sync Centre (per-API status, last / next / last attempt, counts, duration, last error, history, Sync now), Reports → Data
sync & quality (sync report, Excel), Command Centre system health and HR attention.

## Reconciliation

Module 1 days are checked against the API (identity and punches, `daily/reconcile.py`); Bizom people are matched to the
master (`sales/pocket_match.py`); local routing masters are compared with Pocket HRMS (`workforce.conflicts()`). All are
listed in the data-quality report.

## Head Office routing master from Pocket HRMS

Employees come from Pocket HRMS and are mapped into the Head Office routing master (`workforce/ho_automap.py`), once HR
switches it on in Routing master, Employees (**Employees from Pocket HRMS**: preview, then **Switch on and map now**).
After every employee sync (scheduled or Sync now): people of the Module 1 categories (API mode's, else Head Office and
Plant) are added; name, department, date of joining, HOD and reporting manager follow Pocket HRMS when it has a value
(read-only in the editor); leavers are marked Left and returners restored. Pocket HRMS has no HOD email, Sub split ID or
"Also send to", so those, and any field it leaves blank, stay HR's and are filled with **Edit**. The Excel import and
"Add employee" are off while mapping is on. Changes are in each employee's history, by "Pocket HRMS".

## Measured cost (P7c)

See `docs/quality/PERFORMANCE.md` for 2,500 employees × 31 days.
