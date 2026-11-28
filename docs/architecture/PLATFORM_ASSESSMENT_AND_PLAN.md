# APIS HR MIS — Platform Assessment and Implementation Plan

Status: **approved 2026-11-28** — D1–D4 chosen by APIS as recommended; D5–D7 proceed with the recommended defaults. Implementation follows the phases in §5.
Evidence: code on `main` at `c0422de`, the verified Pocket HRMS mappings in `docs/pocket-hrms-integration/`, and the earlier
audits in `docs/repository-intelligence/` and `docs/devops/`. Markers: `VERIFIED` (read in code / measured), `INFERRED`,
`NOT VERIFIED` (needs production data or a person).

---

## 1. What exists today

| Module | Where | State |
|---|---|---|
| **M1 Head Office attendance** (Pocket HRMS *file* exports → counting rules → routing → emails/Excel/dashboards, monthly, cleanup) | `daily/`, `api/routers/{daily,mail,employees,reports,automation,settings,overview,database}.py`, `frontend/src/pages/*` | Working, well tested (VERIFIED) |
| **M2 Field Sales attendance** (Bizom 20447 / 4218 / 6472 uploads → statuses, warning signs, GPS/selfie/ML, routing, emails) | `sales/`, `api/routers/sales.py`, `frontend/src/sales/*` | Working, well tested (VERIFIED) |
| **M3 Staff & Employee Management** (Pocket HRMS API → `pocket_employee`, `pocket_attendance`, directory, profile, KPIs) | `integrations/pockethrms/`, `api/routers/staff.py`, `database/models/staff.py`, `frontend/src/pages/StaffManagementPage.tsx` | New on `main`, deployed; CI green; **not consumed by M1 or M2** (VERIFIED: no imports outside its router) |
| **M4 Payroll** | — | Not started (correct for this phase) |

Full suite on `main`: 252 backend tests pass (+1 Windows-only test), 24+ frontend tests, CI green.

## 2. Inventory of problems

### 2.1 Data architecture — the core issue
**Three employee masters exist side by side** (VERIFIED):

| Table | Filled from | Holds |
|---|---|---|
| `employee` (M1) | HR's routing workbook | name, department, HOD name **and HOD email**, **team-lead email (Sub split ID)**, reporting manager, `also_to`, `routing_issue`, Left status |
| `sales_employee` (M2) | HR's field-sales staff list | name, designation, zone, HQ, **manager / ASM / zonal / HOD names and emails**, holiday state, Left status |
| `pocket_employee` (M3) | Pocket HRMS API (auto) | code, names, department, designation, grade, category (Head Office / Plant / Sales / AONE), location, city, state, cost centre, HOD **name**, `EmpStatus`, joining/confirmation/resignation dates, work email |

Name, department, designation and status therefore exist up to three times and can disagree.

**Pocket HRMS cannot replace the other two on its own** (VERIFIED in `EMPLOYEE_MASTER_MAPPING.md`): it has **no** reporting
manager, manager email, HOD email, Sub split ID or team lead — those fields return "not configured for this company". Every
email both modules send is routed by exactly those emails. → Pocket HRMS can be the authority for **who an employee is**,
but the **routing data must stay local** (keyed by employee code).

**Pocket HRMS attendance cannot replace M1's input on its own** (VERIFIED in `ATTENDANCE_FIELD_MAPPING.md`): the API gives
punches and hours but **no shift, no leave type, no permission, no on-duty, no present/absent verdict**. M1's approved rules
depend on all of these (absent vs not-tracked = shift; leave codes; permission windows excuse lateness; WFH/OD). Feeding M1
from the API would silently change attendance results — forbidden by the brief.

### 2.2 Module 3 implementation risks (VERIFIED in code)
- Sync runs **inside the web process** every **2 minutes** (`integrations/pockethrms/autosync.py`, started from `create_app`):
  full employee master + 2 days of attendance → ~1,440 API calls/day (720 ticks × 2), unknown Pocket HRMS rate limits, SQLite write
  contention with the 09:30 / 10:00 jobs, and a process-local lock only (the `main.py pocket-sync` CLI can run at the same time).
- Every unchanged employee row is rewritten (`synced_at`) every 2 minutes (~2,468 writes per tick) and one `pocket_sync_run`
  row per sync type is added per tick (~1,440 rows/day, no pruning).
