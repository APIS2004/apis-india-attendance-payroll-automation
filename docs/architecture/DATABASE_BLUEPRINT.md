# APIS HR Portal: PostgreSQL + pgvector database blueprint

Status: **DRAFT for approval** (2026-12-04). Nothing in this document has been built yet. Section 13 lists the decisions
that need a yes before Phase 1 starts. This file holds no secrets, no employee codes and no employee names; figures are
table-level row counts only.

## 1. Why, and what "done" looks like

The portal started as a set of tools on one SQLite file. The long-term plan is to replace Pocket HRMS and run HR end to
end in this application (attendance rules, leave, payroll, onboarding and exit, documents, approvals, several companies
and locations). That needs a database that:

- many users and scheduled jobs can write to at once, without `busy_timeout` waits;
- enforces who can see what inside the database, not only in Python (row-level security);
- keeps history of every change (who, when, old value, new value) and can be restored to any minute (point-in-time restore);
- stores AI material (policy text, Q and A memory, notes) as vectors next to the data, under the same access rules;
- keeps raw source data apart from cleaned data, so any figure can be traced back to the file or API answer it came from.

Done means: this blueprint approved; PostgreSQL schema and migrations; ingestion from every source; tests passing; a written
and rehearsed migration and rollback plan for the server.

## 2. Today, measured (read-only, 2026-12-04)

