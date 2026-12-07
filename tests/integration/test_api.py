"""REST API: sign-in, no-login mode, access control, security headers, SPA serving."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from api.main import CSRF_HEADER, create_app
from api.navigation import PAGES, visible_pages
from security.permissions import Perm, Principal
from tests.conftest import TEST_PASSWORD

H = {CSRF_HEADER: "1"}

# The Command Centre menu (api/navigation.py) by permission: what each role must see - and nothing more.
VIEW_PAGES = {"command-centre", "home", "insights", "mail", "automation", "employees", "sales", "sales-day", "sales-mail",
              "sales-cases", "sales-calibration", "sales-photos", "sales-map", "sales-staff", "sales-routing", "sales-automation",
              "staff-management", "sync-centre", "reports", "employee-report", "emails", "sales-report",
              "sales-employee", "sales-emails", "data-reports", "analytics", "timesheets", "api-mode", "api-mode-settings"}
HR_PAGES = VIEW_PAGES | {"upload", "sales-upload"}
ADMIN_PAGES = HR_PAGES | {"settings", "sales-settings", "users", "audit-log", "page-use", "database", "payroll-salary", "payroll-check", "expenses",
                           "payroll", "payroll-run", "payroll-master", "payroll-payslips", "payroll-policy"}


def with_auth_mode(settings, mode: str):
    return settings.model_copy(update={"auth": settings.auth.model_copy(update={"mode": mode})})


@pytest.fixture
def client(settings, engine, tmp_path):
    """Sign-in mode client."""
    with TestClient(create_app(with_auth_mode(settings, "local"), engine, frontend_dist=tmp_path / "no-dist")) as c:
        yield c


@pytest.fixture
def open_client(settings, engine, tmp_path):
    """No-login mode (the shipped default)."""
    with TestClient(create_app(settings, engine, frontend_dist=tmp_path / "no-dist")) as c:
        yield c


def login(client: TestClient, username: str, password: str = TEST_PASSWORD):
    return client.post("/api/v1/auth/login", json={"username": username, "password": password}, headers=H)


def test_liveness_is_public_and_minimal(client):
    r = client.get("/api/health")
    assert r.status_code == 200 and r.json() == {"status": "ok"}


def test_protected_endpoints_require_login(client):
    for path in ("/api/v1/auth/me", "/api/v1/days", "/api/v1/emails", "/api/v1/settings"):
        assert client.get(path).status_code == 401, path


def test_login_sets_httponly_cookie_and_returns_navigation(client, make_user, settings):
    make_user("hr.user", ["HR"])
    r = login(client, "HR.User")
    assert r.status_code == 200
    body = r.json()
    assert body["roles"] == ["HR"] and {p["slug"] for p in body["navigation"]} == HR_PAGES
    cookie = r.headers["set-cookie"].lower()
    assert settings.api.cookie_name in cookie and "httponly" in cookie and "samesite=strict" in cookie


def test_bad_login_is_generic_and_sets_no_cookie(client, make_user):
    make_user("user1", ["VIEWER"])
    for username in ("user1", "nobody"):
        r = login(client, username, "wrong")
        assert r.status_code == 401 and "Invalid username or password" in r.json()["detail"]
        assert "set-cookie" not in r.headers


def test_mutating_requests_require_csrf_header(client):
    assert client.post("/api/v1/auth/login", json={"username": "x", "password": "y"}).status_code == 403


def test_logout_and_tampered_tokens(client, make_user, settings):
    from api.sessions import issue_token

    uid = make_user("user4", ["VIEWER"])
    login(client, "user4")
    assert client.post("/api/v1/auth/logout", headers=H).status_code == 204
    assert client.get("/api/v1/auth/me").status_code == 401
    client.cookies.set(settings.api.cookie_name, issue_token(uid, "another-secret-" * 3, 30))
    assert client.get("/api/v1/auth/me").status_code == 401
    client.cookies.set(settings.api.cookie_name, issue_token(uid, client.app.state.session_secret, -1))
    assert client.get("/api/v1/auth/me").status_code == 401


def test_viewer_cannot_upload_or_change_settings(client, make_user):
    make_user("viewer", ["VIEWER"])
    login(client, "viewer")
    assert client.get("/api/v1/days").status_code == 200
    assert client.get("/api/v1/settings").status_code == 403
    assert client.put("/api/v1/settings/rules", json={}, headers=H).status_code == 403
    r = client.post("/api/v1/days/upload", files={"file": ("a.xlsx", b"x")}, headers=H)
    assert r.status_code == 403 and r.json()["detail"] == "Not authorised" and r.json()["code"] == "forbidden"


def test_no_login_mode_acts_as_local_admin(open_client, settings):
    body = open_client.get("/api/v1/auth/me").json()
    assert body["auth_mode"] == "none" and body["username"] == settings.auth.default_user.username
    assert {p["slug"] for p in body["navigation"]} == ADMIN_PAGES
    assert open_client.post("/api/v1/auth/login", json={"username": "x", "password": "y"}, headers=H).status_code == 404


def test_security_headers(client):
    r = client.get("/api/health")
    assert r.headers["x-content-type-options"] == "nosniff"
    assert "frame-ancestors 'self'" in r.headers["content-security-policy"]
    assert r.headers["cache-control"] == "no-store"


def test_docs_disabled_in_production_like_settings(settings, engine, tmp_path):
    prod_like = settings.model_copy(update={"app": settings.app.model_copy(update={"environment": "production"})})
    with TestClient(create_app(prod_like, engine, frontend_dist=tmp_path), base_url="http://localhost") as c:
        assert c.get("/api/docs").status_code == 404


def test_navigation_filtered_by_permission():
    viewer = Principal(1, "u", "U", permissions=frozenset({Perm.VIEW_INSIGHTS.value}))
    assert {p.slug for p in visible_pages(viewer)} == VIEW_PAGES
    assert visible_pages(Principal(1, "u", "U")) == []
    assert len({p.slug for p in PAGES}) == len(PAGES) == len(ADMIN_PAGES)          # slugs unique, nothing unaccounted for
    assert len({p.path or "/" + p.slug for p in PAGES}) == len(PAGES)                # every page has its own URL


def test_spa_served_with_fallback_and_no_traversal(settings, engine, tmp_path):
    dist = tmp_path / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text("<html>APP</html>")
    (dist / "assets" / "app.js").write_text("console.log(1)")
    (tmp_path / "secret.txt").write_text("TOP SECRET")
    with TestClient(create_app(settings, engine, frontend_dist=dist)) as c:
        assert "APP" in c.get("/").text and "APP" in c.get("/insights").text
        # browsers must re-check index.html, or they keep showing the old screens after an update
        assert c.get("/").headers["cache-control"] == "no-cache" and c.get("/modules").headers["cache-control"] == "no-cache"
        assert c.get("/assets/app.js").status_code == 200
        assert "TOP SECRET" not in c.get("/..%2Fsecret.txt").text
        assert c.get("/api/v1/nope").status_code == 404


# ---------------------------------------------------------------- deployment health + Host check (DevOps phase B)
@pytest.mark.sqlite_only
def test_health_is_503_when_the_database_is_not_migrated(settings, tmp_path):
    from database.connection import create_db_engine

    fresh = create_db_engine(settings.model_copy(update={"database": settings.database.model_copy(update={"path": tmp_path / "empty.db"})}))
    with TestClient(create_app(settings, fresh, frontend_dist=tmp_path / "no-dist")) as c:
        r = c.get("/api/health")
    assert r.status_code == 503 and r.json() == {"status": "not_ready"}


def test_health_reports_the_deployed_version(settings, engine, tmp_path, monkeypatch):
    import api.main as main_mod

    info = tmp_path / "build-info.json"
    info.write_text('{"commit": "0123456789abcdef0123", "deployed_at": "2026-11-28T10:00:00Z"}', encoding="utf-8")
    monkeypatch.setattr(main_mod, "BUILD_INFO", info)
    with TestClient(create_app(settings, engine, frontend_dist=tmp_path / "no-dist")) as c:
        assert c.get("/api/health").json() == {"status": "ok", "version": "0123456789ab"}


def test_no_login_mode_refuses_foreign_host_names(open_client):
    """DNS rebinding: a page whose own name now points at 127.0.0.1 must not reach the no-login API."""
    assert open_client.get("/api/v1/auth/me", headers={"host": "attacker.example:8001"}).status_code == 400
    assert open_client.get("/api/v1/days", headers={"host": "evil.test"}).status_code == 400
    for ok in ("127.0.0.1:8001", "localhost", "[::1]:8000"):
        assert open_client.get("/api/v1/auth/me", headers={"host": ok}).status_code == 200, ok


def test_sign_in_mode_checks_host_only_when_configured(settings, engine, tmp_path):
    local = with_auth_mode(settings, "local")
    with TestClient(create_app(local, engine, frontend_dist=tmp_path / "no-dist")) as c:      # not configured: unchanged
        assert c.get("/api/health", headers={"host": "attendance.apis.local"}).status_code == 200
    pinned = local.model_copy(update={"api": local.api.model_copy(update={"allowed_hosts": ("attendance.apis.local",)}),
                                      "app": local.app.model_copy(update={"public_url": "https://hr.apis.example/portal"})})
    with TestClient(create_app(pinned, engine, frontend_dist=tmp_path / "no-dist")) as c:
        for ok in ("attendance.apis.local", "ATTENDANCE.apis.local:443", "hr.apis.example", "127.0.0.1:8000"):
            assert c.get("/api/health", headers={"host": ok}).status_code == 200, ok
        assert c.get("/api/health", headers={"host": "other.apis.local"}).status_code == 400
