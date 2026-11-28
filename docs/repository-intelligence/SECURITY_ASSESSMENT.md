# Security Assessment

Static review of the code at commit `6743297` against OWASP Top 10 (2021) themes. **No code or configuration was changed.** No dynamic testing, dependency-vulnerability scan (`pip-audit`/`npm audit` could not be run — packages not installed, installs prohibited) or production inspection was performed (`ACCESS REQUIRED` for the server, its `.env`, IIS and firewall).

Severity reflects impact **in this application's actual context**: a single-company intranet tool with one HR operator account, processing employee attendance, GPS and selfie-derived data.

## 1. Security architecture (what is in place — verified)

| Control | Implementation | File |
|---|---|---|
| Production hardening guards | Refuses to start in production with dev SQLite, without `APP_SECRET_KEY` ≥ 32 chars, without secure cookies, or with `auth.mode=none` | `core/config.py:_environment_rules` |
| No-login mode containment | `auth.mode=none` only on loopback hosts, enforced both in config validation and `main.py serve` | `core/config.py`, `main.py:188` |
| Password storage | bcrypt cost 12, 72-byte cap, policy (≥12 chars, 3 of 4 classes) | `security/authentication.py` |
| Brute-force | Per-account lockout (5 failures → 15 min), generic error, timing equalisation for unknown users | same |
| Session | JWT HS256 with `typ` + `exp` required, httpOnly + `SameSite=Strict` cookie, sliding 30-min idle timeout, permissions reloaded per request (immediate revocation of roles/deactivation) | `api/sessions.py`, `api/deps.py` |
| CSRF | Custom header `X-APIS-Request: 1` required on unsafe `/api/*` methods (forces CORS preflight cross-origin) + SameSite=Strict | `api/main.py` |
| CORS | Off by default; wildcard rejected with credentials | `core/config.py:ApiSection` |
| Security headers | nosniff, Referrer-Policy, restrictive CSP, `frame-ancestors`, `Cache-Control: no-store` for API | `api/main.py` |
| Untrusted HTML | Email previews served `sandbox` (no scripts); dashboards `sandbox allow-scripts`, `default-src 'none'` (no network); SPA iframes `sandbox=""` | `api/routers/mail.py`, `sales.py`, `daily.py`, frontend |
| XSS (server templates) | Jinja2 autoescape for `.html`; embedded JSON escapes `<`, `>`, `&` (`\u003c` …) before `| safe`; client JS uses `esc()` | `daily/render.py:305`, `daily/monthly.py:851`, `sales/report.py:840` |
| SQL injection | ORM/Core only; DB browser validates table/column names against reflected schema | `api/routers/database.py` |
| File uploads | Extension allow-list, size cap, archive/macro/encrypted refusal, zip integrity, formulas never evaluated (`data_only=True`), safe stored filenames, content-hash prefix | `ingestion/file_inspector.py`, `daily/service._store_file` |
| SSRF | Selfie downloader: HTTPS only, no credentials/ports in URL, strict Bizom S3 host/path allow-list, `follow_redirects=False`, 15 MB cap, 30 s timeout | `sales/photos.py:51` |
| Secrets | Only from env/`.env` (git-ignored); `settings.yaml` refuses `api.secret_key`; DB URL never logged; Settings API reports secret *presence* only; log redaction filter | `core/config.py`, `database/connection.py`, `api/routers/settings.py`, `core/logging_setup.py` |
| OAuth | Gmail `gmail.send` scope only; PKCE + state; localhost callback | `daily/gmail_auth.py` |
| Data minimisation | Remarks/Reason free text not stored; Bizom raw files never stored; IMEI → HMAC code; phone numbers not stored; selfies analysed in memory only; time-boxed retention of GPS/device/call data | `ingestion/reshapers.py`, `sales/service.py`, `sales/geo.py`, `sales/photos.py` |
| Audit | Login/logout, uploads, mail plan/send, employee changes, settings changes, holiday list — Module 1 | `security/audit.py` callers |
| API docs | Disabled in production | `api/main.py` |
| Secrets in git | Scan of tracked files for common key/token patterns found none (only a test fixture string) | — |

