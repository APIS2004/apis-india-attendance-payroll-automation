# Technology Stack

All versions below are **pinned in the repository** (`requirements.txt`, `frontend/package.json`). Runtime versions were not observed on the production server (`ACCESS REQUIRED`).

## 1. Languages & runtimes

| Item | Version | Evidence |
|---|---|---|
| Python | 3.12 (required `>=3.12,<3.13`) | `pyproject.toml`; `requirements.txt` header "tested … Python 3.12.10 / Windows 11"; `monitoring/health.py` warns if not 3.12 |
| TypeScript | 7.0.2 | `frontend/package.json` |
| Node.js / npm | not pinned (`NOT FOUND`: no `.nvmrc`/`engines`) | — |
| PowerShell / Batch | Windows deployment scripts | `deploy/scripts/*.ps1`, `start.bat`, `stop.bat`, `enable_always_on_boot.bat` |
| Target OS | Windows Server / Windows 11 | `docs/DEPLOYMENT.md`, `.claude/launch.json` uses `.venv/Scripts/python.exe` |

## 2. Backend

| Concern | Technology | Version | Where |
|---|---|---|---|
| Web framework | FastAPI | 0.162.7 | `api/main.py` |
| ASGI server | Uvicorn[standard] | 0.54.0 | `main.py cmd_serve` |
| Multipart uploads | python-multipart | 0.0.32 | `UploadFile` routes |
| Validation / settings | Pydantic v2 | 2.14.3 | `core/config.py`, `sales/config.py`, request bodies |
| Session tokens | PyJWT (HS256) | 2.15.1 | `api/sessions.py` |
| Password hashing | bcrypt (12 rounds) | 5.0.0 | `security/authentication.py` |
| Config files | PyYAML, python-dotenv | 6.0.3 / 1.2.4 | `core/config.py` |
| Time zones | tzdata (zoneinfo on Windows) | 2026.6 | `core/timeutils.py` |
| Templating | Jinja2 (autoescape for `.html`) | 3.1.6 | `daily/render.py`, `daily/mail.py`, `daily/monthly.py`, `sales/report.py` |
| HTTP client | httpx | 0.28.1 | `daily/mailer.py` (Gmail), `sales/photos.py` (Bizom S3); also test client |

## 3. Data processing

| Library | Version | Use |
|---|---|---|
| pandas | 3.1.1 | **pinned but not imported anywhere in application or test code** (verified by grep) — unused dependency |
| openpyxl | 3.1.5 | reading `.xlsx` (`read_only=True, data_only=True`); tests/demo build workbooks with it |
| XlsxWriter | 3.3.1 | all Excel report generation (`daily/daily_excel.py`, `excel_report.py`, `monthly.py`, `reports.py`, `sales/report.py`, `sales/monthly.py`, `sales/reports.py`, `sales/staff.py`, `api/routers/employees.py`) |
| pypdf | 7.1.1 | HR's yearly holiday-list PDF (`daily/holiday_list.py`) |
| numpy | 2.5.4 | Field Sales image / ML maths |
| opencv-python-headless | 4.14.0.94 | selfie face detection (YuNet ONNX model `sales/models/face_detection_yunet_2023mar.onnx`), ORB+RANSAC photo matching |
| Pillow | 13.0.0 | reading photos, EXIF |
| scikit-learn | 1.9.1 | DBSCAN, IsolationForest (`sales/ml.py`), LogisticRegression + cross-validation (`sales/learning.py`) |
| scipy | 1.18.1 | scikit-learn dependency |

## 4. Database

| Item | Detail |
|---|---|
| ORM | SQLAlchemy 2.1.8 (2.0-style `Mapped[]`, `select()`) |
| Migrations | Alembic 1.20.1, 19 hand-written revisions `0001`–`0019`, run via `main.py init-db` (`database/migrate.py`) |
| Database | Production: PostgreSQL 18 (`postgresql` profile). Development and tests: SQLite (`dev_sqlite`), WAL, `busy_timeout=15000`, `foreign_keys=ON` |
| Optional DB | Microsoft SQL Server via `pyodbc` 5.5.0 + "ODBC Driver 18 for SQL Server" (`DB_PROFILE=mssql`) |
| Schemas | Logical schemas `security`, `audit`, `daily` (+ reserved `staging`, `hr`, `attendance`, `reporting`) — flattened on SQLite with `schema_translate_map` |

