# Module 2 — three-report completeness and Pocket HRMS matching (phase P5)

Date: 2026-11-28. Decisions: **D3** (a Bizom day with fewer than three reports is saved as *incomplete* and prepares no
emails) and **D1** (Pocket HRMS is the authoritative employee master).

## 1. Three-report completeness (D3)

A Bizom day is **complete** only when all three reports of the same day are supplied:

| Report ID | Report | Used for |
|---|---|---|
| 20447 | Attendance report | status, attendance time, time in market, KM (always required to read the day) |
| 4218 | Attendance & EOD report | day-end checks, attendance / day-end locations |
| 6472 | Call Variance report | outlet-visit checks, the day map |

| Situation | What happens |
|---|---|
| All three reports | Day counted, warning signs, emails planned (unchanged behaviour) |
| 20447 plus one or none of 4218 / 6472 | Day **saved and counted**, marked `complete: false` with `missing_reports`; **no emails are planned**; the day page shows an "Incomplete day" banner; the Command Centre lists the missing reports |
| No 20447 | Refused, as before (the day cannot be read without it) |
| Re-upload of an **incomplete** day | Recounted automatically — no "Replace" needed |
| Re-upload of a **complete** day | Needs "Replace", as before (409 otherwise) |

Scheduled inbox job (`sales/jobs.py`): an incomplete day returns status **PARTIAL** and sends the alert "Bizom report(s)
missing". The raw files **stay in the inbox** until the day is complete (unchanged files are not recounted on the next run);
once the missing report arrives the day is completed, emails are planned, and the raw files are deleted as before.

Days stored before this rule carry no `complete` flag; they are judged by the files recorded on the upload.

Summary fields added to each day: `reports` (`{"20447": true, "4218": true, "6472": false}`), `missing_reports`, `complete`.

## 2. Matching Bizom employees to Pocket HRMS

`sales/pocket_match.py`. For every person of the day, the Bizom employee code (upper-cased, the only join key — names are
never used to match) is looked up in the Pocket HRMS employee master:

| Outcome | Rule |
|---|---|
| `MATCHED` | in Pocket HRMS, active, category Sales |
| `NOT_SALES_CATEGORY` | in Pocket HRMS and active, but the category is not Sales |
| `INACTIVE_IN_POCKET` | in Pocket HRMS but not active (status other than Live, or no longer returned by Pocket HRMS) |
| `NOT_IN_POCKET` | code not in Pocket HRMS |
| `NAME_DIFFERS` | matched, but the Bizom name differs from Pocket HRMS (information only, still counted as matched) |

- **Nobody is dropped.** Every non-match is kept with its reason in the day's summary (`pocket_match`) — the exception queue.
- Matching **does not change** Module 2's counting, statuses, warning signs or emails: routing emails still come from the
  field-sales staff list, which Pocket HRMS does not hold. A golden test checks the same day gives identical counts, rows and
  emails with and without Pocket HRMS data (`tests/integration/test_sales_p5.py`).
- If Pocket HRMS has not been synchronised yet, matching is skipped and says so (`available: false`); nothing is guessed.
- These are data-quality items for HR to correct in Pocket HRMS or Bizom — never labelled as fraud.

Where HR sees it:

| Place | What |
|---|---|
| Day insights → "Pocket HRMS match" (`/sales/day?date=…#pocket`) | counts and the exception list, CSV export |
| `GET /api/v1/sales/days/{date}/pocket-exceptions?format=json\|csv` | the exception queue (permission VIEW_INSIGHTS) |
| Command Centre → HR attention | "Sales employees not matched to Pocket HRMS" with source, rule, date and link |

## 3. Needs validation with real data

- The share of real Bizom codes that match Pocket HRMS codes (format, leading zeros, prefixes) — check the first real day's
  exception list before relying on it.
- The exact Pocket HRMS category value used for field sales ("Sales" assumed from the employee master mapping; adjust
  `SALES_CATEGORY` in `sales/pocket_match.py` if APIS uses another value).

## 4. Tests

`tests/integration/test_sales_p5.py` (7 tests): partial day saved without emails then completed; days stored before the
rule; inbox keeps files until complete; all five matching outcomes and nobody dropped; golden check (counts / emails
unchanged); exception API (JSON, CSV, 404, 422) and the Command Centre attention item; matching skipped when Pocket HRMS is
empty. Frontend: `src/sales/p5.test.tsx` (3 tests).
