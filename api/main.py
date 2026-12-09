"""FastAPI application factory.

Run:  python main.py serve        (or: uvicorn api.main:create_app --factory)

Deployment model: one origin. The API serves the built React app (frontend/dist), so
no CORS is needed. For intranet integration, either
  * the intranet calls /api/v1/* directly (add its origin to api.cors_origins), or
  * the intranet embeds the UI in an iframe (add its origin to api.frame_ancestors).
"""

from __future__ import annotations

import json
import logging
import threading
import time
from pathlib import Path
from urllib.parse import urlparse

from fastapi import FastAPI, Request, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import Engine

from api.routers import auth, automation, daily, database as database_router, employees as employees_router, mail as mail_router, overview as overview_router, reports as reports_router, sales as sales_router, settings as settings_router, staff as staff_router, users as users_router, command_centre as command_centre_router, admin as admin_router, data_reports as data_reports_router, analytics as analytics_router
from api import errors
from api.sessions import resolve_secret
from core.config import LOOPBACK_HOSTS, Settings, get_settings
from core.logging_setup import configure_logging
from core.paths import PROJECT_ROOT
from database.connection import check_database, create_db_engine
from dataplatform import latency

log = logging.getLogger("api")

API_PREFIX = "/api/v1"
CSRF_HEADER = "X-APIS-Request"          # value must be "1"; forces a CORS preflight cross-origin
FRONTEND_DIST = PROJECT_ROOT / "frontend" / "dist"
_UNSAFE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}
# Module 2 writes are audited here, generically (SEC-05); Module 1 / users / staff routes record their own entries.
_AUDITED_PREFIXES = ("/api/v1/sales/",)


def _audit_facts(request: Request) -> dict:
    principal = getattr(request.state, "principal", None)
    route = request.scope.get("route")
    return {"method": request.method, "route": getattr(route, "path", request.url.path).removeprefix("/api/v1"),
            "params": {k: str(v) for k, v in request.path_params.items()},
            "user_id": getattr(principal, "user_id", None) or None, "username": getattr(principal, "username", None)}


def _audit_write(engine: Engine, facts: dict, status_code: int) -> None:
    """One audit entry per Module 2 change: route template, path parameters, outcome and user. Never request bodies,
    query strings or file contents (personal data)."""
    from database.connection import session_scope
    from security.audit import record_activity

    outcome = "SUCCESS" if status_code < 400 else "DENIED" if status_code in (401, 403) else "FAILED"
    try:
        with session_scope(engine) as s:
            record_activity(s, "SALES_CHANGE", outcome, user_id=facts["user_id"], username=facts["username"],
                            detail={"method": facts["method"], "route": facts["route"], "params": facts["params"],
                                    "status": status_code})
    except Exception:                                    # auditing must never break the request
        log.exception("audit write failed", extra={"route": facts["route"]})
BUILD_INFO = PROJECT_ROOT / "build-info.json"   # written by the deploy script (deploy/scripts/sync_from_github.ps1); not in git
TEST_CLIENT_HOST = "testserver"                  # host name of the test client (accepted only when APP_ENV=testing)


def allowed_hosts(settings: Settings) -> frozenset[str] | None:
    """Host names the app answers to, or None for no check.

    No-login mode: loopback names only, always - a page that re-binds its own name to 127.0.0.1 (DNS rebinding) must
    not reach the operator's API. Sign-in mode: only when api.allowed_hosts is configured (plus loopback and the host
    of app.public_url, so local checks and email links keep working)."""
    extra = {TEST_CLIENT_HOST} if settings.environment == "testing" else set()
    if settings.auth.mode == "none":
        return frozenset(LOOPBACK_HOSTS | extra)
    if not settings.api.allowed_hosts:
        return None
    public = urlparse(settings.app.public_url or "").hostname
    return frozenset(set(settings.api.allowed_hosts) | LOOPBACK_HOSTS | extra | ({public.lower()} if public else set()))


def host_name(header: str) -> str:
    """'example:8000' -> 'example', '[::1]:8000' -> '::1'."""
    h = header.strip().lower()
    if h.startswith("["):
        return h[1:h.find("]")] if "]" in h else h
    return h.rsplit(":", 1)[0] if h.count(":") == 1 else h


def build_version() -> str | None:
    """Short commit SHA of the deployed build, when the deploy script recorded one."""
    try:
        commit = json.loads(BUILD_INFO.read_text(encoding="utf-8")).get("commit")
    except (OSError, ValueError, AttributeError):
        return None
    return str(commit)[:12] if commit else None


