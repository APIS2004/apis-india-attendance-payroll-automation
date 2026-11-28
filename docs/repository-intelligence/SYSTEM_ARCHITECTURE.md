# System Architecture

## 1. Architectural style

**Modular monolith, single process + scheduled CLI processes, shared relational database.**

- One FastAPI app (`api.main:create_app`, factory) serves the API **and** the built SPA (`frontend/dist`) from one origin — no CORS needed by default.
- Unattended work runs as **separate short-lived processes** (`main.py run-daily`, `backup`, `monthly`, `sales-run-daily`, `sales-monthly`, `sales-photos`) launched by Windows Task Scheduler. They import the same Python modules and use the same database; a file lock in `<storage>/locks/<job>.lock` prevents concurrent runs of the same job.
- Modules communicate **in-process by direct function calls**; there is no message bus, queue, cache or background worker (`NOT FOUND`: no Celery/RQ/Redis/APScheduler).
- Two business modules (`daily` = Head Office, `sales` = Field Sales) are deliberately independent (separate tables, settings keys, mail items, job history, routers) and share only infrastructure.

## 2. Component diagram

```mermaid
flowchart LR
  subgraph Client["Browser (HR user)"]
    SPA["React SPA<br/>frontend/src"]
  end
  subgraph Server["Windows Server / HR PC"]
    IIS["IIS reverse proxy<br/>deploy/iis/web.config<br/>(optional; HTTPS)"]
    subgraph App["Python process: main.py serve (Uvicorn)"]
      MW["security_middleware<br/>CSRF header, CSP, no-store"]
      Deps["api/deps.py<br/>current_principal / require(Perm)"]
      R1["Module 1 routers<br/>daily, mail, employees, reports,<br/>automation, settings, database, overview"]
      R2["Module 2 router<br/>api/routers/sales.py"]
      RS["Shared routers<br/>auth, holidays, feedback, /api/health"]
      D["daily/* (Head Office logic)"]
      S["sales/* (Field Sales logic)"]
      ING["ingestion/* (inspect, read, reshape)"]
      SEC["security/* (auth, RBAC, audit)"]
      CORE["core/* (config, logging, time)"]
    end
    Jobs["Task Scheduler → main.py run-daily / backup /<br/>monthly / sales-run-daily / sales-monthly / sales-photos"]
    DB[("SQLite WAL<br/>or SQL Server")]
    FS[("storage/: uploads, outbox, archive,<br/>backups, locks, inbox")]
    ENV[".env secrets"]
  end
  Gmail["Google OAuth + Gmail API"]
  S3["Bizom S3 image buckets"]
  OSM["OpenStreetMap tiles"]

  SPA -->|HTTPS| IIS --> MW
  SPA -. "no-login mode: direct 127.0.0.1" .-> MW
  MW --> R1 & R2 & RS
  R1 & R2 & RS --> Deps --> SEC
  R1 --> D
  R2 --> S
  D & S --> ING
  D & S --> DB
  D & S --> FS
  D -->|daily/mailer.py| Gmail
  S -->|uses daily/mailer.py| Gmail
  S -->|sales/photos.py| S3
  SPA -->|Leaflet| OSM
  Jobs --> D & S
  CORE --> ENV
```

## 3. Entry points

| Entry point | File | Notes |
|---|---|---|
| CLI | `main.py` (`build_parser`) | 22 sub-commands; `--demo` swaps env to `storage/demo` before settings load |
| Web server | `main.py serve` → `uvicorn.run("api.main:create_app", factory=True)` | refuses non-loopback host when `auth.mode=none` |
| ASGI factory | `api/main.py: create_app(settings, engine, frontend_dist)` | testable; mounts routers + SPA |
| Alembic | `alembic.ini` + `database/migrations/env.py` | offline mode refused; normally via `main.py init-db` |
| SPA | `frontend/src/main.tsx` → `App.tsx` | routes `/modules`, `/sales/*`, Module 1 pages from server-provided navigation |
| Windows | `start.bat` (port **8001**, no-login), `stop.bat`, `enable_always_on_boot.bat`, `deploy/scripts/*.ps1` | |

## 4. Request lifecycle (generic)

