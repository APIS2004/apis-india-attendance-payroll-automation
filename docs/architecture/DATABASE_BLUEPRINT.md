# APIS HR Portal: PostgreSQL + pgvector database blueprint

Status: **APPROVED** by the user on 2026-12-07 (revision 3), with every recommendation in section 19 accepted.
Revision 2 added APISIQ on a local model, SSE, speed targets, hardware and a source registry. Revision 3 applied review
suggestions: cut over right after Phase 1, raw rows stored only when they change, Redis deferred until measured, fixed
tools for key numbers, full timestamps for punches, data profiling before the copy, off-site backups with RPO / RTO, a
held-out AI test set and speed targets set up front; section 20 maps every module. Nothing in this document has been
built yet. Approval of the plan is not approval to install: each install (PostgreSQL, Ollama, any model download,
Redis if ever needed) and each merge to `main` still needs its own go-ahead. This file holds no secrets, no employee codes and no employee names; figures are
table-level row counts only.

## 1. Why, and what "done" looks like

The portal started as a set of tools on one SQLite file. The long-term plan is to replace Pocket HRMS and run HR end to
end in this application (attendance rules, leave, payroll, onboarding and exit, documents, approvals, several companies
and locations). That needs a database that:

- many users and scheduled jobs can write to at once, without `busy_timeout` waits;
- enforces who can see what inside the database, not only in Python (row-level security);
- keeps history of every change (who, when, old value, new value) and can be restored to any minute (point-in-time restore);
- stores AI material (policy text, Q and A memory, notes) as vectors next to the data, under the same access rules;
- keeps raw source data apart from cleaned data, so any figure can be traced back to the file or API answer it came from;
- stores everything that comes in, from APIs, uploads, inboxes, screens and future sources, through one registry;
- answers screens fast (25 ms server-side for reads) and runs the assistant, APISIQ, on a local model once the
  hardware allows it.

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
| PostgreSQL, Ollama on the server | none installed |
| Server hardware | 7.7 GB RAM, Intel Core 3 100U (6 cores), integrated graphics, no NVIDIA GPU (section 14) |
| Assistant | Groq + Gemini, streamed to the chat panel over SSE; no vectors; conversations not stored |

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
8. **PostgreSQL first.** Caches (in-process now, Redis only if measurements need it) are never the source of truth.
9. **Facts come from data, not from the model.** APISIQ answers numbers only from tool results.
10. **Every module, no exceptions.** This design applies to all modules and screens of the portal, today's and future
    ones: Command Centre, Module 1 (Head Office), Module 2 (Field Sales), Module 3 (Pocket HRMS data, staff), Module 4
    (payroll), Sync, Reports and Analytics, Settings, Administration and APISIQ. Section 20 shows how each one maps.
    A new module is accepted only if it uses the same schemas, landing, audit, access rules, speed targets and tests.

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
| Bizom inbox | Bizom report files arriving in the inbox folder | inbox job | daily | same path as uploads (file + raw rows) |
| HR holiday list (PDF) | yearly holiday list by state | `daily/holiday_list.py` | yearly | file + raw rows, then `ref.holiday` (source `HR_PDF`) |
| Module 4 salary sheets | protected salary workbooks | payroll import | monthly | file + raw rows, then `payroll.*` |
| APISIQ | test set, shadow comparisons, approved Q and A, (if D9) masked questions marked wrong | not stored today | continuous | `ai.*` |
| Any future source | biometric devices, other HR systems, webhooks, emails with attachments, CSV / Excel from any team | n/a | as configured | registered in `ingest.source` (section 8.1); nothing reaches curated tables without landing first |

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

- **Landing**: one `ingest.batch` per sync run or upload (source, started, finished, status, counts, file hash).
  `ingest.raw_record` holds one row per **distinct version** of a source row: `source`, `natural_key`, `payload jsonb`,
  `payload_hash`, `first_batch_id`, `first_seen_at`, `last_seen_at`, `seen_count`, unique on (`source`, `natural_key`,
  `payload_hash`). A row that comes back unchanged only moves `last_seen_at` and `seen_count`; the payload is never
  rewritten. Reason: the hourly master sync alone returns about 2,500 rows, 24 times a day, which would be about 22
  million rows a year if every answer were stored; storing changes only keeps it to thousands. Each batch still records
  how many rows it saw, how many were new versions and how many were unchanged. Files are different: every uploaded file
  is kept as a file object with its hash, and its rows are landed per file (a re-upload of the same hash is detected).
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
- Times are `timestamptz` in UTC; business dates are `date` in IST. **Punches are full timestamps** (`in_at`, `out_at`
  as `timestamptz`), never a bare `time`, because night shifts cross midnight. `work_date` is assigned by a rule (the
  shift's start date, or the punch's IST date when no shift is known) and stored with the rule version. Times that are
  only a time of day by nature (a shift's start and end, a permission window) stay `time`.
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

### 8.1 One registry for every source

Every source, today's and future ones, is a row in `ingest.source`: name, kind (`API_POLL`, `FILE_UPLOAD`, `INBOX`,
`MANUAL_ENTRY`, `WEBHOOK`, `DEVICE`), owner, schedule, expected columns or fields, parser version, target tables,
retention, and whether it holds personal data. A new source means: one registry row, one parser, one mapping to
curated tables, and tests; the landing, batch log, DQ checks, lineage, monitoring (stale source alert) and the Sync
Centre screen come for free. Screens where HR types data (permissions, routing, settings, payroll inputs) count as the
`MANUAL_ENTRY` source: the write goes straight to curated tables, and `audit.row_change` is its landing record.