def create_app(settings: Settings | None = None, engine: Engine | None = None, frontend_dist: Path | None = None) -> FastAPI:
    settings = settings or get_settings()
    configure_logging(settings)
    engine = engine or create_db_engine(settings)

    app = FastAPI(
        title=settings.app.name,
        version="1.0.0",
        docs_url="/api/docs" if settings.environment != "production" else None,
        redoc_url=None,
        openapi_url="/api/openapi.json" if settings.environment != "production" else None,
    )
    app.state.settings = settings
    app.state.engine = engine
    app.state.session_secret = resolve_secret(settings)
    hosts = allowed_hosts(settings)
    version = build_version()

    if settings.api.cors_origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=list(settings.api.cors_origins),
            allow_credentials=True,
            allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
            allow_headers=["Content-Type", CSRF_HEADER],
        )

    @app.middleware("http")
    async def security_middleware(request: Request, call_next):
        path = request.url.path
        if hosts is not None and host_name(request.headers.get("host", "")) not in hosts:
            log.warning("request refused: unexpected Host header", extra={"path": path})
            return errors.envelope(request, status.HTTP_400_BAD_REQUEST, "Invalid host")
        if path.startswith("/api/") and request.method in _UNSAFE_METHODS and request.headers.get(CSRF_HEADER) != "1":
            return errors.envelope(request, status.HTTP_403_FORBIDDEN, "Missing request header")
        started = time.perf_counter()
        response = await call_next(request)
        if path.startswith("/api/"):
            ms = (time.perf_counter() - started) * 1000
            template = getattr(request.scope.get("route"), "path", None) or "(unmatched)"
            if template.startswith("/") and not template.startswith("/api/"):   # included routers: add the prefix
                template = "/".join(path.split("/")[:3]) + template              # "/api/v1" or "/api/v2"
            latency.record(f"{request.method} {template}", ms)
            response.headers["Server-Timing"] = f"app;dur={ms:.1f}"
            latency.maybe_flush(engine)
        if request.method in _UNSAFE_METHODS and path.startswith(_AUDITED_PREFIXES):
            # own thread: the request's DB session commits only after the response is sent, so the entry waits for
            # SQLite's write lock (busy timeout) instead of blocking - or deadlocking - the request
            threading.Thread(target=_audit_write, args=(engine, _audit_facts(request), response.status_code),
                             name="audit", daemon=True).start()
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "same-origin"
        # A route may set a stricter policy (e.g. sandboxed HTML report downloads); keep it.
        response.headers.setdefault(
            "Content-Security-Policy",
            "default-src 'self'; img-src 'self' data: https://tile.openstreetmap.org https://outletimages.s3.ap-southeast-1.amazonaws.com "
            "https://bizompictures.s3.ap-southeast-1.amazonaws.com https://omspics.s3.ap-southeast-1.amazonaws.com https://s3.ap-southeast-1.amazonaws.com; font-src 'self'; style-src 'self' 'unsafe-inline'; "
            f"frame-ancestors {' '.join(settings.api.frame_ancestors)}",
        )
        if path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store"   # HR data must not be cached
        return response

    errors.install(app)   # after the middleware above, so the request id is set first (outermost)

    @app.get("/api/health", tags=["meta"])
    def liveness() -> JSONResponse:
        """Unauthenticated liveness/readiness for monitoring and the deploy script. No internal detail.
        200 {"status": "ok"} when the database is reachable and migrated, else 503 {"status": "not_ready"}.
        "version" (short commit SHA) is added when the deploy script recorded the build."""
        db = check_database(engine, settings)
        ready = db.reachable and db.schema_revision is not None
        body = {"status": "ok" if ready else "not_ready"}
        if version:
            body["version"] = version
        return JSONResponse(body, status_code=status.HTTP_200_OK if ready else status.HTTP_503_SERVICE_UNAVAILABLE)

    for router in (auth.router, overview_router.router, daily.router, mail_router.router, automation.router, database_router.router, reports_router.router, employees_router.router, settings_router.router, sales_router.router, staff_router.router, users_router.router, command_centre_router.router, admin_router.router, data_reports_router.router, analytics_router.router):
        app.include_router(router, prefix=API_PREFIX)
    from api.routers import holidays as holidays_router          # HR's yearly holiday list (PDF), both modules
    app.include_router(holidays_router.router, prefix=API_PREFIX)
    from api.routers import pocket_reports as pocket_reports_router  # P12: salary, timesheets, projects, expenses
    app.include_router(pocket_reports_router.router, prefix=API_PREFIX)
    from api.routers import payroll as payroll_router           # Module 4: payroll runs, salary master, payslips
    app.include_router(payroll_router.router, prefix=API_PREFIX)
    from api.routers import workforce360 as workforce360_router  # Workforce360: hours sheet, workforce master, checks
    app.include_router(workforce360_router.router, prefix=API_PREFIX)
    from api.routers import apimode as apimode_router           # P13: Module 1 API mode
    app.include_router(apimode_router.router, prefix=API_PREFIX)
    from api.routers import usage as usage_router               # roadmap step 0: page-use counts (no user ids)
    app.include_router(usage_router.router, prefix=API_PREFIX)
    from api.routers import ai as ai_router                     # HR Assistant (Groq + Gemini), USE_AI
    app.include_router(ai_router.router, prefix=API_PREFIX)
    from api.routers import platform as platform_router         # data issues, ingest batches, timings (data platform)
    app.include_router(platform_router.router, prefix=API_PREFIX)
    from api.routers import v2 as v2_router                     # /api/v2: keyset lists, ETag / If-Match, row history
    app.include_router(v2_router.router, prefix="/api/v2")
    from api.routers import feedback as feedback_router          # signed 'Was this right?' links from the emails (outside /api)
    app.include_router(feedback_router.router)

    dist = frontend_dist if frontend_dist is not None else FRONTEND_DIST
    if settings.api.serve_frontend and (dist / "index.html").is_file():
        _mount_frontend(app, dist)
    return app


def _mount_frontend(app: FastAPI, dist: Path) -> None:
    if (dist / "assets").is_dir():
        app.mount("/assets", StaticFiles(directory=dist / "assets"), name="assets")
    index = dist / "index.html"
    root = dist.resolve()

    @app.get("/{full_path:path}", include_in_schema=False)
    def spa(full_path: str, request: Request):
        if full_path.startswith("api/"):
            return errors.envelope(request, 404, "Not Found")
        candidate = (dist / full_path).resolve()
        if full_path and candidate.is_file() and candidate.is_relative_to(root):
            return FileResponse(candidate)
        # client-side routing. "no-cache" = the browser must check for a newer index.html every time (a quick 304 when
        # unchanged), so screens update right after a new build; the hashed /assets files can stay cached.
        return FileResponse(index, headers={"Cache-Control": "no-cache"})
