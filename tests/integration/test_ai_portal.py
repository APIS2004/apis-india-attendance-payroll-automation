"""HR Assistant with portal access: reads as the signed-in user, proposes actions the user confirms, Auto routing."""

from __future__ import annotations

import json

import httpx
from sqlalchemy import select

from ai import portal, route
from database.connection import session_scope
from database.models.audit import UserActivityLog
from database.models.staff import PocketEmployee
from tests.integration.test_ai_assistant import FakeNet, H, gemini_ok, login, make_client, parse


def tool_call(name: str, args: dict, cid: str = "c1") -> httpx.Response:
    return httpx.Response(200, json={"choices": [{"message": {"role": "assistant", "content": None, "tool_calls": [
        {"id": cid, "type": "function", "function": {"name": name, "arguments": json.dumps(args)}}]}}],
        "usage": {"prompt_tokens": 900, "completion_tokens": 20}})


def final(text: str) -> httpx.Response:
    return httpx.Response(200, json={"choices": [{"message": {"role": "assistant", "content": text}}],
                                     "usage": {"prompt_tokens": 1200, "completion_tokens": 40}})


def chat(c, text: str, mode: str = "auto", history: list | None = None, page: str | None = None):
    body = {"mode": mode, "messages": (history or []) + [{"role": "user", "content": text}]}
    if page:
        body["page"] = page
    r = c.post("/api/v1/ai/chat", json=body, headers=H)
    return r, parse(r.text)


def client_for(settings, engine, tmp_path, net):
    return make_client(settings, engine, tmp_path, net, data_access=True)


def test_reads_the_portal_as_the_user_and_answers_from_it(settings, engine, tmp_path, make_user):
    make_user("hr.one", ["HR"])
    with session_scope(engine) as s:
        s.add(PocketEmployee(code="HO0034", name="Ravi Kumar", category="Head Office", department="Finance",
                             emp_status="Live", is_active=True, raw_hash="x"))
    net = FakeNet()
    net.groq += [tool_call("read_portal", {"path": "/staff/dashboard", "params": {"q": "HO0034"}}),
                 final("**Ravi Kumar** (HO0034) works in Finance.")]
    with client_for(settings, engine, tmp_path, net) as c:
        login(c, "hr.one")
        r, events = chat(c, "Which department is HO0034 in?")
    kinds = [e for e, _ in events]
    assert kinds[:2] == ["activity", "activity"] and kinds[-1] == "done"
    assert events[0][1]["label"] == "Read /staff/dashboard" and events[1][1]["status"] == "done"
    meta = dict(events)["meta"]
    assert (meta["provider"], meta["route"], meta["auto"], meta["data"]) == ("groq", "quick", True, True)
    assert "Ravi Kumar" in "".join(d["text"] for e, d in events if e == "delta")
    first, second = json.loads(net.requests[0].content), json.loads(net.requests[1].content)
    assert first["tools"][0]["function"]["name"] == "read_portal" and first["tool_choice"] == "auto"
    assert "HO0034" in first["messages"][-1]["content"]                          # codes are not masked on this route
    assert "/staff/dashboard?q=" in first["messages"][0]["content"]              # the catalogue is in the instruction
    tool_msg = second["messages"][-1]
    assert tool_msg["role"] == "tool" and tool_msg["tool_call_id"] == "c1" and "Ravi Kumar" in tool_msg["content"]
    assert second["messages"][-2]["tool_calls"][0]["id"] == "c1"                 # the assistant turn is echoed back
    with session_scope(engine) as s:
        row = s.scalars(select(UserActivityLog).where(UserActivityLog.action == "AI_CHAT")).one()
        detail = json.loads(row.detail)
    assert detail["pages_read"] == ["/staff/dashboard"] and detail["auto"] is True
    assert "Ravi" not in row.detail and "HO0034" not in row.detail               # no names or values in the audit


def test_the_users_own_permissions_apply_and_downloads_are_refused(settings, engine, tmp_path, make_user):
    make_user("hr.one", ["HR"])                                                  # HR: no ADMIN_USERS
    net = FakeNet()
    net.groq += [tool_call("read_portal", {"path": "/admin/audit"}, "a1"),
                 tool_call("read_portal", {"path": "/reports/attendance/excel"}, "a2"),
                 final("You do not have access to the audit log.")]
    with client_for(settings, engine, tmp_path, net) as c:
        login(c, "hr.one")
        _, events = chat(c, "Show the audit log for today", mode="quick")
    statuses = [(d["label"], d["status"]) for e, d in events if e == "activity" and d["status"] != "running"]
    assert statuses == [("Read /admin/audit", "failed"), ("Read /reports/attendance/excel", "failed")]
    tool_results = [m["content"] for m in json.loads(net.requests[2].content)["messages"] if m["role"] == "tool"]
    assert "HTTP 403" in tool_results[0] and "download or a protected route" in tool_results[1]