```mermaid
sequenceDiagram
  participant B as Browser (SPA)
  participant M as security_middleware
  participant G as require(Perm) / current_principal
  participant R as Router
  participant L as daily/* or sales/*
  participant DB as Session (session_scope)
  B->>M: fetch /api/v1/... (cookie, X-APIS-Request: 1)
  M-->>B: 403 if unsafe method without header
  M->>R: dispatch
  R->>G: Depends(require(Perm.X))
  G->>DB: auth.mode=none → default principal (ADMIN) / local → decode JWT, load user+roles+perms
  G-->>B: 401 / 403 (AuthorizationError handler)
  G->>G: re-issue sliding cookie
  R->>L: business call (same Session)
  L->>DB: ORM reads/writes (flush)
  R-->>M: JSON / file / HTML (route may set stricter CSP)
  M-->>B: + nosniff, Referrer-Policy, CSP, Cache-Control: no-store
  Note over DB: get_db() commits after the handler returns,<br/>rolls back on exception
```

Key property: **one DB transaction per request** (`api/deps.get_db` → `database.connection.session_scope`). Side effects that leave the process (Gmail sends, file writes) happen **inside** that transaction — see `CODE_QUALITY_ASSESSMENT.md` §3.1.

## 5. Critical execution flow — Module 1 daily upload → emails

```mermaid
sequenceDiagram
  actor HR
  participant UI as UploadPage.tsx
  participant API as POST /api/v1/days/upload
  participant SVC as daily/service.py
  participant ING as ingestion/*
  participant AN as daily/analysis.py
  participant EMP as daily/employees.py + routing.py
  participant MAIL as daily/mail.py
  participant GM as daily/mailer.py → Gmail
  participant DB as DB
  HR->>UI: choose master / Attendance Summary / Permission / On Duty + Manual|Auto
  UI->>API: multipart (hrms, permission, onduty, master, send_mode)
  opt master workbook
    API->>EMP: read_master_file → import_rows (add/update only) → apply_workbook (switches)
  end
  API->>SVC: upload_files_and_send
  SVC->>ING: inspect_file (type, size, macros, encryption) → read_raw
  SVC->>SVC: identify() by columns (HRMS / PERMISSION / ONDUTY; Bizom refused)
  SVC->>SVC: one date only; merge with stored files of the day; 409 unless replace
  SVC->>AN: classify(rows, rules) → apply_permissions → apply_onduty → apply_holiday_list
  SVC->>EMP: apply_master (fill HOD/team/manager; drop Left; drop out-of-scope Sales)
  SVC->>AN: build_insights (ALL / per Category / per HOD scopes, highlights)
  SVC->>DB: DayUpload(is_current) + EmployeeDay rows; old upload is_current=False; audit DAY_UPLOAD
  SVC->>SVC: wait_for_permission and no Permission Report? → stop (no emails)
  SVC->>MAIL: build_plan → routing.recipients → MailItem per recipient (PENDING/HELD/DISABLED/DUPLICATE)
  alt Auto
    MAIL->>MAIL: render (HTML + text + xlsx + dashboard)
    MAIL->>GM: send (test: .eml to outbox | live: Gmail API), 3 attempts, back-off
    MAIL->>DB: MailItem.status SENT/SAVED/FAILED/TEST_SENT + EmailLog + audit MAIL_SEND
  else Manual
    UI-->>HR: "N email(s) ready" → MailPage → POST /days/{d}/mail/approve
  end
  API->>DB: commit (end of request)
```

## 6. Critical execution flow — Module 1 scheduled daily job

`main.py run-daily` → `daily/jobs.py: run_daily`:

1. `job_lock("daily")` (O_EXCL lock file; stale after 120 min).
2. Session A: `mark_abandoned`, `start_job` (`job_run` RUNNING) — committed.
3. Session B: `_daily()` — `scan_inbox` (identify every file), pick the day's newest HRMS/PERMISSION/ONDUTY files whose SHA differs from stored, `process_files`, Permission gate, `build_plan` (if new files or none planned), **render every item before sending any**, send if Auto, move files to `inbox/processed/<date>/`.
4. Session C: `finish_job` + `alert()` on FAILED/PARTIAL.
5. Exception path: record FAILED + alert, re-raise → exit code 3. Exit codes: 0 ok, 1 partial, 3 failed, 4 locked.

Field Sales equivalent: `sales/jobs.py: run_daily` (inbox `<storage>/sales_inbox`, `sales/jobs.py:32`; processed Bizom files are **deleted** with `unlink`, not moved, `sales/jobs.py:154`).

## 7. Critical execution flow — Field Sales upload

