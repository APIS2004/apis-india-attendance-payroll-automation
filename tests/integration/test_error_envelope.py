"""Roadmap step 1: one error format (detail + code + request_id), a request id on every response, a catch-all 500."""

from __future__ import annotations

import json
import logging

import pytest
from fastapi.testclient import TestClient

from api.errors import REQUEST_ID_HEADER
from api.main import CSRF_HEADER, create_app
from core.logging_setup import JsonFormatter, RunContextFilter

H = {CSRF_HEADER: "1"}


def _local(settings):
    return settings.model_copy(update={"auth": settings.auth.model_copy(update={"mode": "local"})})


@pytest.fixture
def app(settings, engine, tmp_path):
    app = create_app(_local(settings), engine, frontend_dist=tmp_path / "no-dist")

    @app.get("/api/v1/_test/boom")
    def boom():
        raise RuntimeError("secret internals must not reach the browser")

    return app


@pytest.fixture
def client(app):
    with TestClient(app, raise_server_exceptions=False) as c:
        yield c


def test_every_response_carries_a_request_id(client):
    ok = client.get("/api/health")
    assert ok.status_code == 200 and len(ok.headers[REQUEST_ID_HEADER]) == 16
    assert ok.json() == {"status": "ok"}                       # success bodies are unchanged
    assert client.get("/api/health").headers[REQUEST_ID_HEADER] != ok.headers[REQUEST_ID_HEADER]


def test_a_safe_incoming_request_id_is_kept_and_an_unsafe_one_replaced(client):
    assert client.get("/api/health", headers={REQUEST_ID_HEADER: "proxy-1234abcd"}).headers[REQUEST_ID_HEADER] == "proxy-1234abcd"
    bad = client.get("/api/health", headers={REQUEST_ID_HEADER: "<script>alert(1)</script>"}).headers[REQUEST_ID_HEADER]
    assert bad != "<script>alert(1)</script>" and bad.isalnum()


def test_401_has_detail_code_and_request_id(client):
    r = client.get("/api/v1/auth/me")
    body = r.json()
    assert r.status_code == 401 and isinstance(body["detail"], str)
    assert body["code"] == "unauthorized" and body["request_id"] == r.headers[REQUEST_ID_HEADER]


def test_unknown_api_route_is_404_in_the_envelope(client):
    r = client.get("/api/v1/no-such-thing")
    assert r.status_code == 404 and r.json()["code"] == "not_found" and r.json()["request_id"]


def test_missing_csrf_header_keeps_its_message(client):
    r = client.post("/api/v1/auth/login", json={"username": "x", "password": "y"})
    assert r.status_code == 403 and r.json()["detail"] == "Missing request header" and r.json()["code"] == "forbidden"


def test_validation_error_is_a_sentence_plus_fields(client):
    r = client.post("/api/v1/auth/login", json={"username": "x"}, headers=H)
    body = r.json()
    assert r.status_code == 422 and body["code"] == "validation_error"
    assert isinstance(body["detail"], str) and "password" in body["detail"]
    assert any(f["field"].endswith("password") and f["message"] for f in body["fields"])


def test_unexpected_error_is_a_500_without_internals_and_is_logged(client, caplog):
    with caplog.at_level(logging.ERROR, logger="api"):
        r = client.get("/api/v1/_test/boom")
    body = r.json()
    rid = r.headers[REQUEST_ID_HEADER]
    assert r.status_code == 500 and body["code"] == "internal_error"
    assert body["request_id"] == rid and rid in body["detail"]
    assert "secret internals" not in r.text
    assert r.headers["Cache-Control"] == "no-store" and r.headers["X-Content-Type-Options"] == "nosniff"
    record = next(rec for rec in caplog.records if rec.getMessage() == "unexpected error")
    assert record.request_id == rid and record.exc_info


def test_structured_detail_from_a_route_is_left_as_it_was(app):
    from fastapi import HTTPException

    @app.get("/api/v1/_test/structured")
    def structured():
        raise HTTPException(status_code=409, detail={"unmapped": {"status": ["X"]}})

    with TestClient(app) as c:
        body = c.get("/api/v1/_test/structured").json()
    assert body["detail"] == {"unmapped": {"status": ["X"]}} and body["code"] == "conflict"


def test_log_lines_carry_the_request_id():
    record = logging.makeLogRecord({"name": "api", "levelno": logging.INFO, "levelname": "INFO", "msg": "x"})
    record.request_id = "abc123abc123abcd"
    RunContextFilter().filter(record)
    payload = json.loads(JsonFormatter().format(record))
    assert payload["request_id"] == "abc123abc123abcd" and "request_id" not in payload.get("extra", {})
