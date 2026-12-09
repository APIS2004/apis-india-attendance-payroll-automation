# Workforce360: first cut

Workforce360 is the workforce and manpower module of the HR Command Centre. The full specification covers 18 areas
(workforce master, contractors, deployment, shifts, attendance, hours, overtime, incentives, budget, cost, productivity,
planning, approvals, MIS and AI). This first cut is built **only on the data APIS has today** and is meant to grow
release by release as the business inputs in [BUSINESS_DECISION_REGISTER.md](BUSINESS_DECISION_REGISTER.md) arrive.

## What it uses

| Source | What it gives |
|---|---|
| The plant's daily working-hours sheet ("Daily Incentive Data", Excel or CSV) | One row per person per date: department, name, employee number, designation, shift time, shift hours, extra hours, total working hours, remark |
| Pocket HRMS employee master (already synced) | Whether an employee number belongs to an on-roll employee |

## Screens (menu section "Workforce360")

| Screen | Path | Permission | What it shows |
|---|---|---|---|
| Workforce overview | `/workforce360` | VIEW_INSIGHTS | People, on-roll versus not in Pocket HRMS, worker-days, shift / extra / total hours, people per day, departments, extra-hour bands, top extra hours, shifts, designations, alerts, open business inputs |
| Hours register | `/workforce360/register` | VIEW_INSIGHTS | Every sheet row with standard department, employment type and checks; filters by month, department, type, check, date, name |
| Workforce master | `/workforce360/workers` | VIEW_INSIGHTS | One row per employee number with its Workforce ID; profile with Pocket HRMS details, month totals, department history and rows |
| Data checks | `/workforce360/checks` | VIEW_INSIGHTS (names: MANAGE_SETTINGS) | Each check with rows and people; standard department and designation names |
| Sheet import | `/workforce360/import` | VIEW_INSIGHTS (upload: UPLOAD_AND_SEND) | Preview (nothing saved), import, replace dates, import history |

## Rules

* **Nothing is corrected silently.** Values are stored as written. Every doubt becomes a flag on the row.
* **Employment type is never guessed from the number.** A number found in Pocket HRMS (exact, or the same letters and
  number with other leading zeros when only one code fits) is `ON_ROLL`. Every other number is `NOT_IN_POCKET` until the
  contract worker register (D01) confirms it.
* **Workforce ID** (`WF-000001`) is given to each employee number the first time it is seen. The sheet's number is kept
  next to it. A plant part is added when plants are defined (D11).
* **Departments and designations** are grouped by spelling, ignoring capitals and spaces (`Quality` = `QUALITY`). Each
  group gets a proposed standard name that HR confirms or renames on Data checks. Two spellings with the same standard
  name are reported together. Names apply to every month at once. Nothing is mapped automatically beyond capitals and
  spaces (for example `Wed` stays `Wed` until HR decides).
* **Hours are shown as reported.** No incentive, overtime or cost figure is calculated until D06 to D10 are approved.
* **Imports**: the same file twice is refused. Dates already loaded are only replaced when the user ticks "Replace these
  dates". The older rows stay in the database (`is_current = false`), so nothing is deleted.

## Data checks

| Flag | Meaning |
|---|---|
| NO_ID | No employee number |
| DUPLICATE_DAY | The same employee number more than once on one date |
| ID_MANY_NAMES | One employee number written with different names |
| NAME_MANY_IDS | One name with different employee numbers (information only: two people may share a name; never merged) |
| TOTAL_IS_EXTRA | Total working hours equal the extra hours (shift hours not added) |
| TOTAL_MISMATCH | Total working hours are neither shift + extra nor extra alone |
| HOURS_NOT_NUMBER | Shift, extra or total hours is not a number |
| SHIFT_UNCLEAR | The shift time could not be read as "start to end" |

Shift text without AM / PM is read on a 12-hour clock: an end at or before the start is the same time in the afternoon
(`08:00 to 06:00` = 08:00 to 18:00, 10 hours). The span is stored for information. It is not checked against the hours
until the shift master (D05) exists.

## Tables (schema `hr`)

| Table | Row |
|---|---|
| `wf_import_batch` | One upload: file name and hash, period, rows, rows with checks, rows replaced, people, who and when |
| `wf_hours_entry` | One sheet row as written, with parsed shift start / end / span, flags and `is_current` |
| `wf_worker` | One employee number: Workforce ID, name, employment type, Pocket HRMS code, first / last seen |
| `wf_label_map` | Standard name and confirmed flag per department / designation spelling |

Migration `0036_workforce360` adds them (additive only). APISIQ can read them (catalogue area "Workforce360").

## API (`/api/v1/workforce360`)

`GET overview`, `GET entries`, `GET workers`, `GET workers/{workforce_id}`, `GET checks`, `GET labels`, `PUT labels`,
`GET imports`, `POST import/preview`, `POST import`, `GET decisions`. Imports and label changes are written to the audit
log (counts only).

## Next steps

Each business input unlocks a further piece (see the register). In order of value:

1. Contract worker register and contractor list (D01 to D03): contractor master, confirmed employment type.
2. Department / process / line lists and shift master (D04, D05): organisation master and shift-wise views.
3. Incentive and OT rules (D06 to D08): validated incentive hours and the OT register.
4. Budget and cost sources (D09, D10): budget versus actual.
