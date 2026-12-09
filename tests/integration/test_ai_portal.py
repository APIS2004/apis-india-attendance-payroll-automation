"""APISIQ with portal access: reads as the signed-in user, never acts (no action tool), Auto routing."""

from __future__ import annotations

import json
import re

import httpx
import pytest
from sqlalchemy import select

from ai import portal, route
from api.main import create_app
from database.connection import session_scope
from database.models.audit import UserActivityLog
from database.models.staff import PocketEmployee
from tests.integration.test_ai_assistant import (
    FakeNet,
    H,
    gemini_ok,
    login,
    make_client,
    parse,
)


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
    assert first["tool_choice"] == "auto"
    assert "HO0034" in first["messages"][-1]["content"]                          # codes are not masked on this route
    assert "Database schema for query_data" in first["messages"][0]["content"]  # exact lookups: the schema is given
    from ai import tools as fixed_tools
    assert [t["function"]["name"] for t in first["tools"]] ==         [t["function"]["name"] for t in fixed_tools.TOOL_SPECS] + ["describe_tables", "read_portal", "query_data"]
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


def test_apisiq_cannot_act_even_when_the_model_tries(settings, engine, tmp_path, make_user):
    """No action tool is offered; a made-up one is refused and nothing runs (APISIQ is read-only)."""
    make_user("hr.one", ["HR"])
    net = FakeNet()
    net.groq += [tool_call("propose_action", {"action": "ho_daily_job", "send_now": True}),
                 final("I can only read the portal; run the daily job from Automation.")]
    with client_for(settings, engine, tmp_path, net) as c:
        login(c, "hr.one")
        _, events = chat(c, "Run the daily job for 29 Nov and send the emails now")
        jobs = c.get("/api/v1/jobs").json()
    assert "action" not in [e for e, _ in events]                                   # no confirm card is ever sent
    offered = [t["function"]["name"] for t in json.loads(net.requests[0].content)["tools"]]
    assert "propose_action" not in offered
    tool_result = json.loads(net.requests[1].content)["messages"][-1]["content"]
    assert tool_result.startswith("ERROR: unknown tool propose_action") and "can only read" in tool_result
    assert not jobs.get("runs") and not jobs.get("history")                         # nothing ran
    system = json.loads(net.requests[0].content)["messages"][0]["content"]
    assert "You only READ" in system and "propose_action" not in system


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
    for bad in ("../etc", "/days/{date}", "/ai/chat", "/auth/me", "/payroll/runs/3/payslips/HO1.pdf", "days",
                "/staff/sync", "/jobs/daily", "/monthly/2026-11/send"):     # not GET pages of the app
        try:
            portal.clean_path(bad, None)
            raise AssertionError(bad)
        except portal.ReadError:
            pass
    big = {"rows": [{"n": i, "note": "x" * 500} for i in range(100)]}
    text = portal.compact(big)
    assert len(text) <= portal.MAX_RESULT_CHARS + 40 and "more not shown" in text or "[cut" in text


def test_every_get_page_of_the_app_is_readable_and_nothing_else(settings, engine, tmp_path):
    """Complete application access (09-Dec-2026): any GET page under /api/v1, never a download, auth, AI or write."""
    app = create_app(settings, engine, frontend_dist=tmp_path)
    paths = app.openapi()["paths"]
    gets = [p[len("/api/v1"):] for p, ops in paths.items() if "get" in ops and p.startswith("/api/v1/")]
    readable = [p for p in gets if not portal._DENY.search(p)]
    assert len(readable) >= 90
    for p in readable:                                   # every one of them, placeholders filled in
        filled = re.sub(r"\{[^}]+\}", "X1", p)
        assert portal.clean_path(filled, None, app).startswith("/api/v1/"), p
    for p in ("/command-centre/live", "/command-centre/history", "/db/tables/raw_record", "/sales/geo/2026-12-01",
              "/api-mode/compare", "/ops/latency", "/ingest/batches"):
        portal.clean_path(p, None, app)
    # a write-only path is refused unless it is also the shape of a GET page (e.g. /days/upload looks like
    # /days/{date}); then it is still only ever read with GET, which the reader alone sends
    for p in ["/jobs/daily", "/monthly/2026-11/send", "/staff/sync", "/ai/chat", "/ai/status", "/auth/me", "/days/2026-12-01/excel", "/employees/export",
                       "/payroll/runs/3/payslips/HO1.pdf", "/mail/1/preview", "/db/tables/x/csv"]:
        filled = re.sub(r"\{[^}]+\}", "X1", p)
        try:
            portal.clean_path(filled, None, app)
            raise AssertionError(p)
        except portal.ReadError:
            pass


