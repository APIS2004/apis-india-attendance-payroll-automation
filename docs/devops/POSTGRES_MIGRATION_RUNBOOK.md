# Runbook: moving the production database from SQLite to PostgreSQL

Plan: `docs/architecture/DATABASE_BLUEPRINT.md`, section 17 (approved 2026-12-07). This runbook is the step-by-step
for the server. It contains no secrets: every password lives only in the server `.env`.

Nothing here runs by itself. Installing PostgreSQL, the cutover and re-enabling scheduled tasks each need the
user's go-ahead. Work outside 09:00 to 11:00 IST.

## 0. What Phase 1 delivers (code, already tested)

| Piece | Where | Tested by |
|---|---|---|
| PostgreSQL profile `postgresql` (psycopg 3); the unused SQL Server profile removed | `config/database.yaml`, `database/connection.py` | `tests/unit/test_database_connection.py` |
| Every table in its domain schema (ref, hr, attendance, payroll, sales, comms, audit, security, ops) | models; migration `0029` (PostgreSQL only) | `test_postgresql_schema_matches_the_models` |
| Two columns widened that held longer values than declared (found by profiling production) | migration `0030` | profile of a production snapshot: 0 errors |
| `main.py db-profile` | `database/transfer.py` | `test_profile_lists_what_postgresql_would_reject` |
| `main.py db-copy` (SQLite to PostgreSQL, verify, quarantine) | `database/transfer.py`, `main.py` | `test_copy_round_trip_is_identical_both_ways`, `test_quarantine_...`, `test_values_survive_exactly`, `test_new_rows_continue_after_the_copied_keys` |
| `main.py db-copy-back` (PostgreSQL to a new SQLite file) | same | `test_copy_round_trip_is_identical_both_ways` |
| Backup / restore on PostgreSQL (`pg_dump` / `pg_restore`) | `daily/jobs.py`, `main.py restore` | `test_backup_and_restore_on_postgresql` |
| APISIQ read-only data query on PostgreSQL | `ai/dataquery.py` (`run_postgres`) | `test_assistant_query_on_postgresql_...` |
| The whole test suite on PostgreSQL | CI job `postgres` | every PR |

Phases 2 to 5 (one PR, December 2026) add, on both databases:

| Piece | Where | Tested by |
|---|---|---|
| Source registry, distinct-version landing of every sync and upload, batch log, duplicate files | `ingestion/registry.py`, `ingestion/landing.py`, migration `0031` | `tests/integration/test_platform.py` |
| Data-quality issues with a life cycle (`main.py dq-check`, `/api/v1/data-issues`) | `ingestion/dq.py`, `api/routers/platform.py` | same |
| Row history with the actor, data versions, versioned cache, outbox | `dataplatform/` | same |
| Full punch timestamps (night shifts), employee `row_version` | migration `0032`, `core/timeutils.py` | same, `test_timeutils` |
| PostgreSQL: full-text index on policy passages; `apis_readonly` column grants and row-level security on payroll and access tables | migration `0033`; `ai/dataquery.py` switches to the role | PostgreSQL CI job |
| `/api/v2` (keyset lists, ETag / If-Match, row history, cached Command Centre), `Server-Timing` and `ops.latency_daily` | `api/routers/v2.py`, `dataplatform/latency.py` | `test_platform.py` |
| APISIQ: fixed tools, policy search, answer cache, feedback, evaluation, shadow, gate, switch, Ollama provider | `ai/` | `test_platform.py`, `test_ai_*` |

Measured on a snapshot of production (read-only, 2026-12-07): 899,661 rows in 49 tables; profile 0 errors after
`0030`, 1 warning (107 lower-case codes in `employee_day`, copied as they are); SQLite-to-SQLite copy and verify in
133 seconds with every table identical.

## 1. Install (done 2026-12-07, approved by the user)

Script: `deploy/scripts/install_postgres.ps1` (run elevated; idempotent; the installers were downloaded to
`D:\APIS_DB_install`). Log: `D:\APIS_DB_install\install.log`.

| Item | Value |
|---|---|
| PostgreSQL | 18.7 (EDB installer `postgresql-18.7-3-windows-x64.exe`, unattended; server and command line tools only) |
| Service | `postgresql-x64-18`, data `D:\PostgreSQL\18\data`, port 5432, `listen_addresses = 'localhost'`, `scram-sha-256` |
| WAL archive | `D:\PostgreSQL\18\wal_archive`, `archive_timeout = 300s` (at most 5 minutes of changes outside the archive) |
| Logging | statements slower than 500 ms, connections, lock waits |
| Database | `apis`, owner `apis_app` (login); `apis_readonly` (no login) granted to `apis_app` for APISIQ queries |
| Extensions | `btree_gist` 1.8, `pg_trgm` 1.6 |
| pgvector | 0.8.7 built with Visual Studio 2022 Build Tools and installed, but **not enabled**: Windows Application Control blocks the locally built `vector.dll`. Search works without it (full text plus cosine in Python, `ai/search.py`). Enabling it needs an Application Control exception or a signed build: an IT security decision, not taken here. |
| Secrets | `D:\APIS_DB_install\secrets` (access: the installing user, SYSTEM, Administrators): superuser password, `apis_app` password, and `apis_app.env` with the `DB_*` and `PG_BIN_DIR` lines for the server `.env` at cutover |

