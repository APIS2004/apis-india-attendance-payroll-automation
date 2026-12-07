# Employee category and attendance-source mapping audit

Checked 07-Dec-2026 against the live Pocket HRMS master (API) and the production database (read-only copy).

## The model

Two separate dimensions, never inferred from each other:

| Dimension | Values | Where it comes from |
|---|---|---|
| `employee_category` | HO, PLANT, SALES | Pocket HRMS `Category` (Head Office, Plant, Sales), as HR maintains it |
| `attendance_source` | POCKET_HRMS, BIZOM | HO and Plant: Pocket HRMS. Sales: Bizom, **except** the Sales people listed in Command Centre settings (`pocket_sales_codes`), who sit in the Head Office and punch in Pocket HRMS |

The exception list is stored in the database (AppSetting `command_centre`), edited on the Command Centre by someone with
MANAGE_SETTINGS, validated against the Pocket HRMS master, and never kept in this public repository. Today it holds the
four people named in the brief; all four are Live in Pocket HRMS with category Sales.

| Who | Category | Source | Counted in |
|---|---|---|---|
| Head Office employee | HO | POCKET_HRMS | Head Office |
| Plant employee | PLANT | POCKET_HRMS | Plant |
| Sales employee | SALES | BIZOM | Field Sales |
| Sales employee on the exception list | SALES (kept in Pocket HRMS) | POCKET_HRMS | Head Office, at the main Head Office location |

Nobody is assigned a category by the app. A person without a category stays "Not set" and is listed.

## Findings (Live people, 733)

| Check | Result |
|---|---|
| Category counts | Sales 551, Head Office 93, Plant 88, other 1 |
| Category outside the three | 1 (a test record): shown as a placeholder in the Action inbox |
| Duplicate codes among Live | 0 (one historic code exists in two cases, both inactive) |
| Code prefix vs category | Head Office: 84 HO-, 8 NA-, 1 other; Plant: 88 RK-; Sales: 547 SL-, 2 CAND-, 1 RK-, 1 HO- |
| Exception-list people | 4 of 4 found, Live, category Sales |
| Exception person also in a Bizom file | **1 on the latest Bizom day (29-Nov)**: was counted in Field Sales and Head Office. Fixed (see bug report) |
| Bizom codes not Live in Pocket HRMS (29-Nov) | 3 |
| Pocket Sales (minus exceptions) absent from the 29-Nov Bizom file | 10 of 547 |

The prefix mismatches (an RK- and an HO- code in Sales, CAND- records) are listed for HR to confirm: the app does not
move anyone between categories on its own.

## Location normalisation

`source_location` is what Pocket HRMS sends and is stored unchanged. Grouping uses a canonical form: case, spaces and
punctuation are ignored, and verified misspellings map through `command_centre.live.LOCATION_ALIASES`
(today: SAHAANPUR -> SAHARANPUR, 4 and 5 Live people). The Action inbox keeps showing the variant as a spelling check
until HR corrects it in Pocket HRMS. A new pair is added only after HR confirms both names are one place.

## Missing organisational data

HOD blank for 14 Live people, location blank for 167. They are grouped as "Not set" and shown, never guessed.