# ------------------------------------------------------------------ exact answers from the database (query_data)
def _seed_days(engine):
    from datetime import date

    from database.models.daily import DayUpload, EmployeeDay
    with session_scope(engine) as s:
        for d, absent in ((date(2026, 11, 27), 2), (date(2026, 11, 28), 1)):
            up = DayUpload(report_date=d, is_current=True, employees=4, insights="{}", rules="{}", uploaded_by="hr")
            s.add(up)
            s.flush()
            for i in range(4):
                s.add(EmployeeDay(upload_id=up.upload_id, employee_code=f"HO{i:04d}", employee_name=f"P{i}",
                                  category="Head Office", status="ABSENT" if i < absent else "PRESENT",
                                  hod_name="Asha Hod", flags="LATE" if i == 3 else ""))
        old = DayUpload(report_date=date(2026, 11, 28), is_current=False, employees=1, insights="{}", rules="{}", uploaded_by="hr")
        s.add(old)


@pytest.mark.sqlite_only          # SQLite SQL; the PostgreSQL variant is in test_postgres.py
def test_query_data_is_exact_read_only_and_follows_permissions(settings, engine):
    from ai import dataquery as dq
    _seed_days(engine)
    db = settings.database.path
    hr = frozenset({"VIEW_INSIGHTS"})
    out = dq.run(db, """SELECT d.report_date, SUM(e.status='ABSENT') AS absent FROM employee_day e
                        JOIN day_upload d ON d.upload_id = e.upload_id WHERE d.is_current = 1
                        GROUP BY d.report_date ORDER BY d.report_date""", hr)
    assert out.splitlines() == ["2 row(s)", "report_date\tabsent", "2026-11-27\t2", "2026-11-28\t1"]
    for sql in ("SELECT net_pay FROM pocket_salary", "SELECT username, password_hash FROM app_user"):
        dq.run(db, sql, hr)                                                 # full read access, any APISIQ user
    for sql, why in [("DELETE FROM employee_day", "Only one SELECT"),
                     ("SELECT 1; DROP TABLE employee", "Only one statement"),
                     ("SELECT * FROM nope", "SQL error")]:
        try:
            dq.run(db, sql, hr)
            raise AssertionError(sql)
        except dq.QueryError as exc:
            assert why in str(exc), (sql, exc)
    admin = frozenset({"VIEW_INSIGHTS", "ADMIN_USERS", "VIEW_PAYROLL"})
    assert dq.run(db, "SELECT COUNT(*) AS n FROM pocket_salary", admin).splitlines()[-1] == "0"
    dq.run(db, "SELECT pan FROM payroll_employee", admin)                     # no column is held back


@pytest.mark.sqlite_only          # SQLite SQL; the PostgreSQL variant is in test_postgres.py
def test_a_query_answers_through_the_assistant(settings, engine, tmp_path, make_user):
    make_user("hr.one", ["HR"])
    _seed_days(engine)
    net = FakeNet()
    net.groq += [tool_call("query_data", {"sql": "SELECT COUNT(*) AS absent FROM employee_day e JOIN day_upload d "
                                                  "ON d.upload_id=e.upload_id WHERE d.is_current=1 AND d.report_date="
                                                  "'2026-11-28' AND e.status='ABSENT'"}),
                 final("1 person was absent on 28-Nov-2026.")]
    with client_for(settings, engine, tmp_path, net) as c:
        login(c, "hr.one")
        _, events = chat(c, "How many were absent on 28 Nov?")
    steps = [d for e, d in events if e == "activity" and d["status"] == "done"]
    assert steps and steps[0]["label"].startswith("Query SELECT COUNT(*)")
    tool_result = json.loads(net.requests[1].content)["messages"][-1]["content"]
    assert tool_result.splitlines() == ["1 row(s)", "absent", "1"]                 # computed by the database
    assert dict(events)["meta"]["data"] is True


def test_a_short_rate_limit_is_waited_out_and_a_too_large_request_is_shortened(settings, engine, tmp_path, make_user):
    make_user("hr.one", ["HR"])
    net = FakeNet()
    busy = {"error": {"message": "Rate limit reached ... Please try again in 0.05s. Need more tokens?"}}
    big = ("WITH RECURSIVE n(x) AS (SELECT 1 UNION ALL SELECT x + 1 FROM n WHERE x < 150) "
           "SELECT x, 'a long padding value to make the result large' AS pad FROM n")
    net.groq += [tool_call("query_data", {"sql": big}),
                 httpx.Response(429, json=busy),                                 # waited out, same model
                 httpx.Response(413, json={"error": {"message": "Request too large"}}),   # shortened, same model
                 final("Jobs run at 09:30.")]
    with client_for(settings, engine, tmp_path, net) as c:
        login(c, "hr.one")
        _, events = chat(c, "When do the jobs run?")
    labels = [d["label"] for e, d in events if e == "activity"]
    assert any(l.startswith("Groq is busy - waited") for l in labels)
    meta = dict(events)["meta"]
    assert meta["model"] == "openai/gpt-oss-120b" and meta["fallback"] is None     # no model switch was needed
    assert [json.loads(r.content)["model"] for r in net.requests] == ["openai/gpt-oss-120b"] * 4
    last_tool = [m for m in json.loads(net.requests[3].content)["messages"] if m["role"] == "tool"][-1]["content"]
    assert len(last_tool) < 500 and "shortened" in last_tool                     # the 413 retry sent less