## 5. API architecture

- REST-style JSON under `/api/v1`, plus `/api/health` and `/feedback/sales/*` (HTML, outside `/api`).
- Session: httpOnly, `SameSite=Strict` cookie carrying a JWT; sliding idle timeout (30 min default).
- CSRF: every unsafe `/api/*` request must carry `X-APIS-Request: 1` (`api/main.py`).
- OpenAPI docs at `/api/docs` outside production.
- No API versioning beyond the `/v1` prefix; no GraphQL, no websockets (`NOT FOUND`).

## 6. Frontend

| Concern | Technology | Version |
|---|---|---|
| UI library | React / React DOM | 19.3.1 |
| Routing | react-router-dom | 7.18.5 |
| Build | Vite | 8.3.8 (`@vitejs/plugin-react` 6.3.0) |
| Maps | Leaflet | 1.9.4 (OpenStreetMap tiles) |
| Fonts | @fontsource/jost, @fontsource/literata | 5.3.0 |
| State management | React Context (`src/auth/AuthContext.tsx`) + local component state + a small `useApi` hook (`src/api/useApi.ts`). No Redux/Zustand/React Query (`NOT FOUND`). |
| UI components | In-house (`src/components/ui.tsx`, `charts.tsx`, `icons.tsx`); plain CSS (`styles.css`, `modules.css`, `interaction.css`). No component library (`NOT FOUND`). |
| Tests | Vitest 5.1.0 + jsdom 31 + Testing Library (react 16.3.3, user-event 14.6.10, jest-dom 7.0.1) |

## 7. Testing (backend)

pytest 9.2.0 (+ httpx for `fastapi.testclient`). Marker `mssql` for tests needing a real SQL Server. See `TESTING_ASSESSMENT.md`.

## 8. Build & deployment

- `npm --prefix frontend run build` → `tsc -b && vite build` → `frontend/dist` (served by FastAPI).
- Python venv + `pip install -r requirements.txt`.
- Windows Task Scheduler (always-on web task + daily/backup/monthly jobs; separate Field Sales tasks), IIS URL Rewrite + ARR reverse proxy (`deploy/iis/web.config`).
- No Docker, CI/CD pipeline, or IaC (`NOT FOUND`: no `Dockerfile`, no `.github/workflows`).

## 9. External services

| Service | Purpose | How | Credentials |
|---|---|---|---|
| Google OAuth 2.0 + Gmail API (`gmail.send` scope) | All outbound email | `daily/mailer.py`: refresh-token → access token → `users.messages.send` | `GMAIL_CLIENT_ID`, `GMAIL_CLIENT_SECRET`, `GMAIL_REFRESH_TOKEN` in `.env` |
| Bizom image buckets on AWS S3 (ap-southeast-1) | Download attendance selfies for fingerprinting | `sales/photos.py`, HTTPS only, host allow-list, no redirects, 15 MB cap | none (public object URLs from Bizom exports) |
| OpenStreetMap tile server | Map tiles in the browser | Leaflet; CSP `img-src` allows `tile.openstreetmap.org` | none |
| Pocket HRMS | Source of Module 1 files | **Manual exports only**; API connector is "later" (`docs/DEPLOYMENT.md` §9) — `NOT FOUND` in code | — |
| Bizom | Source of Module 2 files | **Manual exports only** (CSV/XLSX) | — |
| Postman workspace | `.postman/resources.yaml`, empty globals | No collections in repo (`NOT FOUND`) | — |

## 10. Tooling

`.claude/launch.json` (dev launch configs: api :8000, demo :8010, web :5173), `.gitattributes` (CRLF for `.bat`/`.ps1`). No linters/formatters configured (`NOT FOUND`: no ruff/flake8/black/eslint/prettier config).
