# Command Centre architecture

```
Pocket HRMS API --(10-min auto-sync, 30-day windows)--> pocket_employee / pocket_attendance / pocket_day_status / pocket_holiday
Bizom (Selenium export or upload) --(morning run)-----> sales_day_upload + sales_employee_day
Module 1 file -------------------(morning run)-------> day_upload + employee_day
                                   |
                     command_centre/service.py   summary, pipeline, attention, data checks, module history, Field Sales
                     command_centre/live.py      live today / any day, history, people, people events, scope + exceptions
                                   |
                     api/routers/command_centre.py   12 GET/PUT routes, VIEW_INSIGHTS / MANAGE_SETTINGS
                                   |
                     CommandCentrePage.tsx + commandCentre/*   hero hive, panels, drill-down dialogs
```

- Scope: `live.Scope(categories, codes, at_head_office)`. The exception list (`pocket_sales_codes`, database setting) is
  always relabelled as Head Office at the main Head Office location and removed from Field Sales (live and Bizom days).
- Grouping: `canon()` folds spelling variants and verified location aliases; source values stay as received.
- The hero reads `by_category` from the same live request the band uses (no extra call) and the Field Sales latest day.
- History: Pocket HRMS days present in the database (no synthetic days); Bizom and Module 1 per processed day, up to 92 days.
