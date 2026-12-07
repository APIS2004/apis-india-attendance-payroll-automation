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

Measured on a snapshot of production (read-only, 2026-12-07): 899,661 rows in 49 tables; profile 0 errors after
`0030`, 1 warning (107 lower-case codes in `employee_day`, copied as they are); SQLite-to-SQLite copy and verify in
133 seconds with every table identical.

## 1. Install (needs approval: decision D1)

1. Install PostgreSQL as a Windows service from the official installer; choose the version on the day from the
   official release page and write it here. Data directory on D:. Listen on `localhost` only; `pg_hba.conf`:
   `scram-sha-256`, local connections only.
2. pgvector for that version (pgvector's own Windows instructions). Not needed until Phase 4, but installed with the
   server so nothing is rebuilt later.
3. Create the database and a login for the app (Phase 3 splits it into the roles of blueprint 9.1):
   `CREATE ROLE apis_app LOGIN PASSWORD '<from .env>'; CREATE DATABASE apis OWNER apis_app;`
4. Add to the server `.env` (never to the repo): `DB_HOST=localhost`, `DB_PORT=5432`, `DB_NAME=apis`, `DB_USER=apis_app`,
   `DB_PASSWORD=...`, and `PG_BIN_DIR=<PostgreSQL bin folder>` for `pg_dump` / `pg_restore`.
5. Backups before data: WAL archiving to a separate folder plus the off-site copy (decision D13), nightly base backup;
   `main.py backup` (pg_dump) keeps working as the logical backup.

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
| Before anything was written to PostgreSQL | set `DB_PROFILE=sqlite_prod` in `.env`, restart. SQLite was not changed. |
| After writes, before Phase 2 merges | stop tasks; `python main.py db-copy-back --to <new file> --yes`; point `DB_SQLITE_PATH` at it (or put it in place of the old file, keeping the old one); `DB_PROFILE=sqlite_prod`; restart. |
| From Phase 2 on | PostgreSQL is the only database: Alembic downgrade of the release, or point-in-time restore from the WAL archive / off-site copy. |
