"""HR Assistant: streaming, failover, masking, permissions, limits and audit - with the network replaced by a mock."""

from __future__ import annotations

import json
from datetime import date

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import select

from api.main import CSRF_HEADER, create_app
from core.timeutils import today_ist
from database.connection import session_scope
from database.models.audit import UserActivityLog
from tests.conftest import TEST_PASSWORD

H = {CSRF_HEADER: "1"}
GROQ_KEY, GEMINI_KEY = "gsk_test_groq_key_000", "test-gemini-key-000"


def groq_ok(*texts: str) -> httpx.Response:
    lines = [f"data: {json.dumps({'choices': [{'delta': {'content': t}}]})}" for t in texts]
    lines.append("data: " + json.dumps({"choices": [{"delta": {}}], "x_groq": {"usage": {"prompt_tokens": 50, "completion_tokens": 7}}}))
    lines.append("data: [DONE]")
    return httpx.Response(200, content=("\n\n".join(lines) + "\n\n").encode())


def gemini_ok(*texts: str) -> httpx.Response:
    lines = [f"data: {json.dumps({'candidates': [{'content': {'parts': [{'text': t}]}}]})}" for t in texts]
    lines.append("data: " + json.dumps({"candidates": [], "usageMetadata": {"promptTokenCount": 60, "candidatesTokenCount": 9}}))
    return httpx.Response(200, content=("\n\n".join(lines) + "\n\n").encode())


class FakeNet:
    """Answers Groq and Gemini calls from queued responses and records every request."""

    def __init__(self) -> None:
        self.groq: list[httpx.Response] = []
        self.gemini: list[httpx.Response] = []
        self.requests: list[httpx.Request] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if request.url.host == "api.groq.com":
            return self.groq.pop(0)
        if request.url.host == "generativelanguage.googleapis.com":
            return self.gemini.pop(0)
        raise AssertionError(f"unexpected call to {request.url}")

    def body(self, i: int) -> dict:
        return json.loads(self.requests[i].content)


def ai_settings(settings, **update):
    ai = settings.ai.model_copy(update={"enabled": True, "data_access": False, "groq_api_key": SecretStr(GROQ_KEY),
                                        "gemini_api_key": SecretStr(GEMINI_KEY), **update})
    return settings.model_copy(update={"ai": ai, "auth": settings.auth.model_copy(update={"mode": "local"})})


@pytest.fixture
def net():
    return FakeNet()


def make_client(settings, engine, tmp_path, net, **update):
    app = create_app(ai_settings(settings, **update), engine, frontend_dist=tmp_path / "no-dist")
    app.state.ai_transport = httpx.MockTransport(net.handler)
    return TestClient(app)


def login(c: TestClient, username: str):
    assert c.post("/api/v1/auth/login", json={"username": username, "password": TEST_PASSWORD}, headers=H).status_code == 200


def ask(c: TestClient, text: str, mode: str = "quick", history: list[dict] | None = None):
    r = c.post("/api/v1/ai/chat", json={"mode": mode, "messages": (history or []) + [{"role": "user", "content": text}]},
               headers=H)
    return r, parse(r.text)


def parse(text: str) -> list[tuple[str, dict]]:
    out = []
    for block in text.strip().split("\n\n"):
        lines = dict(line.split(": ", 1) for line in block.splitlines() if ": " in line)
        if "event" in lines:
            out.append((lines["event"], json.loads(lines["data"])))
    return out


def audit_rows(engine) -> list[UserActivityLog]:
    with session_scope(engine) as s:
        rows = list(s.scalars(select(UserActivityLog).where(UserActivityLog.action == "AI_CHAT")))
        s.expunge_all()
        return rows


