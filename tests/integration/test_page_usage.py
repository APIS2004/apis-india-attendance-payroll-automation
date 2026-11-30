"""Roadmap step 0: page-use counter (per day, page and role; no user ids) and the admin totals."""

from __future__ import annotations

from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from api.main import CSRF_HEADER, create_app
from core.timeutils import today_ist
from database.connection import session_scope
from database.models.audit import PageViewDaily
from tests.conftest import TEST_PASSWORD

H = {CSRF_HEADER: "1"}


@pytest.fixture
def client(settings, engine, tmp_path):
    local = settings.model_copy(update={"auth": settings.auth.model_copy(update={"mode": "local"})})
    with TestClient(create_app(local, engine, frontend_dist=tmp_path / "no-dist")) as c:
        yield c


def login(c: TestClient, username: str):
    assert c.post("/api/v1/auth/login", json={"username": username, "password": TEST_PASSWORD}, headers=H).status_code == 200


def view(c: TestClient, slug: str):
    return c.post("/api/v1/usage/page-view", json={"slug": slug}, headers=H)


def rows(engine):
    with session_scope(engine) as s:
        return {(r.slug, r.role): r.views for r in s.scalars(select(PageViewDaily))}


def test_views_are_counted_per_page_and_role_without_user_ids(client, make_user, engine):
    make_user("hr.one", ["HR"])
    login(client, "hr.one")
    for slug in ("command-centre", "command-centre", "upload", "account"):
        assert view(client, slug).status_code == 204
    assert rows(engine) == {("command-centre", "HR"): 2, ("upload", "HR"): 1, ("account", "HR"): 1}
    assert {c.name for c in PageViewDaily.__table__.columns} == {"day", "slug", "role", "views"}


def test_unknown_or_forbidden_pages_are_not_counted(client, make_user, engine):
    make_user("viewer", ["VIEWER"])
    login(client, "viewer")
    assert view(client, "no-such-page").status_code == 422
    assert view(client, "users").status_code == 422            # an admin page this role cannot open
    assert client.post("/api/v1/usage/page-view", json={"slug": "upload", "user": "x"}, headers=H).status_code == 422
    assert rows(engine) == {}


def test_counting_needs_sign_in_and_the_csrf_header(client):
    assert view(client, "command-centre").status_code == 401
    assert client.post("/api/v1/usage/page-view", json={"slug": "command-centre"}).status_code == 403


def test_admin_totals_rank_pages_and_mark_the_top_fifth(client, make_user, engine):
    make_user("boss", ["ADMIN"])
    make_user("hr.two", ["HR"])
    today = today_ist()
    with session_scope(engine) as s:
        s.add_all([PageViewDaily(day=today, slug="upload", role="HR", views=10),
                   PageViewDaily(day=today - timedelta(days=1), slug="upload", role="ADMIN", views=2),
                   PageViewDaily(day=today, slug="mail", role="HR", views=4),
                   PageViewDaily(day=today - timedelta(days=60), slug="analytics", role="HR", views=99)])   # outside 30 days
    login(client, "hr.two")
    assert client.get("/api/v1/admin/usage").status_code == 403                  # administrators only
    client.post("/api/v1/auth/logout", headers=H)
    login(client, "boss")
    d = client.get("/api/v1/admin/usage?days=30").json()
    assert d["total"] == 16 and d["active_days"] == 2 and d["top_n"] >= 1
    first, second = d["pages"][:2]
    assert (first["slug"], first["views"], first["by_role"], first["rank"]) == ("upload", 12, {"HR": 10, "ADMIN": 2}, 1)
    assert first["share"] == 75.0 and second["cumulative_share"] == 100.0 and first["top"]
    assert first["title"] == "Upload" and first["last_day"] == today.isoformat()
    assert "analytics" not in {p["slug"] for p in d["pages"]} and "analytics" in {p["slug"] for p in d["never_opened"]}
    assert "sales-map" not in {p["slug"] for p in d["never_opened"]}               # hidden pages are not listed