## 2. Findings

### SEC-01 — HIGH — No Host-header validation; no-login mode exposed to DNS rebinding — **MITIGATED 2026-11-28** (no-login mode accepts loopback Host names only; sign-in mode via `API_ALLOWED_HOSTS`)
- **Evidence:** `api/main.py` adds no `TrustedHostMiddleware` or Host check (verified: no `Host`/`TrustedHost` reference). In `auth.mode=none` (the default in `config/settings.yaml`, used by `start.bat`) every request is an ADMIN principal (`api/deps.default_principal`). The CSRF header defends against cross-origin requests, but after DNS rebinding the attacker's page is *same-origin* from the browser's view and may set custom headers.
- **Scenario (`INFERRED` exploit path, not tested):** HR user on the PC running `start.bat` visits a malicious page; it rebinds its hostname to `127.0.0.1:8001`, reads `/api/v1/days/*`, `/api/v1/db/tables/*/csv` (entire database incl. employee, GPS, email data) and can trigger sends.
- **Remediation:** validate `Host` against an allow-list (`127.0.0.1`, `localhost`, configured public host) — e.g. Starlette `TrustedHostMiddleware`; consider requiring local sign-in even on a single PC.

### SEC-02 — MEDIUM — Windows "always-on" deployment runs as SYSTEM and opens TCP 8000
- **Evidence:** `deploy/scripts/register_tasks.ps1 -System` registers the web app and all jobs as `NT AUTHORITY\SYSTEM` with `-RunLevel Highest` and adds an inbound firewall rule for TCP 8000 (Domain/Private). `enable_always_on_boot.bat` launches exactly this mode (hard-coded `C:\APIS_Attendance_Automation\…`). The latest commit message ("Windows always-on scripts") suggests it is in use (`INFERRED`).
- **Risk:** any code-execution bug (e.g. in file parsing libraries) runs with full machine privileges; if `.env` binds a non-loopback `API_HOST`, the app is reachable directly over plain HTTP, bypassing IIS TLS. Actual `.env`/bind address: `ACCESS REQUIRED`.
- **Remediation:** dedicated low-privilege service account (the `-User` mode already exists); only open the firewall for IIS (443); keep `API_HOST=127.0.0.1` behind IIS.

### SEC-03 — MEDIUM — Device pseudonymisation key can be empty/public — **PARTLY MITIGATED 2026-11-28 (P7a)** — the monitor warns when the key is empty; a dedicated key is not introduced because changing the key changes every stored code (needs approval)
- **Evidence:** `sales/geo.device_code` = `HMAC_SHA256("apis-field-sales:" + APP_SECRET_KEY, imei)`. `APP_SECRET_KEY` is optional outside production and absent in the default no-login setup → key is the public constant `"apis-field-sales:"`.
- **Risk:** IMEIs (15 digits, Luhn check, known manufacturer TAC prefixes) can be brute-forced from stored codes → re-identification of personal device identifiers. Rotating the key also silently breaks "same phone" warning signs (codes change).
- **Remediation:** a dedicated, mandatory pseudonymisation key (separate from the session key) checked at start-up when Module 2 is used.

### SEC-04 — MEDIUM — Authorization inconsistencies between modules — **PARTLY FIXED 2026-11-28 (P7a)** — reading Module 2 settings needs MANAGE_SETTINGS; case review (HODs review their own team) and resend (HR Operator) kept as working capabilities; HOD data scoping awaits a decision
- **Evidence (verified in `api/routers/sales.py`):**
  - `PUT /sales/cases/{date}/{code}` (a write that feeds the learning model) requires only `VIEW_INSIGHTS`.
  - `GET /sales/settings` requires `VIEW_INSIGHTS` (exposes Director/HR/BCC/pilot addresses); Module 1 equivalent needs `MANAGE_SETTINGS`.
  - `POST /sales/mail/{id}/resend` requires `UPLOAD_AND_SEND`; Module 1 resend requires `MANAGE_SETTINGS`.
  - Module 1 has **no row-level scoping** for VIEWER users (`user_department_access` / `Principal.departments` never used for filtering) — any VIEWER sees every employee. Module 2 scopes non-HR users by email (`geo.visible_codes`) only on geo/cases/photos/calibration endpoints, **not** on `/sales/days/*`, reports, staff or mail endpoints.