def test_quick_assist_streams_from_groq_with_masking_and_the_hr_system_prompt(settings, engine, tmp_path, net, make_user):
    make_user("hr.one", ["HR"])
    net.groq.append(groq_ok("Here is ", "your draft."))
    with make_client(settings, engine, tmp_path, net) as c:
        login(c, "hr.one")
        r, events = ask(c, "Draft a warning letter for SL00157, PAN ABCDE1234F.")
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/event-stream")
    kinds = [e for e, _ in events]
    assert kinds == ["meta", "delta", "delta", "done"]
    meta = events[0][1]
    assert (meta["provider"], meta["label"], meta["fallback"]) == ("groq", "Quick Assist", None)
    assert meta["masked"] == {"PAN": 1, "EMPLOYEE_CODE": 1}
    assert "".join(d["text"] for e, d in events if e == "delta") == "Here is your draft."
    assert events[-1][1]["usage"] == {"input_tokens": 50, "output_tokens": 7}

    sent = net.body(0)
    assert net.requests[0].headers["Authorization"] == f"Bearer {GROQ_KEY}" and sent["stream"] is True
    assert sent["model"] == "openai/gpt-oss-120b" and sent["messages"][0]["role"] == "system"
    assert "You are APISIQ, the APIS India Limited HR Virtual Assistant" in sent["messages"][0]["content"]
    question = sent["messages"][-1]["content"]
    assert "SL00157" not in question and "ABCDE1234F" not in question and "[PAN]" in question
    assert GROQ_KEY not in r.text and GEMINI_KEY not in r.text


def test_groq_rate_limit_falls_back_to_gemini_and_says_so(settings, engine, tmp_path, net, make_user):
    make_user("hr.one", ["HR"])
    net.groq += [httpx.Response(429, json={"error": {"message": "rate limited"}}),
                 httpx.Response(429, json={"error": {"message": "rate limited"}})]     # main and backup model
    net.gemini.append(gemini_ok("Answer from Gemini."))
    with make_client(settings, engine, tmp_path, net) as c:
        login(c, "hr.one")
        _, events = ask(c, "What is the notice period norm?")
    meta = events[0][1]
    assert meta["provider"] == "gemini" and meta["fallback"] == {"from": "Quick Assist (openai/gpt-oss-120b)",
                                                                 "reason": "rate limit or quota reached"}
    assert events[-1] == ("done", {"provider": "gemini", "usage": {"input_tokens": 60, "output_tokens": 9}})
    gem = net.requests[2]
    assert gem.headers["x-goog-api-key"] == GEMINI_KEY and GEMINI_KEY not in str(gem.url)
    assert str(gem.url).endswith("/gemini-3.8-flash:streamGenerateContent?alt=sse")
    assert "rate limited" not in json.dumps(events)                       # provider error text is never shown
    assert audit_rows(engine)[0].detail and json.loads(audit_rows(engine)[0].detail)["fallback_from"] == "groq:openai/gpt-oss-120b"


def test_deep_analyst_asks_gemini_first_and_maps_roles(settings, engine, tmp_path, net, make_user):
    make_user("hr.one", ["HR"])
    net.gemini.append(gemini_ok("Deep answer."))
    with make_client(settings, engine, tmp_path, net) as c:
        login(c, "hr.one")
        _, events = ask(c, "Now make it formal.", mode="deep",
                        history=[{"role": "user", "content": "Draft an offer letter"}, {"role": "assistant", "content": "Draft..."}])
    assert events[0][1]["provider"] == "gemini" and len(net.requests) == 1
    body = net.body(0)
    assert [m["role"] for m in body["contents"]] == ["user", "model", "user"]
    assert "Deep Analyst" in body["systemInstruction"]["parts"][0]["text"]


def test_both_providers_down_gives_a_clear_error(settings, engine, tmp_path, net, make_user):
    make_user("hr.one", ["HR"])
    net.groq += [httpx.Response(503, text="overloaded")] * 2
    net.gemini += [httpx.Response(500, text="boom")] * 2
    with make_client(settings, engine, tmp_path, net) as c:
        login(c, "hr.one")
        _, events = ask(c, "Hello")
    assert events == [("error", {"code": "unavailable", "message": "Neither AI service answered just now. Please try again in a minute."})]
    assert audit_rows(engine)[0].outcome == "FAILED"


