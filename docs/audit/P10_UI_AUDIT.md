# P10 — page-by-page UI / UX audit and final polish

Date: 2026-11-28. Method: every menu page (34) opened as Administrator at **1440 px** (desktop) and **390 px** (phone) on
six weeks of synthetic data, with a screenshot, an **axe-core WCAG 2.1 AA** scan, browser console and API errors, broken
text ("undefined", "NaN", "null"), heading structure, horizontal overflow and touch-target size
(`tools/uat/page_audit.js`). Then each screenshot was reviewed by eye.

## Result

| Check (34 pages × 2 widths) | Before | After |
|---|---|---|
| axe WCAG 2.1 AA violations | **297 elements** (284 colour contrast on 13 pages, 13 invalid ARIA) | **0** |
| Broken text ("null") | 2 pages | 0 |
| Console / API errors | 0 | 0 |
| Horizontal overflow | 0 | 0 |
| Pages without a main heading | 0 | 0 |
| Touch targets under 24 px on phones | ≈ 700 | 32 — all hidden file inputs inside large drop boxes or inline links in sentences (both allowed by WCAG 2.5.8) |
| UAT walkthrough (18 journeys) | 18 / 18 | 18 / 18 |

## What was found and fixed (by page)

| Page | Finding | Fix |
|---|---|---|
| All pages | Two KPI tile styles (coloured side bars vs plain) | One tile style (`KpiCard` = Command Centre `.metric`); tone stays in the value |
| All pages | `--ok-fg` text 4.49:1, faint hint text 3.08:1 (below AA) | Tokens darkened to 7.1:1 and 4.9:1 |
| All tables | A second line in a cell (role, manager) ran into the first ("Hod OneHOD", "SL00001Ravi Manager") | Block elements inside cells stay on their own line |
| All notices | Mixed text and bold split into columns ("Payroll processing is / not / active") | Notice content in one body element |
| All pages (phone) | Buttons, sort headers, name links, checkboxes 15–20 px tall | ≥ 32 px on phones / touch screens |
| Command Centre | 11 tiles in an uneven grid, "Data sync" alone on a row | Two labelled groups: Workforce (4) and Head Office attendance (6, with change vs previous day); sync status stays in Data health |
| Daily overview (M1) | Gold ring and gold area fill (brand colour used as data) | Status colours for the ring, blue series for the trend |
| Insights, Reports, Sales day | Status pills and % colours below AA (2.8–3.3:1) | Accessible text colours for pills; AA-safe attendance colour scale (white text ≥ 4.5:1) |
| Bizom upload | Boxes wrapped 2 + 1 with native "Choose File" inputs | Three boxes in one row, "Choose or drop file" (drag and drop), same states as Module 1 upload |
| Location history import | Native file input, full-width grey button | Same picker style, normal button |
| Sales — Approve emails | Raw statuses ("PENDING", "HELD") | Plain words, same as Module 1 ("Waiting for approval", "Held" …) |
| Sales — Day insights | "1 people marked attendance" | Singular / plural |
| Automation | Two empty messages at once | One |
| Staff directory | Jargon subtitle; date pickers shown on tabs where they do nothing | Plain subtitle; attendance dates only on the Attendance tab |
| Employees, Staff directory, Attendance report (phone) | 6–9 filter selects pushed the list a screen down | Filters fold behind one "Filters (n active)" button on phones |
| Database viewer, Audit log | "null" shown | "—" (with "empty (NULL)" tooltip); audit details as "key: value" |
| Analytics charts | `<g aria-label>` without a role (invalid ARIA) | `role="img"` |

## Not changed on purpose

- Business logic, counting rules, emails and APIs — P10 is presentation only (backend suite unchanged: 323 passed).
- Field-sales "warning signs" wording ("for checking, not proof") and HR-facing explanations — kept as approved.
- Pages that passed every check and read well (Analytics, Sync centre, Data reports, Users, Settings) — not rebuilt for
  the sake of it.

## How to re-run

`tools/uat/README.md` (synthetic data + server), then in a folder with `npm install axe-core@4`:
`node tools/uat/page_audit.js <out-dir>` → `report.json` and screenshots.