def test_actions_are_only_proposed_for_the_user_to_confirm(settings, engine, tmp_path, make_user):
    make_user("hr.one", ["HR"])
    net = FakeNet()
    net.groq += [tool_call("propose_action", {"action": "ho_daily_job", "report_date": "2026-11-29"}),
                 final("I have prepared the daily job for 29-Nov. Click Confirm to run it.")]
    with client_for(settings, engine, tmp_path, net) as c:
        login(c, "hr.one")
        _, events = chat(c, "Run the daily job for 29 Nov")
        jobs = c.get("/api/v1/jobs").json()
    card = dict(events)["action"]
    assert (card["action"], card["method"], card["path"], card["allowed"]) == ("ho_daily_job", "POST", "/jobs/daily", True)
    assert card["body"] == {"report_date": "2026-11-29", "send_mode": "manual"}            # emails wait for approval
    assert "Emails: wait on Approve emails" in card["details"]
    assert not jobs.get("runs") and not jobs.get("history")                                 # nothing ran


def test_auto_sends_drafting_to_gemini_without_portal_data(settings, engine, tmp_path, make_user):
    make_user("hr.one", ["HR"])
    net = FakeNet()
    net.gemini.append(gemini_ok("Dear team, ..."))
    history = [{"role": "user", "content": "Who was absent yesterday?"},
               {"role": "assistant", "content": "Absent: Ravi Kumar (HO0034), Sita Devi (HO0035).", "data": True}]
    with client_for(settings, engine, tmp_path, net) as c:
        login(c, "hr.one")
        _, events = chat(c, "Draft a formal circular about punctuality", history=history)
    meta = dict(events)["meta"]
    assert (meta["provider"], meta["route"], meta["data_access"]) == ("gemini", "deep", False)
    sent = json.dumps(json.loads(net.requests[0].content))
    assert "Ravi Kumar" not in sent and "not shared with this assistant" in sent
    assert "read_portal" not in sent and "NO access to the portal's data" in sent


def test_a_rate_limited_model_hands_the_same_conversation_to_the_backup(settings, engine, tmp_path, make_user):
    make_user("hr.one", ["HR"])
    net = FakeNet()
    net.groq += [httpx.Response(429, json={"error": {"message": "tpm"}}), final("All good.")]
    with client_for(settings, engine, tmp_path, net) as c:
        login(c, "hr.one")
        _, events = chat(c, "How many people were late yesterday?")
    meta = dict(events)["meta"]
    assert meta["model"] == "openai/gpt-oss-20b" and meta["fallback"]["from"] == "Quick Assist (openai/gpt-oss-120b)"
    assert json.loads(net.requests[1].content)["model"] == "openai/gpt-oss-20b"


def test_route_rules():
    assert route.decide("How many absent yesterday in Finance?") == "quick"
    assert route.decide("Show HO0034 attendance") == "quick"
    assert route.decide("Sync Pocket HRMS now") == "quick"
    assert route.decide("Draft a maternity leave policy for a manufacturing company") == "deep"
    assert route.decide("Draft a warning letter for HO0034 using his late days") == "quick"
    assert route.decide("hello") == "quick"


def test_portal_paths_and_trimming():
    assert portal.clean_path("/api/v1/days/2026-11-29", None) == "/api/v1/days/2026-11-29"
    assert portal.clean_path("/staff/dashboard", {"q": "Ravi K", "status_filter": ""}) == "/api/v1/staff/dashboard?q=Ravi+K"
    assert portal.clean_path("/payroll/employees/HO1", {"reveal": "bank"}) == "/api/v1/payroll/employees/HO1"
    for bad in ("../etc", "/days/{date}", "/ai/chat", "/auth/me", "/payroll/runs/3/payslips/HO1.pdf", "days"):
        try:
            portal.clean_path(bad, None)
            raise AssertionError(bad)
        except portal.ReadError:
            pass
    big = {"rows": [{"n": i, "note": "x" * 500} for i in range(100)]}
    text = portal.compact(big)
    assert len(text) <= portal.MAX_RESULT_CHARS + 40 and "more not shown" in text or "[cut" in text