- **Context:** README says the application has one user (HR), which limits current impact. Risk grows as soon as VIEWER/HOD logins are created.
- **Remediation:** align permissions (writes ≥ UP; settings read ≥ MS); apply scoping consistently or document VIEWER as "sees everything".

### SEC-05 — MEDIUM — Field Sales actions are not audited — **FIXED 2026-11-28 (P7a)** — every Module 2 change is written to the audit log by the security middleware
- **Evidence:** zero `record_activity` calls in `sales/` and `api/routers/sales.py` (verified by grep). Uploads, staff edits/imports, settings changes (including switching to live, pilot lists, BCC), sends/resends, case reviews, holiday decisions and sign switches leave no entry in `audit.user_activity_log`. Only `updated_by`/`approved_by`/`reviewed_by` columns record the last actor.
- **Remediation:** mirror Module 1's audit calls.

### SEC-06 — LOW — Field Sales xlsx bypasses file inspection — **FIXED 2026-11-28 (P7a)** — Bizom files go through `inspect_file` and a row cap
- **Evidence:** `sales/bizom.read_rows` calls `read_raw(data, "xlsx")` directly; `inspect_file` (macro, encryption, zip-integrity checks) is never used in Module 2. CSV path has no `MAX_ROWS` limit. Formulas are still not evaluated (openpyxl `data_only`).
- **Remediation:** route Module 2 through `inspect_file`.

### SEC-07 — LOW — CSV formula injection in the Database screen export — **FIXED 2026-11-28 (P7a/P7b)** — `core/safecsv.py` for every server CSV, same rule in the browser's Export CSV
- **Evidence:** `api/routers/database.py rows_csv` writes cell values as-is. A value starting with `=`, `+`, `-`, `@` (e.g. a name from an uploaded HR/Bizom file) is interpreted as a formula when HR opens the CSV in Excel. **Excel exports are not affected**: every `xlsxwriter.Workbook(...)` is created with `strings_to_formulas: False` (verified at all 10 call sites).
- **Remediation:** prefix risky leading characters with `'` in the CSV export.

### SEC-08 — LOW — Error detail leakage
- `POST /sales/jobs/daily` returns `f"Daily run failed: {exc}"` (500) to the client. `daily/mailer._http` stores up to 200 chars of Gmail error bodies in `mail_item.note`/`email_log.error`. Job alerts embed exception text into HTML without escaping (`daily/jobs.alert`: `f"<p>{body}</p>"`). Impact: internal paths/messages to an authenticated user or alert recipient.

### SEC-09 — LOW — Stateless sessions; single secret reused for two purposes
- Logout clears the cookie but cannot revoke the JWT (valid up to 30 min). `APP_SECRET_KEY` signs both session JWTs and 21-day feedback links (`sales/feedback.py`); a leaked email link does not reveal the key, but key rotation invalidates both. Feedback links are bearer tokens: anyone the email is forwarded to can answer (by design; HR reviews are never overwritten).

### SEC-10 — LOW — Account lockout can lock out the only operator
- Per-account lockout without IP throttling lets anyone who can reach the login page lock the single HR account repeatedly (DoS). Mitigated by `main.py unlock-user`.

### SEC-11 — LOW — Decompression cost on upload
- `inspect_file` runs `zipfile.testzip()` over every member of a ≤ 25 MB `.xlsx`; a crafted high-ratio zip can consume CPU/time in the request thread. Authenticated users only.