### 8.2 Pipeline and rules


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
| Range checks | punches, pay | out before in (after night-shift handling), negative hours, pay outside band | DQ issue |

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

## 10. APISIQ: the assistant on a local model (Ollama), with pgvector

The HR Assistant is renamed **APISIQ** everywhere: the chat panel title and launcher, the system prompt ("You are
APISIQ, the APIS India HR assistant"), audit action names (`AI_CHAT` keeps its code, the label changes), the docs, and the
local model's name in Ollama (`apisiq`, built from a Modelfile that fixes the system prompt and settings).

### 10.1 Today (measured on `develop`)

- Two outside providers: Groq (Quick Assist, with a tool loop that reads the portal and runs read-only SQL) and Gemini
  (Deep Analyst, never given portal data). Failover between them in `ai/gateway.py`.
- The answer already streams to the chat panel over **server-sent events** (SSE): `meta`, `delta`, `activity`, `done`,
  `error` (`ai/gateway.py`, `api/routers/ai.py`, `frontend/src/features/assistant/sse.ts`).
- Policy text is read in full into the prompt; no vectors; conversations are not stored.

### 10.2 Target

```
 chat panel (SSE) --> /api/v1/ai/chat --> APISIQ orchestrator
                                          |-- cache: exact answers for data questions, semantic only for policy
                                          |-- router: data question / policy question / drafting
                                          |-- tools: fixed data tools first (10.8), calculator, portal reader,
                                          |          read-only SQL as a fallback (apis_readonly + RLS); no action
                                          |          tools (removed 2026-12-08: APISIQ only reads)
                                          |-- retrieval: pgvector hybrid search (ai.chunk, ai.qa_memory)
                                          '-- model: Ollama on the server (apisiq chat model + embedding model)
                                              [Groq / Gemini only until the switch-over gate in 10.6 is passed]
```

Ollama runs as a local service on `localhost` only; no text leaves the server once Groq and Gemini are removed.

### 10.3 Choosing the model ("best free LLM" is measured, not assumed)

The best open-weight model changes every few months, and the answer depends on the hardware (section 14). So the choice
is a test, repeated when new models appear:

1. Candidates: open-weight models with tool calling from the Ollama library whose licence allows company use (today's
   lists name families such as Qwen3, Gemma 4, Llama 3.x and gpt-oss; the exact tags and licences are checked on the day).
2. Each candidate runs the **APISIQ test sets** (10.5) on the actual hardware: the regression set and the held-out set.
3. Score: tool-call correctness, number accuracy, refusal when data is missing, Hindi and English mix, speed (time to
   first word, words per second), memory used.
4. Only candidates that meet the speed targets fixed in section 13 qualify; among them the best held-out score wins.
   The winner and its scores are written into `ai.model_eval` and the runbook; the model tag is pinned in settings.

Embeddings use a local Ollama embedding model chosen the same way (retrieval hit rate on the test set).

### 10.4 Fine-tuning, and what it can and cannot do

- **Facts are never trained into the model.** Attendance, headcount, pay and policy facts change daily; a trained model
  would answer from stale memory. Facts always come from tools (SQL over PostgreSQL) and retrieval (pgvector), and every
  number in an answer must come from a tool result.
- **What fine-tuning is for**: APISIQ's way of working: picking the right tool and view, writing correct read-only SQL
  for our schema, the answer format HR wants (tables, IST dates, codes), refusing what it must not answer, Hindi / English.
- **Method**: LoRA (a small add-on to the base model). Training data: (a) the APISIQ test-set style questions written by
  HR, (b) synthetic questions generated from the schema, each with SQL that is executed and checked, (c) policy Q and A
  pairs HR approves. **No real employee data** goes into training data. Training needs an NVIDIA GPU (section 14); the
  adapter is merged into the base model, converted to GGUF and imported with `ollama create` (Ollama's documented import
  path; its direct `ADAPTER` support covers only some model families, so merging first is the safe route).
- **Order**: first fixed tools (10.8) + prompt + retrieval on the chosen base model; these improve accuracy more than
  fine-tuning does. Fine-tune only where the held-out set shows a gap the tools cannot close.
- **Held-out set**: a part of the questions is never used for training or prompt tuning, so a fine-tuned model cannot
  pass by memorising its own test.

### 10.5 "100% accuracy": how it is defined and enforced

No language model is 100% right on every possible question, and the blueprint does not pretend otherwise. What can be
made 100% is this, and it is enforced by tests:

| Guarantee | How |
|---|---|
| 100% pass on the **regression set** (at least 300 questions: data, policy, drafting, refusals, permission checks) before any release | evaluation job; a release with one failure is blocked |
| A **held-out set** (at least 100 questions, written separately by HR, never used for training or prompt tuning) measures real accuracy | reported per release and per model; a drop blocks the release |
| Every number shown comes from the database | numbers in the answer are checked against the tool results; totals, differences and percentages are computed by SQL or the calculator tool, so they have a source too; a number with no source is removed and the answer marked |
| No answer outside the user's permissions | tools run as `apis_readonly` with RLS for that user; tested per role |
| Unsure means "I do not know" | refusal when no tool result or retrieved passage supports the answer |
| Every answer can be checked | the chat shows the sources (view, query, policy passage) under the answer |
| Wrong answers become tests | a "wrong answer" button stores the question (masked) for HR review; confirmed cases join the test set |

Storing questions for review is a change to today's rule (conversations are not stored), so it needs your approval
(decision D9) and an update to `docs/DATA_RETENTION.md`.

### 10.6 Removing Groq and Gemini (switch-over gate)

0. **Precondition**: the hardware of section 14 is in place. Until then Groq and Gemini stay as they are.
1. **Shadow**: for every question, the local model answers too, invisibly; both answers and tool calls are compared
   automatically (same tool calls, same numbers) and logged in `ai.shadow_result` (masked question, no answer text kept
   unless D9 allows).
2. **Gate**: 100% on the test set, at least 98% agreement on numbers in shadow over 2 weeks with every disagreement
   reviewed and the local answer judged right or equal, and the model speed targets fixed in section 13 met.
3. **Switch**: local model first, outside providers as fallback only, for 2 weeks.
4. **Remove**: delete the Groq and Gemini provider code, settings and keys from the server `.env`; update
   `docs/modules/HR_ASSISTANT.md`. Rollback before step 4 is a setting; after step 4 it is a code revert.

### 10.7 Vector tables (pgvector)

| Table | Holds | Sensitivity |
|---|---|---|
| `ai.embedding_model` | name, dimensions, Ollama tag, active flag | none |
| `ai.document` | source (policy file, holiday calendar, SOP, FAQ, document), title, owner, sensitivity, content hash | per row |
| `ai.chunk` | document, chunk number, text, `tsvector`, `embedding vector(n)`, model id, content hash | inherits |
| `ai.qa_memory` | HR-approved question and answer pairs, embedding, approver, valid until | company |
| `ai.employee_note` | HR case notes about a person, embedding | HR only, RLS |
| `ai.schema_doc` | a description of every serving view and column, embedded, so APISIQ finds the right view for SQL | none |
| `ai.model_eval`, `ai.eval_case`, `ai.eval_run` | the test set, runs and scores per model | none |
| `ai.shadow_result` | shadow comparisons (10.6) | masked |
| `ai.embed_queue` | rows waiting to be (re)embedded | none |

- **Search**: hybrid keyword (`tsvector`) plus vector (HNSW, cosine), merged, then filtered by RLS; a new `ContextSource`
  in `ai/context.py`, which was built for this swap.
- **Freshness**: a change writes an outbox event; a worker re-embeds only changed chunks (hash compare); a nightly job
  re-checks. A new embedding model is a new row, a backfill, then a switch (no downtime).
- **Never embedded**: bank, PAN, Aadhaar, phone numbers, salary figures, selfie data. `ai/redact.py` keeps masking.

### 10.8 Fixed tools for key numbers

Free SQL written by a model is the most common source of wrong numbers. Key questions therefore go to parameterised
tools that run tested queries:

| Tool | Answers |
|---|---|
| `get_attendance(employee or group, from, to)` | day statuses, late / early, missing punches, leave, for a person or a team |
| `get_headcount(date, group by)` | active headcount by Head Office / Plant / Sales, department, location, HOD (Head Office overrides applied) |
| `get_leave(employee or group, from, to)` | leave taken and applications |
| `get_pay_summary(month, group)` | payroll totals and checks (only with `VIEW_PAYROLL`) |
| `get_sales_day(employee or team, date)` | field sales status, warning signs, risk score |
| `get_sync_status()`, `get_data_issues(kind)` | data freshness and open data-quality issues |
| `calculate(expression over tool results)` | sums, differences, percentages, averages |

Each tool has its own tests and runs under the user's permissions. The existing `read_portal` and read-only SQL tools
stay as fallbacks for questions no fixed tool covers; the evaluation reports how often the fallback is used, and
frequent fallback questions become new fixed tools.

## 11. Caching and live updates: PostgreSQL first, Redis only if measured

For 731 users on one server, PostgreSQL with the right indexes, precomputed summaries and a small in-process cache is
expected to meet the 25 ms read budget. Redis is therefore **deferred**: it is added only if the latency tests of
section 13 show a route that cannot meet its budget otherwise. This also avoids running WSL2 (which Redis needs on
Windows) on a 7.7 GB machine.

| Need | Without Redis (default) | If Redis is added later |
|---|---|---|
| Fast reads of lists and dashboards | indexes on every filter, keyset pagination, narrow views, summaries precomputed after each ingestion batch into `ops.agg_cache` (jsonb, ready to send), plus an in-process LRU cache keyed by data version | the same keys in Redis, shared across processes |
| Cache invalidation | each write bumps a data version per domain (`ops.data_version`) through the outbox; cache keys include the version, so stale entries are never read | same |
| APISIQ answer cache | **exact match only for data questions**: key = masked question + parameters + data version + user scope. **Semantic match only for policy questions** (embedding similarity in pgvector), because a similar data question may be about another person or date | same rules, stored in Redis |
| Locks for sync jobs | PostgreSQL advisory locks (replacing file locks) | Redis locks with expiry |
| Rate limits across processes | a small PostgreSQL table, or the in-process limiter while the web app runs as one process | Redis counters |
| Job queues (embeddings, mail, ingestion) | `ops.outbox` table with `FOR UPDATE SKIP LOCKED` workers | Redis streams, outbox stays the durable record |
| Live updates between processes | PostgreSQL `LISTEN` / `NOTIFY` | Redis pub/sub |

Decision rule (D7): add Redis only when a route misses its budget in the load test after indexing and precomputing, and
the profile shows the database round trip is the cause. Then: localhost only, password in `.env`, never the source of
truth, Windows route chosen at that time (Redis documents WSL2, Docker or Memurai).

## 12. SSE in the chat panel

SSE already works (10.1). The upgrade makes it robust and fast:

- **Immediate acknowledgement**: the server sends `meta` (and a `status` event "thinking / reading data") at once, before
  the model starts, so the panel reacts within the latency target even when the model is slow.
- **Event ids and resume**: every event has an `id`; a dropped connection reconnects with `Last-Event-ID` and continues
  from a short buffer of the answer's events (in memory while the web app is one process, otherwise a PostgreSQL table
  with a few minutes' expiry).
- **Heartbeat**: a comment line every 15 seconds so proxies do not close an idle stream; response buffering switched off
  in the IIS / reverse-proxy config (`deploy/iis`).
- **Events**: `meta`, `status`, `activity` (tool calls), `sources`, `delta`, `card` (proposed actions), `metrics` (time to
  first word, total time, cache hit), `done`, `error`.
- **Stop**: the stop button cancels the model call on the server, not only in the browser.
- **Other live screens**: the same SSE channel can push sync progress, upload progress and Command Centre updates
  (fed by PostgreSQL `LISTEN` / `NOTIFY`), replacing polling.

## 13. Speed targets (the 25 ms budget)

A 25 ms target is realistic for data reads and for the first event of a chat answer. It is not physically possible for
a language model to finish an answer in 25 ms on any hardware this server could have, so model targets are separate.
**All targets are fixed here, before any model is tested**, so the model test (10.3) and the switch-over gate (10.6)
check against them instead of the other way round.

| Path | Target (server-side, p95) | How |
|---|---|---|
| API read, cached or precomputed | 25 ms or less | `ops.agg_cache` / in-process cache, JSON ready to send |
| API read, simple (one employee, one day, indexed lists) | 25 ms or less | indexes on every filter, keyset pagination, narrow serving views, warm connection pool |
| Dashboards and reports | 25 ms or less | precomputed after each ingestion batch, never computed on page open |
| Writes (save a record) | 50 ms or less | single transaction; heavy follow-up work goes to the outbox queue |
| Chat: first SSE event (`meta` / `status`) | 25 ms or less | sent before any model or tool work |
| Chat: exact cache hit, full answer | 25 ms or less | answer cache (11) |
| Chat: first word from the model | 2 seconds or less | GPU (section 14), model kept loaded, short prompts, fixed tools |
| Chat: complete data answer with tools | 8 seconds or less | fixed tools (10.8), at most 3 tool steps for common questions |
| Chat: local model compared with today | no slower than the Groq times measured over the same 2-week shadow period | `metrics` events logged for both |
| Large exports and month-end jobs | not in the budget | background jobs with progress over SSE |

The model numbers (2 s and 8 s) are proposals for decision D12. Measured, not assumed: every response carries
`Server-Timing`; p50 / p95 / p99 per route go to `ops.latency_daily`; the monitor alerts when a route breaks its budget
for a day; a load test with typical traffic runs before each release that touches the data layer.

## 14. Hardware: the server must be upgraded first

Measured on this server (2026-12-04): **7.7 GB RAM**, Intel Core 3 100U (6 cores, 8 threads, a laptop-class CPU),
integrated Intel graphics, **no NVIDIA GPU**, 165 GB free on C: and 122 GB on D:.

That is enough for PostgreSQL with the app, but **not** for running a useful local language model at the same
time, and fine-tuning on it is not possible. Running a model in the remaining memory would push the database into swap
and break the speed targets for everyone.

| Option | What | Effect |
|---|---|---|
| A (recommended) | Upgrade this server: RAM to at least 32 GB, plus one NVIDIA GPU with at least 16 GB of video memory if the chassis allows | everything on one machine; local model fast enough for chat |
| B | A second machine on the company network for Ollama (GPU, 32 GB+ RAM), reachable only from this server | database server stays light; AI scales on its own |
| C | No new hardware | PostgreSQL and pgvector go ahead; Groq / Gemini stay; local model and fine-tuning wait |

**No local-model work starts before the hardware is approved and installed**; Phase 5 is a separate project.
Fine-tuning runs on the GPU machine (A or B). Renting a cloud GPU is possible only with synthetic, non-personal training
data, and needs your approval (decision D10).

## 15. Logging, audit and lineage

| What | Where | Kept |
|---|---|---|
| User actions (sign-in, uploads, approvals, sends, settings) | `audit.activity_log` (as today) | as today: kept |
| Row changes, old and new values | `audit.row_change` (trigger) | kept (business history) |
| Reads of sensitive data (payroll, documents, notes) | `audit.sensitive_read` | kept |
| Page-use counts (no user) | `audit.page_view_daily` | kept |
| Sync and job runs | `ops.sync_run`, `ops.job_run` | 30 days for sync runs (as today), job runs kept |
| Source batches and raw rows | `ingest.batch`, `ingest.raw_record` (distinct versions only) | raw API versions 13 months after `last_seen_at`, file rows with the file's retention; batches kept |
| DQ issues | `ingest.dq_issue` | kept |
| Lineage | `src_batch_id`, `src_record_id` on curated rows; `ingest.lineage` for derived tables (day result from which files and rule version) | with the rows |
| Database server log | PostgreSQL log: connections, errors, statements slower than a threshold, DDL | 30 days |

Bank, PAN, IFSC and UAN values are masked in `audit.row_change` (as `payroll_employee_change` does today).

## 16. Operations

- **Recovery targets** (decision D13): RPO (most data that may be lost) **5 minutes**; RTO (longest time to be working
  again) **2 hours** for a database fault, **1 working day** if the whole server is lost. These drive the setup below.
- **Backups**: nightly physical base backup (`pg_basebackup`) plus continuous WAL archiving (`archive_timeout` of
  5 minutes, to meet the RPO), which gives point-in-time restore to any minute in the last 30 days; a nightly logical
  dump (`pg_dump`, custom format) for portability; one before every deployment, as today.
- **Off-site copy**: WAL archives and base backups on the same disk do not survive a disk or server failure. Both are
  copied to a second machine or company network storage (to be named by APIS) within the RPO, along with the uploaded
  files store (`data/files`), the month-end archives and the outbox. Today's docs already note that a file-level backup
  of the server is not verified; this closes that gap. The copy is checked by the monthly restore test, which restores
  **from the off-site copy**, not from the local one.
- **Restore test**: a monthly job restores the latest backup into a scratch database and compares row counts; result in
  `ops.job_run`, alert on failure. The runbook covers full restore and point-in-time restore.
- **Monitoring** (`main.py monitor`, extended): connection, last base backup age, WAL archive failures, disk free,
  database size, long-running transactions, dead tuples, failed logins, partition creation done, stale syncs (as today).
- **Retention**: `docs/DATA_RETENTION.md` stays the single matrix; retention jobs implement it per table or partition.
  Backups keep purged data up to the backup period (as today, noted there).
- **Secrets**: `.env` on the server only (`DB_HOST`, `DB_NAME`, one user and password per role). `config/database.yaml`
  keeps only non-secret settings. Logs never print connection strings (as today).
- **Ollama** (Phase 5, and Redis if ever added): services started at boot, bound to localhost (or, for Ollama on a
  second machine, reachable only from this server through the firewall); monitored for up / memory / queue length;
  model tags pinned in settings so an update never changes the model silently. Model files live on D:.
- **Install** (needs approval, decision D1): PostgreSQL as a Windows service on this server, pgvector built for that
  PostgreSQL version following pgvector's own Windows instructions, `btree_gist` and `pg_trgm` (contrib, ship with
  PostgreSQL). Versions are chosen and written into the runbook at install time from the official release pages, not
  assumed here.