```mermaid
flowchart TD
  U["POST /api/v1/sales/upload<br/>(files[], expect[], replace)"] --> K["bizom.read_rows + kind_of<br/>(box/kind check)"]
  K --> P["sales/service.process"]
  P --> RF["read_files: ATTENDANCE required,<br/>EOD + CALLS optional, same date"]
  RF --> AN["sales/analysis.analyse<br/>staff list, rules, holidays,<br/>never-users, last-known"]
  AN --> ST["SalesDayUpload + SalesEmployeeDay rows<br/>(raw files NOT stored)"]
  ST --> GEO["geo.store_day: locations, devices (HMAC), calls, outlets"]
  GEO --> VER["verify.check: independent re-read of the<br/>attendance file, person by person"]
  VER --> PH["photos.register_day (download later)"]
  PH --> ML["ml.rescore: DBSCAN usual places,<br/>IsolationForest unusual day, risk 0-100"]
  ML --> CHK["geo.check_day: location signs"]
  CHK --> PURGE["geo.purge: delete location/device/call/photo data<br/>older than keep_months"]
  PURGE --> MP["mail.plan: one email per recipient<br/>(sales/routing.py levels)"]
```

## 8. Month-end and data lifecycle

```mermaid
flowchart LR
  A["Daily rows<br/>employee_day"] -->|main.py monthly| B["monthly.generate:<br/>per-recipient monthly MailItems (MONTHLY:*)<br/>+ monthly_summary (permanent)<br/>+ archive .xlsx (sha256)"]
  B --> C["main.py backup<br/>(SQLite online backup, integrity_check)"]
  C --> D["main.py cleanup --month M --confirm<br/>blocked unless: month older than keep_months,<br/>archive unchanged, backup after archive"]
  D --> E["delete employee_day of the month's CURRENT uploads,<br/>rmtree storage/uploads/<date>, null file paths,<br/>monthly_summary.status=CLEANED"]
```

Field Sales retention is separate: `geo.purge` runs on every Field Sales upload and deletes `sales_location`, `sales_device`, `sales_call`, selfie fingerprints and `photo_url` older than `SalesRules.keep_months` (default **12**).

## 9. Configuration layering

```
config/settings.yaml (defaults)  ─┐
config/database.yaml (profiles)  ─┼─► core.config.load_settings() ─► Settings (frozen, validated)
config/security.yaml (RBAC)      ─┤        ▲ env vars / .env override (APP_ENV, AUTH_MODE, DB_*, API_*, APP_SECRET_KEY …)
                                  │
app_setting table ────────────────┴─► daily/settings_store.get_rules / get_email_settings (DB overrides YAML for rules & email)
                                      sales/config.get_rules / get_email (keys sales_rules / sales_email)
```

Production guards in `Settings._environment_rules`: no dev SQLite profile, `APP_SECRET_KEY` ≥ 32 chars, `cookie_secure=true`, `auth.mode != none`; `auth.mode=none` additionally requires a loopback host.

## 10. Internal module dependency graph (verified imports, simplified)

```mermaid
flowchart TD
  api --> core & security & database & daily & sales
  daily --> core & database & ingestion & security
  sales --> core & database & ingestion
  sales -->|mailer, branding, holiday_list, mail._with_banner, settings_store| daily
  security --> database & core
  database --> core
  ingestion --> core
  monitoring --> core & database
  demo --> daily & database
```

`sales` depends on several `daily` modules (`daily.mailer`, `daily.branding`, `daily.holiday_list`, `daily.mail._with_banner`, templates under `daily/templates/`). Changes in those `daily` files affect both modules. `daily` does **not** import `sales` (verified by grep: only the `out_of_scope_categories` rule and Bizom detection reference Bizom).

## 11. Failure handling (summary)

| Failure | Behaviour |
|---|---|
| Bad file | `FileError` / `UploadError` → HTTP 422 with plain message; nothing stored |
| Same day uploaded twice | 409 unless `replace` |
| Gmail error | 3 attempts with 2s/4s back-off per item; item FAILED with message; job PARTIAL; alert email |
| Job crash | `job_run` FAILED + alert; stale lock auto-cleared after `lock_stale_minutes`; RUNNING rows marked abandoned on next run |
| DB locked (SQLite) | `busy_timeout=15000` ms; otherwise exception → request 500 / job FAILED |
| Unexpected exception in API | `AppError` → 400 generic; other exceptions → FastAPI default 500 (no custom handler) |
| Missing Director/HR address | that MailItem HELD |
| Unroutable employee | routed to HR exception queue, never guessed |
