# Response to the "HR Command Centre — complete review report" (P10 PDF, 28-Nov-2026)

Every finding was checked against the code before acting. They fall into three groups: **fixed in code**, **caused by the
synthetic review environment** (the PDF was captured on demonstration data, not on the server), and **needs the server
or an APIS decision**. Nothing below is claimed as done unless it is in code with a test.

| # | Finding | What it really was | Action | Status |
|---|---|---|---|---|
| 1 | HOD mismatch (Routing master 4 HODs, Staff directory 0) | Two things. (a) The synthetic Pocket HRMS records in the review data had no HOD field. (b) A real gap: the directory showed only Pocket HRMS's HOD and nothing checked it against the routing master | Directory shows the Pocket HRMS HOD, else the routing-master HOD **labelled "(routing master)"**; new data check **HOD** lists every employee whose two HODs differ or where Pocket HRMS has none (Command Centre, Data sync & quality). Nothing is overwritten | **Fixed** (`test_review_findings.py`). On the server: review the HOD list in Data sync & quality |
| 2 | Pocket HRMS "synchronised" in Sync Centre but "not synchronised — matching skipped" on a sales day | **Real defect**: Bizom matching was computed once at upload; days uploaded before the first sync kept the old answer | Matching is now computed live from the same Pocket HRMS data on the day page, the exception export, the Command Centre and the data-quality report | **Fixed** (`test_review_findings.py`) |
| 3 | 6 vs 12 months retention; "phone number (IMEI)" wording | **Real defect**: two screens hard-coded "6 months"; setting is 12. The wording called the IMEI a phone number | Both screens read the configured value; wording corrected (IMEI = device identifier, kept only as a keyed code; phone numbers never stored); `docs/DATA_RETENTION.md` matrix verified against the purge code; orphan selfie pairs now purged too | **Fixed**; **APIS approval of the periods needed** |
| 4 | Jobs never run, empty history, test-mode email, Gmail not configured | Review environment: a fresh synthetic database with no scheduler and no Gmail secrets (by design, no real email) | — | **Needs server UAT** (checklist below) |
| 5 | Sales codes not in Pocket HRMS; local "active" vs Pocket "resigned" | The review data contained these on purpose to exercise the checks. They are listed, never auto-resolved | — | **Working as designed**; on real data HR reviews the list |
| 6 | Calibration has no reviews; high risk scores | Review data has no human reviews. Scores are labelled "for checking, not proof" and drive no decision | — | **Working as designed**; becomes meaningful after HR reviews (≥ 50) |
| 7 | Director / HR mailbox / manager emails missing | Review data has those settings empty on purpose (emails then **held**, never sent) | — | **Needs real settings** before live email |
| 8 | `/tmp/claude-0/...` inbox path on a Windows app | The review server ran with a scratch storage folder; the screen shows `APP_STORAGE_DIR`, which on the APIS server is under `C:\APIS_Attendance_Automation\…` | — | **Environment**; confirm the path on the server Automation screens |
| 9 | Sync frequency described differently | Real wording defect | Payroll, Staff directory and Sync Centre now all say: punches every 15 min (07:00–22:00 IST), employee master about hourly | **Fixed** |
| 10 | 35 vs 36 tables | Not a defect: the Database page also lists `alembic_version` (migration bookkeeping); 35 application tables | Documented in `DATABASE_SCHEMA.md` | **Clarified** |
| — | Bootstrap credentials after setup | Already enforced: password change forced; monitor and Command Centre warn while `APP_BOOTSTRAP_PASSWORD` stays set | — | **Done**; remove the variable on the server |

## Server UAT checklist (cannot be done from the development environment)

Most scenarios in the report's §5 are covered by automated tests on synthetic data (`docs/TESTING_REPORT.md`; 327
backend + 44 frontend tests, browser walkthrough 18 / 18). What only the server can prove:

1. Task Scheduler: every APIS task registered, under the service account, with its last result (Automation screens).
2. Pocket HRMS with the real token: Sync Centre green for a day; Data sync & quality reviewed (HOD, status, not-in-Pocket).
3. Module 1: one real day uploaded → Insights → Approve emails in **test mode** → `.eml` files in the outbox.
4. Module 2: one real day with all three Bizom reports; one day with only 20447 (must be saved incomplete, no emails).
5. Settings: Director, HR mailbox and team-lead emails filled; Routing check shows no held recipients.
6. Gmail connected (`main.py gmail-auth`); live email only after HR signs off the test-mode output.
7. Backup job SUCCESS and one test restore on a copy (`docs/BACKUP_AND_ROLLBACK.md`).
8. `APP_BOOTSTRAP_PASSWORD` removed from `.env`; the Command Centre warning disappears.

The tools for a staging run on synthetic data are in `tools/uat/` (loader, walkthrough, page audit).