## 17. Migration from SQLite (zero data loss, with rollback)

### 17.1 Code changes before any data moves

1. `core/config.py`: backend `postgresql` (and remove the unused `mssql` profile, decision D4).
2. `database/connection.py`: PostgreSQL engine, real schemas (no flattening), RLS session variables.
3. Models: move tables into their domain schemas (section 6). On SQLite this changes nothing (schemas are flattened).
4. Alembic: one chain for both engines. PostgreSQL-only DDL (RLS, partitions, triggers, vector, extensions) is guarded
   by `if op.get_bind().dialect.name == "postgresql"`. A test asserts that after `upgrade head` the PostgreSQL schema
   matches the models (autogenerate compare is empty).
5. Engine-specific code: backup / restore commands, `ai/dataquery.py`, any case-sensitive `LIKE` (PostgreSQL `LIKE` is
   case-sensitive; SQLite's is not for ASCII), JSON-in-text columns, string times.

### 17.2 Profile and clean the SQLite data first

SQLite accepts values PostgreSQL rejects (text in a date or number column, over-long strings, invalid JSON, broken
foreign keys, codes that differ only by case or spaces). Before the first rehearsal, `main.py db-profile` reads a backup
copy and reports per table and column: type violations, lengths over the PostgreSQL limit, invalid JSON, orphan
references, duplicate keys after trimming and upper-casing codes, and unparseable times. Each finding is fixed at the
source (a code fix or an HR correction) or, if it cannot be fixed, the row is copied into `ingest.quarantine` with the
reason, so nothing is silently dropped. The rehearsal starts only when the profile is clean or every finding is
quarantined and listed.

Employee codes: one rule, enforced in the database: a `CHECK (code = upper(btrim(code)))` on every code column, and the
copy normalises codes before loading; lookups therefore never depend on case. (`citext` was considered; the check keeps
plain `varchar` and its indexes simple.)

### 17.3 The copy tool

`main.py db-copy --source sqlite --target postgresql` copies every table in foreign-key order in batches, keeps primary
keys (with `OVERRIDING SYSTEM VALUE` for identity columns), then sets every identity / sequence to the maximum key, converts types (text JSON to `jsonb`, text times to `time`), and then **verifies**: row
count per table and a checksum per table over a canonical form of each row. Any mismatch fails the run. It can run any
number of times (it truncates its own target first) until cutover. The reverse direction (`--source postgresql --target
sqlite`) exists for rollback and is tested the same way.

### 17.4 Steps: cut over right after Phase 1

The cutover happens **as soon as the tables are lifted and verified**, before any new tables or features are built. This
keeps the rollback simple: at cutover the PostgreSQL schema is the same shape as SQLite, so the reverse copy always works.
Ingestion, history, APIs, vectors and APISIQ are then built on PostgreSQL.

| Step | What | Where |
|---|---|---|
| M1 | Phase 1 merged: PostgreSQL backend, lifted schema, `db-profile`, `db-copy` with verify and reverse copy; CI runs the suite on SQLite and on PostgreSQL | repo |
| M2 | Install PostgreSQL + pgvector (approved), create roles and an empty database; `init-db` to head; backups with WAL archiving and the off-site copy working before any data arrives | server |
| M3 | Profile a backup copy; fix or quarantine findings | server (read-only on the backup) |
| M4 | Rehearsal: copy the latest **backup file** (never the live file); verify; run the app against it on a staging port; compare Command Centre, M1 day, M2 day and payroll check outputs with SQLite; rehearse the reverse copy too | server, staging |
| M5 | Shadow week: nightly re-copy from the nightly backup and the same comparisons, results logged | server |
| M6 | Cutover, outside 09:00 to 11:00 IST: stop web and scheduled tasks, SQLite backup, final copy, verify, set `DB_PROFILE` to PostgreSQL in `.env`, start, smoke tests, re-enable tasks (with your go-ahead) | server |
| M7 | Keep the SQLite file read-only for 90 days | server |

### 17.5 Rollback

- **Before any write on PostgreSQL**: set `DB_PROFILE=dev_sqlite` and `DB_SQLITE_PATH` to the kept file (the `sqlite_prod` profile was removed after the cutover); SQLite was not changed.
- **After writes on PostgreSQL, until Phase 2 merges**: stop tasks, run the reverse copy into a new SQLite file, verify,
  switch the profile. The schema is still the lifted shape, and this path is rehearsed in M4.
- **From Phase 2 onwards**: PostgreSQL is the only database; rollback of a release is an Alembic downgrade or a
  point-in-time restore (from the off-site copy if needed). The SQLite route is closed on purpose once the 90 days pass.

## 18. Build phases (each its own PR to `develop`, with tests)

| Phase | Contents | Tests | Needs on the server |
|---|---|---|---|
| 1. Lift and migrate | PostgreSQL backend, the 49 tables lifted into domain schemas (same names and shapes), `db-profile`, `db-copy` with verify and reverse copy, backup / restore commands for PostgreSQL, `ai/dataquery.py` on PostgreSQL | full suite on SQLite and on PostgreSQL in CI (a Linux job with a PostgreSQL + pgvector service container, because the Windows runner cannot run service containers); copy round trip SQLite to PostgreSQL to SQLite is identical | nothing to merge |
| Cutover | steps M2 to M7 of 17.4, with backups, off-site copy and monitoring live first | rehearsal report, restore test from the off-site copy | PostgreSQL install (D1), off-site location (D13) |
| 2. Foundations and ingestion | `ref.company`, `ingest.*` (registry, distinct-version landing, quarantine, DQ, lineage), `audit.row_change`, `ops.outbox`, partitions, full punch timestamps, then every source of section 4 | each source replayed twice gives the same result; unchanged rows add no raw versions; DQ cases; night-shift punches | nothing |
| 3. API and speed | roles, RLS, session variables, `/api/v2` services, optimistic locking, history endpoints, precomputed summaries, cache with data versions, `Server-Timing` and latency log, advisory locks, `LISTEN` / `NOTIFY` | RLS tests per role; API tests; load test against section 13; cache correctness (no stale or cross-scope reads) | Redis only if D7's rule triggers |
| 4. APISIQ foundations | rename to APISIQ, SSE upgrade (12), fixed tools and calculator (10.8), exact / semantic answer cache rules, `ai.*` tables, chunking, embedding worker, hybrid search, regression and held-out sets with the evaluation job | evaluation with a recorded model stub in CI; tool tests; SSE resume and cancel tests; RLS on chunks | an embedding model (D3, D8) |
| 5. Local model and switch-over | separate project after the hardware: model test (10.3), fine-tuning where needed (10.4), shadow, gate, switch, removal of Groq and Gemini (10.6) | 100% regression set, held-out score, shadow agreement, model speed targets | hardware (D10) |

Status (2026-12-07): Phase 1 merged (PR #74). Phases 2 to 5 are built in one PR, on the user's instruction, with
these differences from the table above:

- Partitions: not added. Raw records are stored once per distinct version and row history covers master and
  hand-typed tables only, so the volumes are small; partitioning waits for a measured need.
- Phase 3: no `LISTEN` / `NOTIFY` and no advisory locks yet (one web process and file locks on one server serve
  today); no load test against section 13 beyond `Server-Timing` and the daily latency table, which measure it in
  production.
- Phase 4: the vector column is a JSON list on every database; with pgvector enabled the search casts it and uses an
  HNSW index per model. On the server pgvector is built but blocked by Windows Application Control, so search uses
  PostgreSQL full text plus cosine in Python. SSE: event ids and a heartbeat; resuming an answer after a dropped
  connection and a server-side stop are not built (closing the stream stops the answer, as before).
- Phase 5: the Ollama provider, shadow mode, evaluation, gate and switch are built and off by default; Groq and
  Gemini stay until the gate passes on the upgraded hardware (D10) and an administrator runs `main.py ai-switch`.

The cutover sits between Phase 1 and Phase 2. The long-term domains of section 7 (leave rules, workflow, onboarding, documents, multi-company)
arrive with each feature after Phase 2.

## 19. Decisions (recommendations approved 2026-12-07)

Still open as inputs, not decisions: the off-site backup location (D13) and the hardware purchase itself (D10).

| # | Decision | Approved recommendation |
|---|---|---|
| D1 | Install PostgreSQL and pgvector on this server (Windows service, local connections only) | Yes, right after Phase 1 merges, for the cutover. Until then nothing is installed |
| D2 | Tests against PostgreSQL | In GitHub CI (Linux service container). Locally optional: Docker Desktop is present on this machine but not running; it would be used only if you agree |
| D3 | Who makes embeddings | A local Ollama embedding model (no text leaves the server); the download needs your approval at Phase 4 |
| D4 | Remove the never-used `mssql` profile | Yes, replaced by `postgresql` |
| D5 | Retention of raw API rows | 13 months (covers a full year of comparison); HR / legal approval still open for the existing matrix |
| D6 | Scope of Phase 1 | Lift the 49 tables into domain schemas with the same names and shapes, cut over, then reshape on PostgreSQL |
| D7 | Redis | Deferred. Added only if the load test shows a route that misses its budget after indexing and precomputing (section 11) |
| D8 | Install Ollama | Embedding model at Phase 4 if it fits in memory next to PostgreSQL (measured first); the chat model only in Phase 5, as a Windows service bound to localhost (or on the AI machine of option B); models chosen by the test in 10.3 |
| D9 | Store masked questions that users mark as wrong, for HR review and the test set | Yes, masked, HR-only, kept 12 months; this changes today's "conversations are not stored" rule and the retention matrix |
| D10 | Hardware for the local model and fine-tuning | Option A of section 14 (32 GB RAM + NVIDIA GPU with 16 GB+); without it, Phase 5 waits and Groq / Gemini stay |
| D11 | What "100% accuracy" means | 100% on the regression set, a held-out set that reports real accuracy, and numbers only from database tools (section 10.5) |
| D12 | Speed targets | 25 ms p95 server-side for reads, cache hits and the first chat event; model: first word 2 s, data answer 8 s, and no slower than Groq today (section 13), fixed before the model test |
| D13 | Backup recovery targets and off-site location | RPO 5 minutes, RTO 2 hours (1 working day if the server is lost); APIS names the second machine or network storage for the off-site copy |

## 20. Every module on this design

All modules move together at the cutover (they share one database), and each later phase is done for **every** module,
not only for the one that prompted it. Pages are as listed in `api/navigation.py` on `develop`.

| Module and pages | Data it owns (target schema) | Sources it lands (section 4) | Reads from | APISIQ fixed tools (10.8) | Speed and live updates |
|---|---|---|---|---|---|
| **Command Centre** | none of its own; `ops.agg_cache` summaries | none | every domain, through serving views | `get_headcount`, `get_attendance`, `get_sync_status`, `get_data_issues` | fully precomputed after each batch; live via SSE |
| **Module 1, Head Office attendance**: daily overview, upload, insights, approve emails, automation, routing master, API mode, staff directory | `attendance.day_result`, permissions, on duty, monthly summaries; `hr.routing_overlay`; `comms.mail_item` | Attendance Summary, Permission and On Duty files; typed permissions; routing Excel; Pocket HRMS punches and day status (API mode) | `hr`, `ref.holiday`, `attendance` | `get_attendance`, `get_leave` | day and month views precomputed; upload progress over SSE |
| **Module 2, Field Sales**: overview, upload centre, day insights, approve emails, automation, routing check, needs checking, calibration, selfie checks, day map, sales staff and routing | `sales.*`, `comms.mail_item` | Bizom 20447, 4218, 6472, multi-day report, inbox | `hr` (identity, Head Office overrides from `ref.setting`), `ref.holiday` | `get_sales_day`, `get_attendance` | day views precomputed; locations and calls in monthly partitions with retention |
| **Module 3, Pocket HRMS data and staff**: staff directory data, API mode, holidays, lookups, reporting lines | `hr.*`, `ref.lookup`, `ref.holiday`, `attendance.punch_day`, `attendance.day_status` | all Pocket HRMS APIs | landing only | `get_headcount`, `get_data_issues` | sync progress over SSE; DQ issues with a life cycle (8.2) |
| **Module 4, Payroll**: dashboard, run, salary master, payslip sharing, policy, latest salary, payroll check, expense claims | `payroll.*` (salary master with history, runs, lines, events, dispatch, statutory settings, external salary snapshots) | Pocket HRMS salary; salary sheets; HR inputs | `attendance`, `leave`, `hr` | `get_pay_summary` (only with `VIEW_PAYROLL`) | run calculation as a background job; masked bank / PAN columns; sensitive reads audited |
| **Sync centre** | `ops.sync_run`, `ingest.batch` | none (shows all) | `ingest`, `ops` | `get_sync_status` | live over SSE |
| **Reports and Analytics**: analytics and forecast, attendance, employee, email logs, data sync and quality, timesheets and projects | none (serving views) | timesheets, projects, expenses stay live from Pocket HRMS | every domain | all read tools | heavy reports as background exports |
| **Settings** (Head Office, Sales) | `ref.setting` with history | typed by HR (`MANUAL_ENTRY` source) | none | none | data version bump invalidates caches |
| **Administration**: users, audit log, page use, database page | `security.*`, `audit.*` | none | `security`, `audit`, catalogue views | none (admin only) | database page (`api/routers/database.py`) already lists tables per schema on non-SQLite engines; its schema list (`LOGICAL_SCHEMAS`) gains the new schemas |
| **APISIQ** (chat panel on every page) | `ai.*` | policies, documents, approved Q and A | serving views under the user's RLS | all of the above | first SSE event 25 ms; targets in section 13 |
| **Future modules** (leave, onboarding and exit, documents, workflow, multi-company; section 7) | their own schema from section 6 | registered in `ingest.source` | through serving views | a fixed tool per key number | same targets |

Per phase, for every module:

| Phase | What every module gets |
|---|---|
| 1 and cutover | its tables lifted and verified; its screens tested against PostgreSQL in the rehearsal and shadow week |
| 2 | its sources landed through the registry, history in `audit.row_change`, DQ rules, lineage |
| 3 | RLS policies and tests for its tables, `/api/v2` services, precomputed summaries, latency budget checked per page |
| 4 | its fixed APISIQ tools, its documents and policies in the vector store where relevant |
| 5 | covered by the local model's regression and held-out sets (questions per module) |

Done for the whole project means every row of the first table is ticked in every phase, checked by a per-module test
list in CI.