def test_failure_after_the_first_words_stops_without_switching(settings, engine, tmp_path, net, make_user):
    make_user("hr.one", ["HR"])
    broken = ("data: " + json.dumps({"choices": [{"delta": {"content": "Partial"}}]}) + "\n\n"
              + "data: " + json.dumps({"error": {"message": "internal"}}) + "\n\n")
    net.groq.append(httpx.Response(200, content=broken.encode()))
    with make_client(settings, engine, tmp_path, net) as c:
        login(c, "hr.one")
        _, events = ask(c, "Hello")
    assert [e for e, _ in events] == ["meta", "delta", "error"] and events[-1][1]["code"] == "interrupted"
    assert len(net.requests) == 1                                          # Gemini was not asked half-way


def test_holiday_calendar_is_given_as_reference(settings, engine, tmp_path, net, make_user):
    from database.models.staff import PocketHoliday

    from datetime import timedelta

    soon = today_ist() + timedelta(days=10)
    with session_scope(engine) as s:
        s.add(PocketHoliday(year=soon.year, location="HO Delhi", holiday_date=soon, name="Christmas"))
        s.add_all([PocketHoliday(year=soon.year, location=f"Depot {i}", holiday_date=soon, name="Christmas") for i in range(30)])
        s.add(PocketHoliday(year=soon.year, location="HO Delhi", holiday_date=soon + timedelta(days=200), name="Too far"))
    make_user("hr.one", ["HR"])
    net.groq.append(groq_ok("25-Dec."))
    with make_client(settings, engine, tmp_path, net) as c:
        login(c, "hr.one")
        _, events = ask(c, "When is Christmas holiday?")
    assert events[0][1]["references"] == ["HR Command Centre: menu and what each page is for",
                                          "APIS India holidays, next 120 days (Pocket HRMS)"]
    system = net.body(0)["messages"][0]["content"]
    assert "Christmas - 31 locations" in system and "Depot 7" not in system and "Too far" not in system


def test_audit_keeps_numbers_not_words(settings, engine, tmp_path, net, make_user):
    make_user("hr.one", ["HR"])
    net.groq.append(groq_ok("Secret answer text"))
    with make_client(settings, engine, tmp_path, net) as c:
        login(c, "hr.one")
        ask(c, "my private question words")
    row = audit_rows(engine)[0]
    detail = json.loads(row.detail)
    assert row.username == "hr.one" and row.outcome == "SUCCESS"
    assert detail["provider"] == "groq" and detail["usage_out"] == 7 and detail["answer_chars"] == len("Secret answer text")
    assert "private question" not in row.detail and "Secret answer" not in row.detail


def test_switched_off_permissions_and_daily_limit(settings, engine, tmp_path, net, make_user):
    make_user("hr.one", ["HR"])
    make_user("viewer", ["VIEWER"])
    # switched off: status says so, chat refuses, no call is made
    with make_client(settings, engine, tmp_path, net, enabled=False) as c:
        login(c, "hr.one")
        st = c.get("/api/v1/ai/status").json()
        assert st["enabled"] is False and GROQ_KEY not in json.dumps(st)
        r = c.post("/api/v1/ai/chat", json={"messages": [{"role": "user", "content": "hi"}]}, headers=H)
        assert r.status_code == 503 and r.json()["code"] == "unavailable"
    # Management / HOD has no USE_AI
    with make_client(settings, engine, tmp_path, net) as c:
        login(c, "viewer")
        assert c.get("/api/v1/ai/status").status_code == 403
        assert c.post("/api/v1/ai/chat", json={"messages": [{"role": "user", "content": "hi"}]}, headers=H).status_code == 403
    # daily limit
    net.groq.append(groq_ok("one"))
    with make_client(settings, engine, tmp_path, net, daily_requests_per_user=1) as c:
        login(c, "hr.one")
        st = c.get("/api/v1/ai/status").json()
        assert st["enabled"] is True and st["used_today"] == 0 and st["providers"][0]["configured"] is True
        assert ask(c, "first")[0].status_code == 200
        r = c.post("/api/v1/ai/chat", json={"messages": [{"role": "user", "content": "second"}]}, headers=H)
        assert r.status_code == 429 and "limit" in r.json()["detail"]
    assert len(net.requests) == 1
    assert len(audit_rows(engine)) == 1


