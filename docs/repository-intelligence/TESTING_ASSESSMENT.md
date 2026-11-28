# Testing Assessment

## 1. Test architecture

| Layer | Framework | Location | Count (test functions, from source) |
|---|---|---|---|
| Backend unit | pytest 9.2 | `tests/unit/` (8 files) | 47 |
| Backend integration (SQLite + FastAPI TestClient) | pytest + httpx | `tests/integration/` (20 files) | 160 |
| Backend security | pytest | `tests/security/` (2 files) | 10 |
| Regression | — | `tests/regression/` | **0** (empty package) |
| Fixtures | — | `tests/fixtures/` | **empty** (`.gitkeep`); tests build synthetic workbooks in code (`demo/synthetic.py`, helpers inside tests) |
| Frontend unit/component | Vitest 5 + jsdom + Testing Library | `frontend/src/App.test.tsx` (17), `format.test.ts` (2), `effects.test.ts` (1), `components/insights30.test.tsx` (4) | 24 |
| End-to-end (browser) | — | **NOT FOUND** (no Playwright/Cypress) | 0 |

Totals: **217 backend test functions** (one `parametrize` use, so the collected count may be slightly higher — `NOT VERIFIED`, collection impossible here) + **24 frontend tests**.

### Configuration
- `pyproject.toml`: `testpaths=["tests"]`, `-ra --strict-markers`, marker `mssql` (declared, **used by 0 tests**), `PytestUnraisableExceptionWarning` → error.
- `tests/conftest.py`: `isolated_env` points storage, logs and SQLite DB at `tmp_path`, deletes all DB/secret env vars, disables `.env` loading; `settings` fixture turns off `wait_for_permission`/approval and sets example Director/HR addresses; `engine` fixture migrates a fresh DB to head. Tests never touch real `storage/` or real data (verified by reading the fixtures).
- Frontend: `vite.config.ts` `test: {environment: "jsdom", globals: true, setupFiles: ["./src/test-setup.ts"]}`.

### Mocking strategy (verified)
- Gmail/Google: `monkeypatch.setattr(httpx, "request"/"post", fake)` returning `httpx.Response` (e.g. 503 to test FAILED + retries), no network.
- Mail: `mail.send`, `mail.render` and the back-off `mail.SLEEP` patched.
- Field Sales photos: a fake image server and patched `photos.count_faces`.
- Holiday PDF: `holiday_list.read_pdf` patched.
- Feedback: `feedback.public_url` patched.
- Database: real SQLite per test (no mocks) — migrations exercised every run.

## 2. What is covered (by test-file purpose)

| Area | Files | Highlights |
|---|---|---|
| Config & environment guards | `unit/test_config.py` | production rules, auth-none rules, CORS wildcard |
| Logging redaction | `unit/test_logging.py` | secrets masked in messages/extras |
| DB connection | `unit/test_database_connection.py`, `integration/test_database.py` | MSSQL URL requirements (no server), migrations/schema |
| CLI & health | `unit/test_health_and_cli.py` | `main.py` commands, health checks |
| Gmail OAuth | `unit/test_gmail_auth.py` | PKCE/state, token exchange, `.env` writing (simulated Google) |
| Auth & RBAC | `security/test_authentication.py`, `security/test_authorization.py`, `integration/test_api.py` | sign-in, lockout, no-login mode, access control, security headers, SPA serving |
| Classification & insights | `integration/test_daily.py`, `test_permissions.py`, `test_onduty.py`, `test_holiday_list.py` | statuses, late/early rules, permissions & on-duty excusal, holiday list, file identification/refusals |
| Employee master | `integration/test_employees.py` | import add/update only, CRUD, Left/restore, routing |
| Routing & emails | `integration/test_mail.py` (28) | per-recipient routing, HR queue, duplicate guard, test redirect, retries, approve/resend |
| Jobs & month-end | `integration/test_jobs.py` (14) | lock, history, alerts, backup, monthly, guarded cleanup |
| Reports & DB screen | `test_reports.py`, `test_database_page.py` | filters, masking, name validation |
| Field Sales | `test_sales*.py` (9 files), `unit/test_sales_*` | parsing, counting, off days, geo signs, ML, learning, photos (fingerprints only), verify step, feedback links, backfill |
| Month insights | `unit/test_month_insights.py` | streaks, Monday/Friday clustering |
| Frontend | `App.test.tsx` etc. | app shell/routing/rendering, formatting helpers, 30-day insight component |