- Changed employee details **overwrite** the previous values — no change history (contrast: M1's `employee_change`).
- Case-duplicate codes (`SL00157` / `sl00157`) are merged silently into one record (NOT VERIFIED that they are one person).
- Sync errors are only logged; no alert path (the existing job-alert email is not used).

### 2.3 UI / UX (measured in `frontend/src`)
- **Two separate application shells** (`components/Layout.tsx` for M1, `sales/SalesLayout.tsx` for M2) behind a module chooser
  page; M3 was added as an item **inside M1's "Setup" menu** — the modules are visually and structurally mixed.
- 67 distinct hex colours in CSS + 26 more hard-coded in TSX; 41 inline `style={{…}}` props; 40 distinct font sizes;
  18 distinct border radii; only 30 design tokens; gradients (6), glass blur (2), decorative animations (4 keyframes).
- KPI/tile components re-implemented in several pages instead of the shared `components/ui.tsx`.
- Emailed dashboards use their own kit (`daily/templates/_apis_kit.*`) — separate from the web UI (acceptable: they are
  standalone files), but the palette differs.

### 2.4 Carried over from earlier audits (still open)
SEC-02 (app served directly over HTTP on the LAN at `:8000`, outside IIS/TLS), SEC-04 (permission mismatches in M2), SEC-05
(no audit log in M2), CQ-01 (emails sent inside DB transactions), CQ-02 (long work inside HTTP requests), CQ-03 (cleanup
leaves `onduty_path`/superseded rows), CQ-13 (month-end tasks fire daily). Process: `main` received direct pushes and a
manual production deployment; `develop` is behind `main`.

### 2.5 Bizom (M2) versus the brief
- The three reports are already handled: named boxes for 20447 (Attendance), 4218 (Attendance & EOD), 6472 (Call Variance),
  recognised by columns, a wrong file in a box is refused (VERIFIED). **Today only 20447 is mandatory**; 4218 and 6472 are
  optional. The brief requires all three. → decision D3.
- Bizom employee codes are matched to HR's field-sales staff list, **not** to Pocket HRMS. Unknown codes are counted
  `in_master = False` and reported, not discarded (VERIFIED).
- No real Bizom files are in the repository (correct — they hold personal data); report column mappings can only be
  re-verified with files on the server (NOT VERIFIED here).
- M2's existing warning signs (GPS, selfies, ML risk) were built on earlier explicit requests and are working features; the
  brief says not to invent fraud rules — they are **kept, not extended** (decision D5).

## 3. Target architecture

```
 POCKET HRMS (API)            HR WORKBOOKS (local)               BIZOM (manual uploads)
 Employee Master  Attendance   Routing workbook / staff list      20447   4218   6472
       |             |                  |                            |      |      |
       +------+------+                  |                            +------+------+
              v                         v                                   |
      integrations/pockethrms    routing overlay (local, keyed by code)     |
              |                         |                                   |
              +------------+------------+                                   |
                           v                                                |
            workforce/  (NEW: one read service for everyone)                |
            - Person: identity + org from Pocket HRMS (authoritative)       |
            - Routing: emails / Sub split / managers from the overlay       |
            - Classification: Pocket "Category" (Head Office/Plant/Sales/AONE)
            - Punches: Pocket attendance (reference + reconciliation)       |
                           |                                                |
         +-----------------+------------------+-----------------------------+
         v                 v                  v
   M1 daily/            M2 sales/          M4 payroll (future: reads workforce/ only)
   (counting rules     (Bizom engine,
    unchanged; reads    reads workforce/
    workforce/ for      for identity +
    identity)           exception queue)
```

Rules: one identity source (Pocket HRMS `Code`, normalised upper-case); local data holds **only** what Pocket HRMS does not
have (routing emails, Sub split ID, routing issues, holiday state); every value shown carries its source; history is kept.

## 4. Decisions (approved 2026-11-28)

| # | Decision | Recommendation |
|---|---|---|
| D1 | Employee identity authority | Pocket HRMS for code, name, department, designation, category, location, HOD name, status, dates. The M1 and M2 masters are reduced to **routing overlays** (emails, Sub split ID, managers, routing issue, also-to, holiday state) keyed by code; their own name/department/status become read-only fall-backs for codes Pocket HRMS does not know, shown as conflicts for HR |
| D2 | M1 attendance input | **Keep** the Attendance Summary / Permission / On Duty uploads as M1's calculation input (the API lacks shift/leave/permission). Use the API for a **reconciliation view** (file vs API punches) and ask Pocket HRMS whether an endpoint with leave/shift exists |
| D3 | Bizom completeness | Require **all three** reports before a day counts as complete; allow saving a partial upload as **"incomplete — emails not prepared"** (never a successful submission) |
| D4 | Pocket HRMS sync schedule | Move out of the web process into a scheduled job with a cross-process lock: employee master every 60 min (and on demand), attendance every 15 min during 07:00–22:00 IST; keep change history; prune run logs after 30 days |
| D5 | M2 warning signs | Keep as they are (existing, tested, requested earlier); no new rules |
| D6 | Navigation | One shell, sidebar groups: Overview · M1 Attendance Automation · M2 Sales Attendance · M3 Staff & Attendance · M4 Payroll (coming soon) · Administration. The module chooser page is retired; all existing URLs keep working |
| D7 | Release process | Each phase = PR into `develop`, CI green, review; `develop` → `main` (= production deploy) only with your approval |

## 5. Phased implementation plan

Each phase is one PR into `develop` with tests; nothing reaches `main` (production) without approval.

| Phase | Scope | Main deliverables | Regression guard |
|---|---|---|---|
| **P1 Foundations** | docs + safety | `docs/architecture/*`, `docs/modules/*`, this plan; fast-forward `develop` | — |
| **P2 Module 3 data platform** | backend | `workforce/` service (person, routing overlay, classification, punches); sync → scheduled job + cross-process lock + change history (`pocket_employee_change`, migration) + changed-rows-only writes + run-log pruning + failure alerts; duplicate-code review list instead of silent merge | sync + service tests; full suite |
| **P3 Unified shell + design system** | frontend | design tokens (colour, type scale, spacing, radius), one `AppShell` with module groups, shared `PageHeader/KpiRow/DataTable/FilterBar/EmptyState/ErrorState`, M4 "coming soon" page, no gradients/glass/decorative animation; every existing route preserved | existing 24 + new frontend tests; route snapshot |
| **P4 Module 3 UI** | frontend+API | Staff directory/profile on the new shell; Attendance Data Center (daily, monthly, by department / location / HOD, missing attendance, punches, source labels); workforce classification view; data-quality page (conflicts M1/M2 vs Pocket HRMS, unmatched, duplicates) | API + UI tests |
| **P5 Module 2 on Module 3** | backend+UI | Bizom codes matched to Pocket HRMS (category Sales) with exception queue for unmatched; three-file completeness (D3) with clear missing-file status and upload history; staff list → routing overlay | golden tests: same counts/emails on existing synthetic data |
| **P6 Module 1 on Module 3** | backend+UI | identity/org from Pocket HRMS via `workforce/`; routing overlay unchanged; file-vs-API reconciliation report; counting rules **untouched** | golden tests: identical statuses, totals, recipients and email content before/after |
| **P7 Quality & security** | all | fix SEC-02/04/05, CQ-01/02/03/13; performance checks on 2,500 employees × 31 days; `docs/quality/*` | full suite + new tests |
| **P8 Validation & release** | all | end-to-end run on staging (synthetic data), test-mode emails only, final report, `docs/operations/*`; release PR to `main` on your approval | everything |
| **M4** | docs only | `docs/modules/MODULE_4_FUTURE.md`: required inputs (identity, joining/leaving dates, grade, attendance days, leave) and the `workforce/` interface it will use | — |

Golden tests (P5/P6) are the key safety net: before any change, the current outputs for the synthetic test days (statuses,
counts, recipients, subjects, attachments) are recorded; after the change they must be identical unless a difference is
explicitly approved.

## 6. What I cannot verify from this environment

- Real Bizom file layouts and real Pocket HRMS data (no server access; files and data are personal data). Verification uses
  `tools/pocket_hrms_probe.py` on the server and anonymised structure summaries.
- Pocket HRMS rate limits and whether other endpoints (leave, shift, reporting manager) exist — question for Pocket HRMS.
- Whether `SL00157` / `sl00157` are one person — question for HR.
