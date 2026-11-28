"""Lightweight authentication for 2-3 users: bootstrap root, forced password change, session revocation, sign-in rate
limiting and Administrator-only user management."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from api.main import CSRF_HEADER, create_app
from database.connection import session_scope
from database.models.security import AppUser
from security.bootstrap import ensure_bootstrap_admin
from security.ratelimit import LoginRateLimiter
from tests.conftest import TEST_PASSWORD

H = {CSRF_HEADER: "1"}
NEW_PASSWORD = "Strong-Passw0rd-2026!"


@pytest.fixture
def local(settings, engine, tmp_path):
    s = settings.model_copy(update={"auth": settings.auth.model_copy(update={"mode": "local"})})
    with TestClient(create_app(s, engine, frontend_dist=tmp_path / "none")) as c:
        yield c


def login(c, user, pw):
    return c.post("/api/v1/auth/login", json={"username": user, "password": pw}, headers=H)


def test_bootstrap_root_only_on_an_empty_database(engine):
    with session_scope(engine) as s:
        assert ensure_bootstrap_admin(s, {}) is None                                   # no secret configured: nothing
        assert ensure_bootstrap_admin(s, {"APP_BOOTSTRAP_PASSWORD": "root"}) == "root"
        root = s.query(AppUser).filter_by(username="root").one()
        assert root.must_change_password and root.password_hash != "root" and root.password_hash.startswith("$2")
        assert ensure_bootstrap_admin(s, {"APP_BOOTSTRAP_PASSWORD": "root"}) is None   # users exist: never again


def test_root_root_must_change_password_before_anything_else(local, engine):
    with session_scope(engine) as s:
        ensure_bootstrap_admin(s, {"APP_BOOTSTRAP_PASSWORD": "root"})
    r = login(local, "root", "root")
    assert r.status_code == 200 and r.json()["must_change_password"] is True and r.json()["navigation"] == []
    assert local.get("/api/v1/days").status_code == 403                               # blocked until changed
    assert "Password change required" in local.get("/api/v1/command-centre").json()["detail"]
    weak = local.post("/api/v1/auth/change-password", json={"current_password": "root", "new_password": "root"}, headers=H)
    assert weak.status_code == 422
    wrong = local.post("/api/v1/auth/change-password", json={"current_password": "nope", "new_password": NEW_PASSWORD}, headers=H)
    assert wrong.status_code == 400
    ok = local.post("/api/v1/auth/change-password", json={"current_password": "root", "new_password": NEW_PASSWORD}, headers=H)
    assert ok.status_code == 200 and ok.json()["must_change_password"] is False and ok.json()["navigation"]
    assert local.get("/api/v1/days").status_code == 200
    assert login(local, "root", "root").status_code == 401                            # root/root no longer works


def test_logout_revokes_the_token_on_the_server(local, make_user, settings):
    make_user("hr.one", ["HR"])
    assert login(local, "hr.one", TEST_PASSWORD).status_code == 200
    stolen = local.cookies.get(settings.api.cookie_name)
    assert local.post("/api/v1/auth/logout", headers=H).status_code == 204
    local.cookies.set(settings.api.cookie_name, stolen)                                # replay the old cookie
    assert local.get("/api/v1/auth/me").status_code == 401


def test_sign_in_rate_limit(local, make_user):
    make_user("victim", ["VIEWER"])
    from api.routers import auth as auth_router

    auth_router._limiter = LoginRateLimiter(max_failures=3, window_seconds=600)
    for _ in range(3):
        assert login(local, "victim", "wrong").status_code == 401
    r = login(local, "victim", TEST_PASSWORD)
    assert r.status_code == 429 and int(r.headers["Retry-After"]) > 0
    auth_router._limiter = LoginRateLimiter()


def test_limiter_window_expires():
    t = [0.0]
    lim = LoginRateLimiter(max_failures=2, window_seconds=10, clock=lambda: t[0])
    lim.failed("ip"); lim.failed("ip")
    assert lim.blocked("ip") > 0
    t[0] = 11
    assert lim.blocked("ip") == 0


def test_admin_user_management(local, make_user):
    make_user("admin.one", ["ADMIN"])
    make_user("viewer.one", ["VIEWER"])
    assert login(local, "viewer.one", TEST_PASSWORD).status_code == 200
    assert local.get("/api/v1/users").status_code == 403                               # not an Administrator
    assert login(local, "admin.one", TEST_PASSWORD).status_code == 200
    body = local.get("/api/v1/users").json()
    assert {u["username"] for u in body["users"]} == {"admin.one", "viewer.one"} and "password_hash" not in str(body)
    bad = local.post("/api/v1/users", json={"username": "hr.two", "display_name": "HR Two", "role": "HR",
                                            "temporary_password": "short"}, headers=H)
    assert bad.status_code == 422
    made = local.post("/api/v1/users", json={"username": "hr.two", "display_name": "HR Two", "role": "HR",
                                             "temporary_password": NEW_PASSWORD}, headers=H)
    assert made.status_code == 201 and made.json()["must_change_password"] is True and made.json()["role_label"] == "HR Operator"
    uid = made.json()["user_id"]
    assert local.post("/api/v1/users", json={"username": "HR.Two", "display_name": "x", "role": "HR",
                                             "temporary_password": NEW_PASSWORD}, headers=H).status_code == 409
    assert local.put(f"/api/v1/users/{uid}", json={"is_active": False}, headers=H).json()["is_active"] is False
    assert local.post(f"/api/v1/users/{uid}/reset-password", json={"temporary_password": NEW_PASSWORD + "x"},
                      headers=H).json()["must_change_password"] is True
    me = local.get("/api/v1/auth/me").json()
    last_admin = local.put(f"/api/v1/users/{me['user_id']}", json={"role": "VIEWER"}, headers=H)
    assert last_admin.status_code == 409                                               # last Administrator is protected


def test_role_change_ends_the_users_sessions(settings, engine, tmp_path, make_user):
    s = settings.model_copy(update={"auth": settings.auth.model_copy(update={"mode": "local"})})
    make_user("admin.one", ["ADMIN"])
    uid = make_user("hr.one", ["HR"])
    app = create_app(s, engine, frontend_dist=tmp_path / "none")
    with TestClient(app) as admin, TestClient(app) as hr:
        assert login(hr, "hr.one", TEST_PASSWORD).status_code == 200
        assert login(admin, "admin.one", TEST_PASSWORD).status_code == 200
        assert admin.put(f"/api/v1/users/{uid}", json={"role": "VIEWER"}, headers=H).status_code == 200
        assert hr.get("/api/v1/auth/me").status_code == 401