def test_input_checks(settings, engine, tmp_path, net, make_user):
    make_user("hr.one", ["HR"])
    with make_client(settings, engine, tmp_path, net, max_message_chars=200) as c:
        login(c, "hr.one")
        long = c.post("/api/v1/ai/chat", json={"messages": [{"role": "user", "content": "x" * 201}]}, headers=H)
        assert long.status_code == 422 and "longer than" in long.json()["detail"]
        last = c.post("/api/v1/ai/chat", json={"messages": [{"role": "user", "content": "a"}, {"role": "assistant", "content": "b"}]},
                      headers=H)
        assert last.status_code == 422
        assert c.post("/api/v1/ai/chat", json={"messages": [{"role": "system", "content": "x"}]}, headers=H).status_code == 422
        assert c.post("/api/v1/ai/chat", json={"messages": [{"role": "user", "content": "hi"}]}).status_code == 403   # CSRF header
    assert net.requests == []


def test_keys_come_only_from_the_environment(config_copy, isolated_env, monkeypatch):
    from core.config import load_settings
    from core.exceptions import ConfigurationError

    monkeypatch.setenv("GROQ_API_KEY", "  gsk_from_env  ")
    monkeypatch.setenv("AI_ENABLED", "true")
    s = load_settings(config_copy)
    assert s.ai.enabled and s.ai.groq_api_key.get_secret_value() == "gsk_from_env" and s.ai.gemini_api_key is None
    assert "gsk_from_env" not in repr(s.ai)
    text = (config_copy / "settings.yaml").read_text(encoding="utf-8")
    (config_copy / "settings.yaml").write_text(text + "\nai:\n  groq_api_key: nope\n", encoding="utf-8")
    with pytest.raises(ConfigurationError):
        load_settings(config_copy)


def test_a_busy_model_falls_back_to_the_same_providers_smaller_model_first(settings, engine, tmp_path, net, make_user):
    make_user("hr.one", ["HR"])
    net.groq += [httpx.Response(429, json={"error": {"message": "tpm"}}), groq_ok("From the backup model.")]
    with make_client(settings, engine, tmp_path, net) as c:
        login(c, "hr.one")
        _, events = ask(c, "Leave rules?")
    meta = events[0][1]
    assert (meta["provider"], meta["model"]) == ("groq", "openai/gpt-oss-20b")
    assert meta["fallback"]["from"] == "Quick Assist (openai/gpt-oss-120b)"
    assert [net.body(i)["model"] for i in range(2)] == ["openai/gpt-oss-120b", "openai/gpt-oss-20b"]
    assert net.body(0)["max_completion_tokens"] == 900                      # Quick Assist: small answer budget


def test_deep_overload_tries_gemini_lite_before_groq(settings, engine, tmp_path, net, make_user):
    make_user("hr.one", ["HR"])
    net.gemini += [httpx.Response(503, json={"error": {"message": "high demand"}}), gemini_ok("Lite answer.")]
    with make_client(settings, engine, tmp_path, net) as c:
        login(c, "hr.one")
        _, events = ask(c, "Summarise the leave policy", mode="deep")
    assert (events[0][1]["provider"], events[0][1]["model"]) == ("gemini", "gemini-3.5-flash-lite")
    assert str(net.requests[1].url).endswith("/gemini-3.5-flash-lite:streamGenerateContent?alt=sse")
    assert net.body(1)["generationConfig"]["maxOutputTokens"] == 2048


def test_the_current_page_and_the_portal_guide_are_context(settings, engine, tmp_path, net, make_user):
    make_user("hr.one", ["HR"])
    net.groq.append(groq_ok("Open the Emails tab."))
    with make_client(settings, engine, tmp_path, net) as c:
        login(c, "hr.one")
        r = c.post("/api/v1/ai/chat", json={"mode": "quick", "page": "sales-mail",
                                            "messages": [{"role": "user", "content": "How do I approve these?"}]}, headers=H)
        assert r.status_code == 200
        bogus = c.post("/api/v1/ai/chat", json={"page": "x" * 65, "messages": [{"role": "user", "content": "hi"}]}, headers=H)
        assert bogus.status_code == 422
    system = net.body(0)["messages"][0]["content"]
    assert "The user is on this page of the portal: Attendance Automation > Approve emails (Sales)." in system
    assert "Approve emails: check and approve the daily emails" in system
    assert len(system) < 12_000                                              # far below the Groq per-minute limit