Still open: the off-site copy of backups and WAL (decision D13).

## 2. Rehearsal (repeat until clean)

All with `DB_PROFILE=postgresql` set only in the shell running the command; the app keeps running on SQLite.

```powershell
python main.py db-profile --sqlite <newest nightly backup .db>
python main.py db-copy --sqlite <newest nightly backup .db>
python main.py db-copy --sqlite <newest nightly backup .db> --yes
```

- `db-copy` takes a snapshot of the given file, migrates the snapshot to the current revision, profiles it, then
  empties the PostgreSQL database, copies, resets the sequences and verifies every table (row count and checksum).
  It stops on any profile error unless `--quarantine` is given (set-aside rows go to `storage/transfer/quarantine_*.jsonl`
  on the server; they hold personal data and never leave it). The JSON report goes to `storage/transfer/`.
- Start a second copy of the app on a staging port against PostgreSQL and compare with SQLite: Command Centre summary,
  one Module 1 day (insights and mail list), one Module 2 day (scores, cases, mail list), payroll check for a month,
  the Database page. Record the result here.
- Rehearse the way back: `python main.py db-copy-back --to D:\APIS_rollback\attendance_rehearsal.db --yes`.

### Rehearsal record

| Date | Source | Result |
|---|---|---|
| 2026-12-07 | newest backup `attendance_20261207_132751.db` (241 MB), code of PR #75 (revision 0033) | profile: 899,705 rows in 70 tables, 0 errors, 1 warning (the 107 lower-case codes in `employee_day`); copy into `apis` and verify: every table identical, 0 set aside, 4 minutes; copy back to a new SQLite file and verify: identical, 53 seconds. Work files in `D:\APIS_rehearsal` (personal data: stays on the server). Staging-port comparison of the screens: not yet done. |

### Cutover record

| Date | What |
|---|---|
| 2026-12-07, 17:38 to 17:52 IST | Production deploy of `main` (8129b18) first, then: auto-deploy and web tasks paused, final SQLite backup `attendance_20261207_173921.db`, `db-copy` of the stopped production file (1,036,096 rows in 70 tables, every table identical, 0 set aside). On the user's instruction PostgreSQL keeps only data dated 01-Dec-2026 or later: 785,877 older rows (attendance, uploads, mails, Pocket HRMS punches and day status, salary of November, Bizom data, job runs, activity and change logs) were removed from PostgreSQL in one transaction; masters, users, roles, permissions and settings were kept in full. The production SQLite file was not changed and is the full history. `.env` switched to `DB_PROFILE=postgresql` (previous `.env` kept outside the app folder); `main.py check` OK; web restarted, `/api/health` ok; first PostgreSQL backup (`pg_dump`, 7.5 MB, integrity ok); tasks re-enabled as they were. The shadow week was skipped by the user's decision. |

## 3. Shadow week

Every night after the 23:30 backup: `db-copy --yes` from that backup and the same comparisons. A week without a
difference is the condition for the cutover.

## 4. Cutover (with the user's go-ahead; outside 09:00 to 11:00 IST)

1. Stop the web task and every APIS scheduled task.
2. `python main.py backup --manual` (SQLite, final).
3. `python main.py db-copy --sqlite data\database\attendance.db --yes` (the app is stopped, so this is the final state).
4. Set `DB_PROFILE=postgresql` in the server `.env`.
5. Start the web task; `python main.py check`; open Command Centre, one day of each module, the Database page.
6. Re-enable the scheduled tasks (go-ahead needed). Keep the SQLite file read-only for 90 days.

## 5. Rollback

| When | How |
|---|---|
| Before anything was written to PostgreSQL | set `DB_PROFILE=dev_sqlite` and `DB_SQLITE_PATH` to the kept file in `.env`, restart (the server runs `APP_ENV=testing`, where SQLite is still accepted). SQLite was not changed. |
| After writes, before Phase 2 merges | stop tasks; `python main.py db-copy-back --to <new file> --yes`; point `DB_SQLITE_PATH` at it (or put it in place of the old file, keeping the old one); `DB_PROFILE=dev_sqlite`; restart. |
| From Phase 2 on | PostgreSQL is the only database: Alembic downgrade of the release, or point-in-time restore from the WAL archive / off-site copy. |
