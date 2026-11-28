# Analytics & forecast (phase P9)

Reports → **Analytics & forecast** (`/analytics`). Every number comes from data the modules already stored; nothing is
estimated except the clearly labelled projection below.

## What is on the page

One filter row scopes everything below it: **period** (30 / 90 / 180 days, 12 months), **area** (Head Office, Field
sales, Workforce) and, for Head Office, **scope** (whole company, a category or one HOD).

| Area | Charts and figures | Source |
|---|---|---|
| Head Office | average attendance, absent / late / missing punches per day — each compared with the previous period of the same length; attendance % by day (click a day → its Insights); by weekday; absent and late per day; HOD × day heat-map (click a cell → the absent people); best and lowest day; next-working-day projection | Module 1 day summaries (`day_upload.insights`) |
| Field sales | average attendance, absent and "need checking" per day vs the previous period; incomplete days; attendance % by day (click → Day insights); by weekday; projection | Module 2 day summaries (`sales_day_upload.summary`); off days left out |
| Workforce | active employees; joiners and leavers by month; headcount at month end; active workforce by category; share of employees with a known joining date | Pocket HRMS master (`date_of_joining`, `last_working_date`, category) |

Every chart has a **Chart / Table** switch (the table can be exported to CSV), a hover **and** keyboard tooltip
(focus the chart, ←/→), and values written on the marks where they fit. Colours: one blue for single series, blue /
orange for two series, one blue ramp (light = low, dark = high) for the heat-map — validated for colour-blind
separation; values never depend on colour alone.

## Projection (forecast) — method and limits

- **Rule:** for each of the next working days, the **average of the same weekday over the last 8 weeks**, with an
  **80 % range** (average ± 1.2816 × standard deviation of those days). A weekday counts as a working day only when it
  has at least 3 processed days in those 8 weeks (days that are never uploaded are never projected).
- **Accuracy is shown, not claimed:** the same rule is replayed on each of the last 4 weeks using only the data before
  that day, and the mean absolute error (percentage points) is printed under the chart.
- **Withheld when there is not enough history** — the page says why instead of guessing.
- **Not modelled:** holidays, festivals, one-off events, policy changes. It is a projection from history, **not a
  target** and not used by any counting rule or email.
- Code: `analytics/service.py: forecast()`; tests: `tests/unit/test_analytics_forecast.py`.

## Other usability changes in P9

| Change | Where |
|---|---|
| **Quick search (Ctrl+K / ⌘K)** — jump to any page the user may open, or to an employee by code or name (opens the Staff directory with all statuses) | top bar, every page |
| One search control in the top bar (the old separate employee box is folded into Quick search) | top bar |
| Command Centre tiles show the change against the previous processed day (arrow + number + colour; "pts" for percentages) | Command Centre |
| Charts measure their real width, so text stays readable on phones and in half-width cards | all analytics charts |
| Responsive audit: all 34 menu pages measured at 390 px and 768 px — no horizontal page overflow | `docs/TESTING_REPORT.md` §7 |

## API

`GET /api/v1/analytics/scopes` · `GET /api/v1/analytics/attendance?days=90&scope=ALL` (or `from` / `to`, max 366 days) ·
`GET /api/v1/analytics/sales?days=90` · `GET /api/v1/analytics/workforce?months=12` — permission VIEW_INSIGHTS.
