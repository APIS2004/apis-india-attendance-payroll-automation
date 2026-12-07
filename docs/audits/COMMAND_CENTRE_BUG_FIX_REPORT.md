# Command Centre bug fix report

| # | Severity | Defect (verified) | Fix | Test |
|---|---|---|---|---|
| 1 | High | A Sales person on the Head Office exception list who still appears in a Bizom export was counted twice: in Head Office (Pocket HRMS) and in Field Sales (the stored Bizom summary). Seen on 29-Nov: 1 person. | `service._bizom_days` recomputes each Bizom day's counts, attendance % and people without those rows; used by the Field Sales card, trend and history. Stored uploads are not rewritten. | `test_sales_at_head_office_never_count_in_field_sales_from_bizom` |
| 2 | Medium | SAHAANPUR and SAHARANPUR were two locations in live view, history and drill-downs. | Verified alias in `live.canon`; source value kept; still listed as a spelling check. | `test_hero_columns_and_location_aliases` |
| 3 | Low | The hero hive showed one cell per location (up to 37) with no names; the brief asks for categories. | Three labelled columns: HO, Plant (Pocket HRMS), Sales (Bizom), each with its source and date; live view now returns `by_category`. | App test "live today ..." and the integration test above |

Checked and found correct (no change): un-paged master call returns all records; active status decided from
EmpStatus in code; SP pagination from OffSet 0; 30-day attendance windows; every route permission-gated.

Test results on this branch: backend Command Centre suite 16 passed; full backend and frontend results are in the
final report.
