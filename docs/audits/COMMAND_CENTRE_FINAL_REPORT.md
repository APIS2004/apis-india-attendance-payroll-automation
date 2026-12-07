# Command Centre final report (07-Dec-2026)

## Done and verified

| Item | Evidence |
|---|---|
| Pocket HRMS API discovery: 17 read-only endpoints called and decoded | `POCKET_HRMS_API_DISCOVERY_REPORT.md` |
| Employee master sync correct: all 2,503 records, active = EmpStatus Live (733) | live comparison with the production database: 733 = 733, same category counts |
| Support note corrected by evidence: OffSet is 0-based, EmpStatus header ignored, *String fields not returned | discovery report |
| GetAttendance vs GetAttendanceAPI compared field by field | same people, punch times 733/733 and 732/733, hours 733/733 |
| Three categories, two sources, exception list | mapping audit; exception people counted once (Head Office) |
| Double count of an exception person in Field Sales fixed | bug report #1, integration test |
| SAHAANPUR / SAHARANPUR grouped, source kept | bug report #2, integration test |
| Hero shows HO, Plant, Sales columns | bug report #3, App test, preview at desktop and 375 px |
| Security review | security audit: no new issue |
| Tests | backend 442 passed; frontend 77 passed (+ new assertions); TypeScript clean; production build OK |

## Not done, with the reason

| Item | Blocker / next step |
|---|---|
| True blue-green | Needs a proxy (nginx) installed on the server: approval required. Design in `docs/deployment/BLUE_GREEN_DEPLOYMENT.md`. Today: CI-gated auto-deploy with health check and automatic rollback |
| UI UX Pro Max skill | Installing it downloads a third-party package: approval required. Design system written from the shipped tokens instead |
| Pocket HRMS history before 26-Nov-2026 | Back-fill writes to production: approval required (API allows 31 days per call) |
| Holiday names | GetHolidayAPI has them (`HolidayReason`); not wired yet |
| Daily Attendance, Monthly Summary, Pocket Auto-Sync tasks disabled on the server | Re-enabling needs a go-ahead; the in-app 10-minute sync is running |
| HR data fixes | test / candidate records, 32 GRADE values holding designations, 167 Live people without location, prefix vs category mismatches |