| Item | Value |
|---|---|
| Engine | SQLite, WAL mode, one file `data/database/attendance.db`, about 240 MB |
| Alembic | 28 revisions, head `0028` (payroll tables, on `develop` and on the server) |
| Tables | 49 plus `alembic_version`; all live in one SQLite namespace (`schema_translate_map` flattens the logical schemas) |
| Logical schemas in code | `staging`, `hr`, `attendance`, `audit`, `security`, `reporting`, `daily`; in practice almost every table uses `daily` |
| Largest tables | `sales_employee_day` 284k, `sales_location` 185k, `sales_photo` 134k, `sales_call` 94k, `sales_outlet` 86k, `sales_day_score` 30k, `employee_day` 20k |
| Pocket HRMS tables | `pocket_employee` 2,501, `pocket_attendance` 6.5k, `pocket_day_status` 4.4k, `pocket_change` 4.3k, `pocket_sync_run` 1.4k |
| Server-side engine code that is SQLite-specific | `database/migrate.py` (PRAGMA handling), `daily/jobs.py` backup (SQLite online backup + `integrity_check`), restore command, `ai/dataquery.py` (SQLite authorizer for the assistant's read-only SQL), `core/config.py` (backend is `sqlite` or `mssql`) |
| Other target in code | an `mssql` profile exists but was never deployed |
| PostgreSQL on the server | not installed |

Growth: 731 active people; one attendance row per person per day is about 270k rows a year; field sales adds about
300k day rows and 200k location rows a year. These are small numbers for PostgreSQL: the design below is about
correctness, history and access control first, and scale second.

## 3. Principles

1. **One identity.** The employee code, trimmed and upper-cased, inside a company (`company_id`, `employee_code`). A
   separate person record links records that are the same human (rehires, duplicates), only when HR confirms.
2. **Raw is never edited.** Every file and API answer lands unchanged with a hash. Cleaned tables are rebuilt from it.
3. **Nothing is lost.** No hard deletes in business data: soft delete (`deleted_at`) and history rows. Only retention
   jobs delete, and only what the retention matrix allows.
4. **Access in the database.** Roles with least privilege plus row-level security (RLS). The API cannot leak a row the
   database would not give it.
5. **Every figure has a source.** Curated rows carry the batch and record they came from (lineage).
6. **Additive, reversible steps.** Each phase is its own PR; SQLite keeps working until cutover; cutover can be undone.
7. **Secrets only in the server `.env`.** Never in the repo, config files, logs or PRs.

## 4. Data sources

| Source | What | How it lands today | How often | Target landing |
|---|---|---|---|---|
| Pocket HRMS Get Employee Master (filtered) | employee master | `mastersync.py`, content hash per employee, `pocket_change` history | about hourly (when last success is 55+ min old) | `ingest.raw_record` (JSON per employee) then `hr.*` |
| Pocket HRMS Get Attendance API | in / out punches, hours | `sync.py`, upsert by code + date | every 15 min, 07:00 to 22:00 IST, yesterday + today | raw then `attendance.punch_day` |
| Pocket HRMS Get Attendance | day status, planned shift, leave / OD / WFH application, reporting manager | `daysync.py` | every 15 min with punches | raw then `attendance.day_status`, `leave.application_ref` |
| Pocket HRMS Get Holidays | holiday calendar by location | `daysync.py` | daily | raw then `ref.holiday` |
| Pocket HRMS Get Salary (latest) | net, gross, deductions | on demand, per employee | monthly / on demand | raw then `payroll.external_salary_snapshot` |
| Pocket HRMS Get Categories, Get Combo Values | lookups | `mastersync.py` | with master | raw then `ref.lookup` |
| Pocket HRMS Get Employee Data (SP) | reporting lines | `mastersync.py` | with master | raw then `hr.reporting_line` (history) |
| Pocket HRMS timesheets, projects, clients, expenses | live reports | fetched live, not stored | on request | stays live (not stored), unless HR asks |
| Module 1 Head Office files | Attendance Summary, Permission Report, On Duty Report (Excel) | upload, file on disk with SHA-256, parsed into `employee_day` | daily | `docs.file_object` + raw rows, then `attendance.day_result` |
| Module 1 HR typed permissions | permission windows | `permission_entry` | as typed | `attendance.permission` (source `MANUAL`) |
| Module 1 routing master | HOD / team lead emails, also-to | HR Excel import and edits | as changed | `hr.routing_overlay` (history) |
| Bizom 20447 Attendance | status, time, market time | manual upload / inbox | daily | file + raw rows, then `sales.employee_day` |
| Bizom 4218 Attendance and EOD | EOD time, locations | as above | daily | as above, `sales.location` |
| Bizom 6472 Call Variance | calls, distances, outlets | as above | daily | as above, `sales.call`, `sales.outlet` |
| Bizom multi-day Attendance report | history days | backfill | occasional | `sales.history_day` |
| Selfie checks | fingerprints, pairs (never images) | computed | daily | `sales.photo`, `sales.photo_pair` |
| Mail | planned and sent mails (M1, M2, payslips) | `mail_item`, `sales_mail_item`, `email_log`, `payslip_dispatch` | daily / monthly | `comms.*` |
| Payroll (Module 4) | salary master, runs, lines, approvals | `payroll_*` tables | monthly | `payroll.*` |
| Audit and activity | user actions, page-use counts | `user_activity_log`, `page_view_daily` | continuous | `audit.*` |
| Jobs and syncs | job runs, sync runs | `job_run`, `sales_job_run`, `pocket_sync_run` | continuous | `ops.*` |
| Settings | app settings (JSON), including Head Office overrides for some Sales codes | `app_setting` | as changed | `ref.setting` (history kept) |

Pocket HRMS has no change feed or "modified since" filter (`docs/pocket-hrms-integration/CDC_INVESTIGATION.md`), so
polling with content hashes stays the method.

## 5. Layers

```
 sources                LANDING (ingest)             STAGING (ingest)            CURATED (domain schemas)        SERVING
 Pocket HRMS API  --->  ingest.batch                 typed, validated rows       hr, attendance, leave,          views for API,
 HR Excel files   --->  ingest.raw_record (jsonb)    per source; DQ rules run    payroll, sales, docs, comms,    reports, AI
 Bizom reports    --->  docs.file_object (hash)      ingest.dq_issue written     workflow, ref                   ai.* (vectors)
 app screens      ------------------------------------------------------------>  (direct writes, audited)
```

- **Landing**: one `ingest.batch` per sync run or upload (source, started, finished, status, counts, file hash). One
  `ingest.raw_record` per API row or file row: `payload jsonb`, `payload_hash`, `natural_key`. Never updated.
- **Staging**: parsing and validation in Python (the existing parsers and validators are reused), producing typed rows.
  Staging is transient: the result is the curated upsert plus `ingest.dq_issue` rows.
- **Curated**: the domain tables the app reads. Upserts are idempotent: `INSERT ... ON CONFLICT (natural key) DO UPDATE
  ... WHERE row_hash IS DISTINCT FROM excluded.row_hash`, so re-running a batch changes nothing.
- **Serving**: views and functions for the API, reports and the assistant; no client writes SQL.

## 6. Schemas and domains

PostgreSQL schemas (the SQLite profile keeps flattening them, so dev and tests keep working):

| Schema | Holds |
|---|---|
| `ref` | companies, legal entities, locations, cost centres, lookups, holiday calendars, value aliases, settings |
| `hr` | person, employee, employment (history), org units, positions, grades, reporting lines, routing overlay, lifecycle cases (onboarding, exit) |
| `attendance` | punch days, day status, day results (the M1 verdict), shifts, rosters, permissions, on duty, regularisation, monthly summaries |
| `leave` | leave types, policy versions, entitlements, balance ledger, applications |
| `payroll` | salary structures and components, salary master, runs, lines, events, payslip dispatch, statutory settings, external salary snapshots |
| `sales` | Bizom people, days, calls, locations, outlets, devices, photos, scores, cases |
| `docs` | file objects (uploads and generated files), documents and versions, document links to people |
| `workflow` | approval definitions, requests, steps, tasks, SLAs |
| `comms` | mail items, recipients, email log, templates |
| `ingest` | sources, batches, raw records, DQ rules and issues, lineage |
| `audit` | activity log, row change log, sensitive-read log, page-use counts |
| `security` | users, roles, permissions, data scopes |
| `ops` | job runs, sync runs, outbox, partition and retention bookkeeping |
| `ai` | embedding models, documents, chunks with vectors, Q and A memory, notes, embedding queue |

### 6.1 Keys and common columns

- Primary key: `id bigint GENERATED ALWAYS AS IDENTITY` (existing integer keys are kept as they are during the lift).
- Business key: unique, for example `(company_id, employee_code)`, `(company_id, employee_code, work_date)`.
- Every business table: `company_id`, `created_at`, `created_by`, `updated_at`, `updated_by`, `row_version` (optimistic
  locking for the API), `deleted_at`, `deleted_by` where rows can be removed.
- Curated rows from a source also carry `src_batch_id` and `src_record_id` (lineage).
- Times are `timestamptz` in UTC; business dates are `date` in IST; clock times become `time` (today many are strings).
- JSON stored today as `TEXT` becomes `jsonb`. Money is `numeric(14,2)`.
- Foreign keys everywhere inside the curated layer; none from `audit` and `ingest` to business rows (audit must survive).

### 6.2 History and versioning

| Kind | Tables | Method |
|---|---|---|
| Effective-dated facts (what was true on a day) | `hr.employment` (department, designation, grade, location, category, status), `hr.reporting_line`, `hr.routing_overlay`, salary master, leave policy versions, shift assignments | SCD type 2: `valid daterange`, one open row per key, enforced with an exclusion constraint (`btree_gist`) so periods never overlap |
| Every row change (who changed what) | all curated tables | trigger writes `audit.row_change` (table, key, action, old jsonb, new jsonb, user, batch, time); replaces `pocket_change`, `employee_change`, `payroll_employee_change` (kept as views for the screens) |
| Re-uploads | M1 and M2 days | kept as today: old upload kept with `is_current = false` |
| Settings | `ref.setting` | each change is a new row; the current value is the latest |

### 6.3 Soft delete

`deleted_at` / `deleted_by` on business tables; default views filter them out. Leavers are never deleted (status and
dates). Retention purges (locations, calls, device codes, selfie links; see `docs/DATA_RETENTION.md`) are the only hard
deletes, run by jobs and logged.

### 6.4 Partitioning

Range partitioning by month on append-heavy tables: `ingest.raw_record` (received time), `audit.activity_log`,
`audit.row_change`, `sales.call`, `sales.location`, `attendance.punch_day` (work date; yearly is enough at today's
volume, monthly keeps the door open for raw device punches later). A maintenance job creates the next three months and,
for retention, detaches and drops partitions past their period (no `pg_partman` needed). Other tables are not
partitioned: they are small.

## 7. Domain model for the long-term goal (Pocket HRMS replacement)

What each area adds, beyond today's tables:

- **Multi-company and locations**: `ref.company`, `ref.legal_entity`, `ref.location` (state, for holidays and
  professional tax), `ref.cost_centre`. Every business row carries `company_id`; RLS filters by the user's companies.
  APIS starts as one company; a second company is data, not code.
- **People**: `hr.person` (one human), `hr.employee` (one employment record and code), `hr.employment` (history),
  `hr.position`, `hr.org_unit` (department tree), `hr.grade`. Duplicates are linked person-to-employee by HR, never merged
  automatically.
- **Attendance rules**: `attendance.shift`, `attendance.roster` (shift per person per period), `attendance.rule_set`
  (grace, half-day, short-day thresholds, versioned), `attendance.regularisation` (request + approval), and
  `attendance.day_result` (the verdict, with the rule-set version used). The M1 counting rules keep their tested Python
  code; the database stores the rules as data and the result with its rule version.
- **Leave**: `leave.type`, `leave.policy_version` (accrual, carry-over, encashment, by company / grade / location),
  `leave.ledger` (every credit and debit; balance = sum, never a stored number that can drift), `leave.application`
  (linked to a workflow request).
- **Payroll**: `payroll.component`, `payroll.structure` and versions, `payroll.salary_master` (history), `payroll.run`,
  `payroll.line`, `payroll.line_component`, `payroll.statutory_setting` (PF, ESI, professional tax, TDS settings as data
  with effective dates; values to be confirmed by APIS's payroll adviser, never hard-coded), payslip dispatch. Bank, PAN,
  IFSC, UAN columns are encrypted at the application level and masked in views.
- **Onboarding and exit**: `hr.lifecycle_case` (JOINING, CONFIRMATION, TRANSFER, EXIT) with `hr.case_task` checklist
  items (owner, due date, done), linked documents and approvals; full and final settlement as a payroll run type.
- **Documents**: `docs.file_object` (path on the server file store, SHA-256, size, type, uploaded by), `docs.document`
  (kind, owner person, validity dates, sensitivity), `docs.document_version`. Files stay on disk, not in the database.
- **Approvals and workflow**: `workflow.definition` (steps as data: manager, HOD, HR, payroll), `workflow.request`
  (any subject: leave, regularisation, payroll run, salary change, document), `workflow.step`, `workflow.task` (who must
  act, due by). The existing payroll approval trail becomes the first user.
- **Outbox**: `ops.outbox` (event rows written in the same transaction as the change) for mails, notifications and the
  embedding queue, so nothing is sent for a change that rolled back.

## 8. Ingestion and data quality

Per source, one ingestion function: `land(batch) -> validate -> upsert -> dq_check -> close batch`, inside one
transaction per batch (or per chunk for big files), protected by the existing cross-process lock.

| Rule | Where | Check | Action |
|---|---|---|---|
| `SAME_PERSON` | `hr.employee` | two active records, same canonical name and joining date | DQ issue; HR links or deactivates in the source |
| `PLACEHOLDER` | `hr.employee` | admin / test / candidate records active as staff | DQ issue; excluded from headcount by a flag HR confirms |
| `SPELLING` | locations, departments, HODs | same canonical form, different spelling | `ref.value_alias` maps variant to canonical once HR approves; reports use the canonical value |
| `LOOK_ALIKE` | same fields | 8+ letters, edit distance 1 to 2, or `pg_trgm` similarity above a threshold | DQ issue only; never merged automatically |
| Unknown code | punches, Bizom rows, files | code not in the master | `is_matched = false` plus DQ issue (as today) |
| Partial answer | API syncs | fewer than 50% of known rows | batch PARTIAL; nobody marked missing (as today) |
| Schema drift | files and API | missing or renamed columns | batch FAILED with the column list; nothing written |
| Range checks | punches, pay | out time before in time, negative hours, pay outside band | DQ issue |

The rules in `command_centre/service.py` (`data_checks`) move into `ingest.dq_rule` + Python checks that write
`ingest.dq_issue` (rule, entity, key, detail, first seen, last seen, resolved by / at), so issues have a life cycle
instead of being recomputed on each page view. The Command Centre reads the open issues. Head Office overrides for Sales
codes stay a setting in the database (`ref.setting`), never in the repo.

## 9. Access layer

### 9.1 Database roles

| Role | Can | Used by |
|---|---|---|
| `apis_owner` | owns all objects, DDL | Alembic migrations only |
| `apis_app` | DML on curated, comms, workflow, docs; insert-only on audit | web application |
| `apis_ingest` | insert landing, upsert curated, write DQ issues | sync and upload jobs |
| `apis_readonly` | select on serving views only, with RLS | the HR Assistant's data questions, reports |
| `apis_backup` | replication / backup rights | backup job |

Logins are local to the server only (`listen_addresses = 'localhost'`, `pg_hba` with `scram-sha-256`). Each role's
password is in the server `.env` only.

### 9.2 Row-level security

At the start of each transaction the app sets `SET LOCAL app.user_id`, `app.company_ids`, `app.departments`,
`app.permissions` (a SQLAlchemy `begin` event, from the signed-in Principal; jobs set a service identity). Policies:

- `hr`, `attendance`, `leave`, `sales`: rows of the user's companies; HOD-scoped users only their departments.
- `payroll`: only with `VIEW_PAYROLL`; bank / PAN / IFSC / UAN columns only through a masked view unless the user has the
  payroll-admin permission.
- `security`, `audit`: only with `ADMIN_USERS`.
- `ai.chunk`: by the chunk's sensitivity and owner (policies for everyone with `USE_AI`; employee notes only for HR).

`ai/dataquery.py` today uses a SQLite authorizer; on PostgreSQL it becomes: role `apis_readonly`, `SET TRANSACTION READ
ONLY`, `statement_timeout`, a whitelist of serving views, and RLS. The same permission map is kept.

### 9.3 API

A data service per domain (repository + service functions, as `workforce/` already does) exposed as FastAPI routes:

- `GET /api/v2/{resource}` list with filters, sorting and keyset pagination; `GET /api/v2/{resource}/{id}`;
- `PUT` / `PATCH` with `If-Match: row_version` (optimistic locking), validation with Pydantic models, audit on every write;
- `POST /api/v2/query/{view}` for whitelisted serving views with typed filters (no free SQL from clients);
- `GET /api/v2/{resource}/{id}/history` from `audit.row_change`.

Existing `/api/v1` routes keep working; they move to the new services one module at a time.

### 9.4 Connection pooling

SQLAlchemy `QueuePool` (`pool_pre_ping`, small pool per process: web about 10, each job about 2) and
`max_connections` sized with headroom. `SET LOCAL` is transaction-scoped, so it stays correct with any pool. A separate
pooler is not needed for one server and is revisited only if there are several app servers.

Driver: `psycopg` (version 3) via SQLAlchemy's `postgresql+psycopg` dialect. The exact version is pinned in
`requirements.txt` after it is tested with the pinned SQLAlchemy.

## 10. AI and vector layer (pgvector)

| Table | Holds | Sensitivity |
|---|---|---|
| `ai.embedding_model` | name, dimensions, provider, version, active flag | none |
| `ai.document` | source (policy file, holiday calendar, SOP, FAQ, document), title, owner, sensitivity, content hash | per row |
| `ai.chunk` | document, chunk number, text, `tsvector` for keywords, `embedding vector(n)`, model id, content hash | inherits |
| `ai.qa_memory` | an approved question and answer pair (HR marks an answer as good), embedding, who approved, valid until | company |
| `ai.employee_note` | HR notes about a person (case notes), embedding | HR only, RLS |
| `ai.embed_queue` | rows waiting to be (re)embedded | none |

- **Search**: hybrid. Keyword (`tsvector`) and vector (HNSW index, cosine distance) results are combined, then filtered by
  RLS. This becomes a new `ContextSource` in `ai/context.py`, which was designed for exactly this swap.
- **Freshness**: a change to a source (policy file, document version, note) writes an outbox event; a worker splits the
  text, compares chunk hashes and embeds only new or changed chunks. A nightly job re-checks hashes. Changing the model
  means a new `embedding_model` row, a backfill into new rows, then a switch of the active flag (no downtime).
- **Producer** (decision D3): embeddings for personal material (notes, documents about a person) must be made on the
  server, so that text never leaves it. Non-personal material (policies, holiday calendar) could use an outside provider.
- **What is never embedded**: bank, PAN, Aadhaar, phone numbers, salary figures, selfie data. The existing masking in
  `ai/redact.py` runs before any text is sent outside.

## 11. Logging, audit and lineage

| What | Where | Kept |
|---|---|---|
| User actions (sign-in, uploads, approvals, sends, settings) | `audit.activity_log` (as today) | as today: kept |
| Row changes, old and new values | `audit.row_change` (trigger) | kept (business history) |
| Reads of sensitive data (payroll, documents, notes) | `audit.sensitive_read` | kept |
| Page-use counts (no user) | `audit.page_view_daily` | kept |
| Sync and job runs | `ops.sync_run`, `ops.job_run` | 30 days for sync runs (as today), job runs kept |
| Source batches and raw rows | `ingest.batch`, `ingest.raw_record` | raw API rows 13 months, file rows with the file's retention; batches kept |
| DQ issues | `ingest.dq_issue` | kept |
| Lineage | `src_batch_id`, `src_record_id` on curated rows; `ingest.lineage` for derived tables (day result from which files and rule version) | with the rows |
| Database server log | PostgreSQL log: connections, errors, statements slower than a threshold, DDL | 30 days |

Bank, PAN, IFSC and UAN values are masked in `audit.row_change` (as `payroll_employee_change` does today).

## 12. Operations

- **Backups**: nightly physical base backup (`pg_basebackup`) plus continuous WAL archiving to a separate folder (and the
  company file backup), which gives point-in-time restore to any minute in the last 30 days; a nightly logical dump
  (`pg_dump`, custom format) for portability; one before every deployment, as today.
- **Restore test**: a monthly job restores the latest backup into a scratch database and compares row counts; result in
  `ops.job_run`, alert on failure. The runbook covers full restore and point-in-time restore.
- **Monitoring** (`main.py monitor`, extended): connection, last base backup age, WAL archive failures, disk free,
  database size, long-running transactions, dead tuples, failed logins, partition creation done, stale syncs (as today).
- **Retention**: `docs/DATA_RETENTION.md` stays the single matrix; retention jobs implement it per table or partition.
  Backups keep purged data up to the backup period (as today, noted there).
- **Secrets**: `.env` on the server only (`DB_HOST`, `DB_NAME`, one user and password per role). `config/database.yaml`
  keeps only non-secret settings. Logs never print connection strings (as today).
- **Install** (needs approval, decision D1): PostgreSQL as a Windows service on this server, pgvector built for that
  PostgreSQL version following pgvector's own Windows instructions, `btree_gist` and `pg_trgm` (contrib, ship with
  PostgreSQL). Versions are chosen and written into the runbook at install time from the official release pages, not
  assumed here.

## 13. Migration from SQLite (zero data loss, with rollback)

### 13.1 Code changes before any data moves

1. `core/config.py`: backend `postgresql` (and remove the unused `mssql` profile, decision D4).
2. `database/connection.py`: PostgreSQL engine, real schemas (no flattening), RLS session variables.
3. Models: move tables into their domain schemas (section 6). On SQLite this changes nothing (schemas are flattened).
4. Alembic: one chain for both engines. PostgreSQL-only DDL (RLS, partitions, triggers, vector, extensions) is guarded
   by `if op.get_bind().dialect.name == "postgresql"`. A test asserts that after `upgrade head` the PostgreSQL schema
   matches the models (autogenerate compare is empty).
5. Engine-specific code: backup / restore commands, `ai/dataquery.py`, any case-sensitive `LIKE` (PostgreSQL `LIKE` is
   case-sensitive; SQLite's is not for ASCII), JSON-in-text columns, string times.

### 13.2 The copy tool

`main.py db-copy --source sqlite --target postgresql` copies every table in foreign-key order in batches, keeps primary
keys, resets identity sequences, converts types (text JSON to `jsonb`, text times to `time`), and then **verifies**: row
count per table and a checksum per table over a canonical form of each row. Any mismatch fails the run. It can run any
number of times (it truncates its own target first) until cutover. The reverse direction (`--source postgresql --target
sqlite`) exists for rollback and is tested the same way.

### 13.3 Steps

| Step | What | Where |
|---|---|---|
| M1 | Phases 1 to 3 merged; CI runs the test suite on SQLite and on PostgreSQL | repo |
| M2 | Install PostgreSQL + pgvector (approved), create roles and an empty database; `init-db` to head | server |
| M3 | Rehearsal: copy the latest **backup file** (never the live file) into PostgreSQL; verify; run the app against it on a staging port; compare Command Centre, M1 day, M2 day and payroll check outputs with SQLite | server, staging |
| M4 | Shadow run, at least one week: nightly re-copy from the nightly backup and the same comparisons, results logged | server |
| M5 | Cutover, outside 09:00 to 11:00 IST: stop web and scheduled tasks, SQLite backup, final copy, verify, set `DB_PROFILE` to PostgreSQL in `.env`, start, smoke tests, re-enable tasks (with your go-ahead) | server |
| M6 | Keep the SQLite file read-only for 90 days | server |

### 13.4 Rollback

- **Before any write on PostgreSQL**: set `DB_PROFILE` back to `sqlite_prod`; SQLite was not changed.
- **After writes on PostgreSQL**: stop tasks, run the reverse copy into a new SQLite file, verify, switch the profile.
  This works while the PostgreSQL schema is still the lifted one (Phase 1 shape); it is rehearsed in M3.
- **After new-only tables exist** (Phase 2 onwards): those tables have no SQLite home; rollback restores the PostgreSQL
  point-in-time backup instead of going back to SQLite.

## 14. Build phases (each its own PR to `develop`, with tests)

| Phase | Contents | Tests | Needs on the server |
|---|---|---|---|
| 1. Schema and migrations | PostgreSQL backend, domain schemas, foundation tables (`ref.company`, `ingest.*`, `audit.row_change`, `ops.outbox`), partitions, RLS scaffolding, copy tool with verify and reverse copy | full suite on SQLite; schema, copy and verify tests on PostgreSQL in CI (a Linux job with a PostgreSQL + pgvector service container, because the Windows runner cannot run service containers) | nothing |
| 2. Ingestion | landing / staging / curated for every source in section 4, DQ rules and issues, aliases, lineage | each source replayed twice gives the same result (idempotent); DQ cases; lineage | nothing |
| 3. API | roles, RLS policies, session variables, `/api/v2` services, optimistic locking, history endpoints, assistant data query on PostgreSQL | RLS tests per role (a user cannot read another department, payroll without permission), API tests | nothing |
| 4. AI and vectors | `ai.*` tables, chunking, embedding worker, hybrid search as a `ContextSource` | search quality on fixture policies; RLS on chunks; freshness after edits | the embedding model (decision D3) |
| 5. Cutover | runbook, backups with WAL archiving, monitoring, rehearsal M3, shadow M4, cutover M5 | rehearsal report, restore test | PostgreSQL install (D1) |

Phases 1 to 4 merge and run on SQLite in production without changing behaviour; PostgreSQL is used only after Phase 5.
The long-term domains of section 7 (leave rules, workflow, onboarding, documents, multi-company) get their tables in
Phase 1 only where foundations need them (`company_id`, outbox, workflow core); the rest arrives with each feature.

## 15. Decisions needed

| # | Decision | Recommendation |
|---|---|---|
| D1 | Install PostgreSQL and pgvector on this server (Windows service, local connections only) | Yes, at Phase 5, after the rehearsal plan is ready. Until then nothing is installed |
| D2 | Tests against PostgreSQL | In GitHub CI (Linux service container). Locally optional: Docker Desktop is present on this machine but not running; it would be used only if you agree |
| D3 | Who makes embeddings | A local model on the server for everything (no text leaves the server); it needs a Python package and a model download, which need your approval at Phase 4 |
| D4 | Remove the never-used `mssql` profile | Yes, replaced by `postgresql` |
| D5 | Retention of raw API rows | 13 months (covers a full year of comparison); HR / legal approval still open for the existing matrix |
| D6 | Scope of Phase 1 restructuring | Lift the 49 tables into domain schemas with the same names first (safe copy and rollback), then reshape table by table in later phases |
