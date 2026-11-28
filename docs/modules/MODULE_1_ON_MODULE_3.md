# Module 1 on Module 3 — checking the uploaded day against Pocket HRMS (phase P6)

Date: 2026-11-28. Decisions: **D1** (Pocket HRMS is the authoritative identity) and **D2** (Module 1 keeps the uploaded
Attendance Summary / Permission / On Duty files as its calculation input, because the API has no shift, leave or permission
data).

## What changed

Module 1 now reads Pocket HRMS through the central workforce service (`workforce/`) to **check** each stored day.
It does **not** take its counting, statuses, recipients or emails from Pocket HRMS:

| Unchanged by design (D2) | New (read-only) |
|---|---|
| statuses, attendance %, late / early, half day, leave, on duty | identity check of the day's people vs the Pocket HRMS employee master |
| recipients (team lead / HOD routing overlay, `employee` table) | punch check of the file's first / last punch vs the Pocket HRMS attendance API |
| Excel, dashboards, email content | Insights card "Check against Pocket HRMS", CSV export, Command Centre item |

A golden test (`tests/integration/test_m1_reconcile.py::test_module_1_outputs_identical_with_and_without_pocket`) processes
the same day before and after Pocket HRMS data exists and requires identical rows, insights, recipients, subjects and email
bodies.

## Rules (`daily/reconcile.py`)

Join key: the employee code, trimmed and upper-cased (the same rule in every module). Names are never used to match.

Identity:

| Kind | Rule |
|---|---|
| `NOT_IN_POCKET` | code not in Pocket HRMS |
| `INACTIVE_IN_POCKET` | in Pocket HRMS but not active there, or no longer returned by it |
| `NAME` | the file's name differs (case and spacing ignored) |
| `DEPARTMENT` | the department used for the day (routing master) differs |
| `CATEGORY` | the file's category (unit) differs |

Punches (same date in the Pocket HRMS attendance API):

| Kind | Rule |
|---|---|
| `MATCH` | same first and last punch (a single punch on both sides counts as the same) |
| `IN_DIFFERS` / `OUT_DIFFERS` / `BOTH_DIFFER` | times differ; the difference in minutes is shown |
| `ONLY_IN_FILE` / `ONLY_IN_API` | one side has a punch, the other none |
| `NOT_IN_API` | no API record for that person and day |

Comparison is exact to the minute; no tolerance is invented. People the API has for the day but the file does not are
counted separately (`api_only`), because the file may leave some categories out.

If Pocket HRMS has no employee master yet, or no attendance for that date (attendance is synchronised for yesterday and
today only), the section says "check skipped". Nothing is guessed. All items are data-quality items, never labelled as misconduct.

## Where HR sees it

| Place | What |
|---|---|
| Insights → "Check against Pocket HRMS" (`/insights?date=…#reconcile`) | both checks, CSV export |
| `GET /api/v1/days/{date}/reconciliation?format=json\|csv` | permission VIEW_INSIGHTS |
| Command Centre → HR attention | "Punches differ from the Pocket HRMS API" for the latest day |

Master-level differences (local routing master vs Pocket HRMS, for everyone) remain in the Command Centre's data-health
checks (`workforce.conflicts()`).

## Needs validation with real data

- How often real file punches differ from the API, and whether differences are minute-rounding or real. Review the first
  real day's list before acting on it.
- Whether the file's Category values are spelt exactly as Pocket HRMS's.

## Tests

Backend: `tests/integration/test_m1_reconcile.py` (5). Frontend: `src/pages/ReconciliationCard.test.tsx` (2).