### SEC-12 — INFORMATIONAL
- `_apis_kit.js esc()` escapes `& < >` but not quotes (`daily/templates/_apis_kit.js:22`); other templates' `esc()` escape quotes. Only relevant if used in attribute context; dashboards run sandboxed when served by the app, but **not** when opened from an email attachment on a recipient's PC (file:// — sandbox CSP header does not travel with the file).
- Test-mode behaviour differs: Module 2 test mode with `test_recipient` (and `pilot_live`) **really sends** via Gmail; Module 1 test mode only writes `.eml` files. Operators may assume "test = nothing leaves".
- `.claude/launch.json` and `.postman/` are committed tooling files; they contain no secrets (verified).
- Gmail OAuth consent: README warns that "Testing" consent screens expire refresh tokens after 7 days — operational, not a vulnerability.
- Dependencies are very recent pins; vulnerability status `NOT VERIFIED` (no scanner run).

## 3. OWASP Top 10 mapping

| OWASP 2021 | Status | Notes |
|---|---|---|
| A01 Broken Access Control | **Partial** | RBAC on every route (good); SEC-01, SEC-04 |
| A02 Cryptographic Failures | Good / SEC-03 | bcrypt, HS256, TLS via IIS (`NOT VERIFIED`); HMAC key weakness for IMEI |
| A03 Injection | Good | ORM only; Jinja autoescape; JSON escaping; Excel `strings_to_formulas: False`; SEC-07 (CSV only) |
| A04 Insecure Design | Mostly good | Explicit "never guess a recipient", HR hold queue, once-per-day guard; send-inside-transaction design (see CODE_QUALITY §3.1) |
| A05 Security Misconfiguration | **Risk** | SEC-02 (SYSTEM + firewall), no-login default |
| A06 Vulnerable Components | `NOT VERIFIED` | no scan possible |
| A07 Identification & Auth Failures | Good | lockout, policy, generic errors; SEC-09, SEC-10 |
| A08 Software & Data Integrity | Good | archive SHA-256, backup integrity_check, verify step for Bizom, no auto-update; no CI signing (`NOT FOUND`) |
| A09 Logging & Monitoring | **Partial** | Module 1 audit good; SEC-05; no alerting on auth failures; JSON logs with redaction |
| A10 SSRF | Good | strict allow-list in `sales/photos.allowed` |

## 4. Sensitive data inventory

| Data | Stored where | Protection |
|---|---|---|
| Employee names, codes, departments, managers, emails | `employee`, `employee_day`, `sales_employee`, `sales_employee_day`, `mail_item` | DB file ACLs (`ACCESS REQUIRED`), no encryption at rest (`NOT FOUND`) |
| Punch times, leave types, attendance status | `employee_day`, raw files in `storage/uploads/` | same; raw files deleted by cleanup |
| GPS coordinates (attendance, EOD, calls) | `sales_location`, `sales_call`, `sales_employee_day.geo_evidence` | retention `keep_months` (12) |
| Device identifier | `sales_device.device` (HMAC) | SEC-03 |
| Selfie fingerprints, EXIF time, face count | `sales_photo` | retention; photo not stored; photo URLs (public S3 links) stored until purge |
| Gmail OAuth client secret + refresh token | `.env` | file ACLs (`ACCESS REQUIRED`) |
| Session secret | `.env` | same |
| Outbound emails | `storage/outbox/*.eml` (test mode / alerts) | no retention policy (`NOT FOUND`) |
| Backups | `storage/backups/attendance_*.db` (full copies) | 30-day prune; off-server copy recommended in docs |

## 5. Prioritised remediation

1. SEC-01 Host validation (small change, high value).
2. SEC-02 run as a least-privilege account; close direct port.
3. SEC-04 align Module 2 permissions; decide on data scoping.
4. SEC-05 add audit to Module 2.
5. SEC-03 dedicated mandatory pseudonymisation key.
6. Remaining LOW items opportunistically.