## 3. Gaps (verified by absence)

| Gap | Risk |
|---|---|
| No test for **commit failure after send** (CQ-01) | duplicate-email path untested |
| No test that `cleanup` clears `onduty_path` / superseded rows, or that `recalculate` on a cleaned day returns a clean error (CQ-03) | bugs not caught |
| No **Host-header / DNS-rebinding** test (SEC-01) | — |
| No test asserting Module 2 permission levels match Module 1 (SEC-04) | — |
| No **SQL Server** test run (`mssql` marker unused) | MSSQL path (`schema` creation, `fast_executemany`, schema-qualified DB screen) untested |
| No concurrency tests (UI vs scheduled job on SQLite; two uploads same date) | lock/`busy_timeout` behaviour unverified |
| No E2E browser tests | UI ↔ API contract checked only via unit tests and TypeScript types |
| Frontend: no tests for Upload, Mail approval, Settings, Field Sales pages (`INFERRED` from file list — only 4 test files) | UI regressions |
| No PowerShell/batch script tests | deployment scripts unverified |
| No performance/load tests | request-time sends and ML untimed |
| No coverage tooling configured (`.coverage` only in `.gitignore`; no `pytest-cov` in requirements) | coverage % unknown (`NOT VERIFIED`) |
| No CI (`NOT FOUND`: `.github/workflows`) | tests run only manually |

## 4. Execution instructions

Prerequisites (Windows, as documented): Python 3.12 venv with `requirements.txt`, Node + `npm --prefix frontend install`.

```powershell
.\.venv\Scripts\python.exe -m pytest                 # all backend tests
.\.venv\Scripts\python.exe -m pytest tests/unit      # fast subset
.\.venv\Scripts\python.exe -m pytest -m mssql        # needs DB_PROFILE=mssql + DB_* (no tests carry the marker today)
npm --prefix frontend test                           # vitest run
npm --prefix frontend run typecheck                  # tsc -b
```

Linux/macOS equivalent: `python -m pytest`, `npm --prefix frontend test`.

## 5. Actual execution results (2026-11-28, authorised full run)

Environment: Linux container, throwaway virtualenv outside the repo with `pip install -r requirements.txt` on **Python 3.12.3** (project pins 3.12.10 on Windows 11), `npm ci` in `frontend/` from the lockfile (Node 22.23.5). Run with `-p no:cacheprovider` and `PYTHONDONTWRITEBYTECODE=1`; no repository files changed.

| Command | Result |
|---|---|
| `python -m pytest -q` | **217 passed, 1 failed**, 9 warnings, 60.8 s |
| `npm test` (vitest) | **24 passed** (4 files), 2.8 s |
| `npm run typecheck` (`tsc -b`) | **clean** (no errors) |
| `vite build` (to a scratch folder) | succeeds; warning: a chunk > 500 kB (no code splitting) |

**The one failure — `tests/unit/test_health_and_cli.py::test_cli_backup_and_restore`:** it expects `main.py restore --yes` to refuse (exit 4) while another connection holds the database open. `main.py _in_use()` detects "in use" by trying to **rename** the DB file, which Windows refuses for an open file but **Linux/macOS allow**. So on Linux the guard does not fire and the restore went ahead over an open database. This is a platform-specific test failure, not a regression on the supported Windows target. It does mean that `restore` gives **no in-use protection** if the app is ever run on Linux.

Warnings (not failures):
- `api/routers/database.py:128` uses the deprecated `HTTP_422_UNPROCESSABLE_ENTITY` (Starlette suggests `HTTP_422_UNPROCESSABLE_CONTENT`, used elsewhere).
- openpyxl "Unknown extension / Conditional Formatting extension is not supported" when reading the test Bizom `.xlsx` files — harmless.

Coverage % was not measured (`pytest-cov` is not a dependency).

## 6. Recommendations (no action taken)

1. Add CI (GitHub Actions on Windows + Python 3.12) running pytest, vitest and `tsc -b`.
2. Add regression tests for CQ-01, CQ-03, SEC-01, SEC-04 before fixing them.
3. Add `pytest-cov` and publish coverage for `daily/analysis.py`, `daily/routing.py`, `daily/mail.py`, `sales/analysis.py` (the business-critical paths).
4. Either add SQL Server tests behind the `mssql` marker or drop SQL Server from the supported list.
5. A small Playwright smoke test (upload synthetic day → approve → email log) using the demo data.
