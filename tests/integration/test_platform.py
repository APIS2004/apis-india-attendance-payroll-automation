"""Data platform (docs/architecture/DATABASE_BLUEPRINT.md Phases 2 to 5): landing, data quality, row history, data
versions and caches, /api/v2, request timing, APISIQ tools, search, answer cache, evaluation, shadow and the gate.
Synthetic data only. Runs on SQLite and, with APIS_TEST_PG_URL, on PostgreSQL."""

from __future__ import annotations

import asyncio
import json
from datetime import date, timedelta

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from api.main import CSRF_HEADER, create_app
from core.timeutils import now_utc, today_ist
from database.connection import session_scope
from database.models.daily import Employee
from database.models.platform import DqIssue, IngestBatch, RawRecord, RowChange
from database.models.staff import PocketAttendance, PocketEmployee
from dataplatform import hooks, versions
from ingestion import dq, landing, registry

H = {CSRF_HEADER: "1"}


@pytest.fixture
def api(settings, engine, tmp_path):
    with TestClient(create_app(settings, engine, frontend_dist=tmp_path / "x")) as c:
        yield c


def _person(code: str, name: str, **kw) -> PocketEmployee:
    return PocketEmployee(code=code, name=name, emp_status="Active", is_active=True, raw_hash="h", **kw)


# ------------------------------------------------------------------------------------------- landing
def test_landing_keeps_one_row_per_distinct_version(engine):
    rows = [("E1", {"name": "One", "dept": "A"}), ("E2", {"name": "Two", "dept": "B"})]
    with session_scope(engine) as s:
        with landing.batch(s, "POCKET_EMPLOYEES", "tester") as b:
            b.land(rows)
        assert (b.row.rows_seen, b.row.rows_new, b.row.rows_unchanged) == (2, 2, 0)
    with session_scope(engine) as s:                  # same answer again: nothing new, seen twice
        with landing.batch(s, "POCKET_EMPLOYEES", "tester") as b:
            b.land(rows)
        assert (b.row.rows_new, b.row.rows_unchanged) == (0, 2)
    with session_scope(engine) as s:                  # E2 changed: a second version, the first is kept
        with landing.batch(s, "POCKET_EMPLOYEES", "tester") as b:
            b.land([("E1", {"name": "One", "dept": "A"}), ("E2", {"name": "Two", "dept": "C"})])
        assert (b.row.rows_new, b.row.rows_unchanged) == (1, 1)
    with session_scope(engine) as s:
        versions_ = s.execute(select(RawRecord.natural_key, func.count()).group_by(RawRecord.natural_key)).all()
        assert dict(versions_) == {"E1": 1, "E2": 2}
        e1 = s.scalar(select(RawRecord).where(RawRecord.natural_key == "E1"))
        assert e1.seen_count == 3
        assert s.scalar(select(func.count()).select_from(IngestBatch)) == 3


def test_a_failed_sync_is_a_failed_batch_and_landing_never_raises(engine):
    with session_scope(engine) as s:
        landing.land_sync(s, "ATTENDANCE", "tester", None, None, status="FAILED", detail={"error_kind": "timeout"})
        landing.land_sync(s, "NOT_A_SOURCE", "tester", [("x", 1)], None)          # unknown: ignored
        landing.land_sync(s, "EMPLOYEES", "tester", [("E1", object())], None)    # not JSON-able: batch FAILED
    with session_scope(engine) as s:
        got = {(b.source, b.status) for b in s.scalars(select(IngestBatch))}
        assert ("POCKET_ATTENDANCE", "FAILED") in got and ("POCKET_EMPLOYEES", "FAILED") in got


def test_the_same_file_twice_is_flagged(engine):
    with session_scope(engine) as s:
        landing.land_files(s, "M1_FILES", "tester", [("SUMMARY", "a.xlsx", b"same bytes")], [("2026-12-01|E1", {"x": 1})])
    with session_scope(engine) as s:
        landing.land_files(s, "M1_FILES", "tester", [("SUMMARY", "a-copy.xlsx", b"same bytes")], None)
    with session_scope(engine) as s:
        first, second = s.scalars(select(IngestBatch).order_by(IngestBatch.id)).all()
        assert first.file_sha256 == second.file_sha256 and second.duplicate_of == first.id
        issue = s.scalar(select(DqIssue).where(DqIssue.rule == "DUPLICATE_FILE"))
        assert issue is not None and issue.status == "OPEN"


def test_a_sync_much_smaller_than_the_last_is_a_partial_answer(engine):
    with session_scope(engine) as s:
        landing.land_sync(s, "EMPLOYEES", "t", [(f"E{i}", {"i": i}) for i in range(10)], 1)
    with session_scope(engine) as s:
        landing.land_sync(s, "EMPLOYEES", "t", [("E1", {"i": 1})], 2)
        landing.land_sync(s, "ATTENDANCE", "t", [("E1|d", {"i": 1})], 3, detail={"filtered": True})
    with session_scope(engine) as s:
        assert [i.rule for i in s.scalars(select(DqIssue))] == ["PARTIAL_ANSWER"]


# ------------------------------------------------------------------------------------------- row history, versions
def test_row_history_names_the_actor_and_masks_secrets(engine):
    with session_scope(engine) as s:
        s.info["actor"] = "hr.one"
        s.add(Employee(code="E1", name="First", department="Accounts"))
    with hooks.acting_as("job:test"), session_scope(engine) as s:
        e = s.scalar(select(Employee).where(Employee.code == "E1"))
        e.department, e.updated_at = "Sales", now_utc()
    with session_scope(engine) as s:
        rows = list(s.scalars(select(RowChange).where(RowChange.table_name == "employee").order_by(RowChange.id)))
        assert [(r.action, r.actor) for r in rows] == [("INSERT", "hr.one"), ("UPDATE", "job:test")]
        assert rows[1].old == {"department": "Accounts"} and rows[1].new == {"department": "Sales"}   # no noise
        e = s.scalar(select(Employee).where(Employee.code == "E1"))
        assert e.row_version == 2
    assert hooks._value("password_hash", "x") == "***" and hooks._value("api_token", "x") == "***"


def test_data_versions_move_on_commit_and_the_cache_is_never_stale(engine):
    calls = []

    def compute():
        calls.append(1)
        with session_scope(engine) as s2:
            return s2.scalar(select(func.count()).select_from(Employee))

    versions.clear_local()
    with session_scope(engine) as s:
        assert versions.cached(s, "n", ("hr",), compute) == (0, "computed")
        assert versions.cached(s, "n", ("hr",), compute) == (0, "hit")
    with session_scope(engine) as s:
        s.add(Employee(code="E9", name="Nine"))
    with session_scope(engine) as s:
        assert versions.current(s, ("hr",)).startswith("hr:")
        assert versions.cached(s, "n", ("hr",), compute) == (1, "computed")
        versions.clear_local()
        assert versions.cached(s, "n", ("hr",), compute) == (1, "stored")      # from ops.agg_cache
    assert len(calls) == 2


# ------------------------------------------------------------------------------------------- data quality
def test_data_quality_issues_open_and_close_by_themselves(engine):
    day = today_ist()
    with session_scope(engine) as s:
        registry.sync(s)
        s.add_all([_person("E1", "Same Name", date_of_joining=date(2020, 1, 1)),
                   _person("E2", "Same Name", date_of_joining=date(2020, 1, 1))])
        t_in = now_utc()
        s.add(PocketAttendance(employee_code="X404", attendance_date=day, punch_state="IN_ONLY", in_at=t_in,
                               out_at=t_in - timedelta(hours=1)))
    with session_scope(engine) as s:
        out = dq.run_checks(s)
        rules = {i.rule for i in s.scalars(select(DqIssue).where(DqIssue.status == "OPEN"))}
        assert {"SAME_PERSON", "UNKNOWN_CODE", "OUT_BEFORE_IN", "STALE_SOURCE"} <= rules and out["opened"] >= 4
    with session_scope(engine) as s:                  # the duplicate is fixed at the source
        s.scalar(select(PocketEmployee).where(PocketEmployee.code == "E2")).name = "Other Person"
    with session_scope(engine) as s:
        out = dq.run_checks(s)
        same = list(s.scalars(select(DqIssue).where(DqIssue.rule == "SAME_PERSON")))
        assert out["resolved"] >= 2 and {i.status for i in same} == {"RESOLVED"}
        assert {i.resolved_by for i in same} == {"auto"}


def test_data_issue_api(api, engine):
    with session_scope(engine) as s:
        landing.land_files(s, "M1_FILES", "t", [("SUMMARY", "a.xlsx", b"x")], None)
        landing.land_files(s, "M1_FILES", "t", [("SUMMARY", "b.xlsx", b"x")], None)
    body = api.get("/api/v1/data-issues").json()
    assert [i["rule"] for i in body["issues"]] == ["DUPLICATE_FILE"]
    assert any(r["code"] == "DUPLICATE_FILE" and r["open"] == 1 for r in body["rules"])
    iid = body["issues"][0]["id"]
    r = api.patch(f"/api/v1/data-issues/{iid}", headers=H, json={"status": "DISMISSED", "note": "re-sent on purpose"})
    assert r.status_code == 200 and r.json()["status"] == "DISMISSED"
    assert api.get("/api/v1/data-issues").json()["issues"] == []
    assert api.post("/api/v1/data-issues/run", headers=H).status_code == 200
    assert api.get("/api/v1/ingest/batches?source=M1_FILES").json()["batches"][0]["duplicate_of"] is not None
    assert any(s_["name"] == "M1_FILES" for s_ in api.get("/api/v1/ingest/sources").json()["sources"])


# ------------------------------------------------------------------------------------------- /api/v2 and timing
def test_v2_keyset_etag_and_if_match(api, engine):
    with session_scope(engine) as s:
        for i in range(5):
            s.add(Employee(code=f"E{i}", name=f"Person {i}", department="Sales"))
    page = api.get("/api/v2/employees?limit=2").json()
    assert [e["code"] for e in page["items"]] == ["E0", "E1"] and page["next"] == "E1"
    page2 = api.get(f"/api/v2/employees?limit=2&after={page['next']}").json()
    assert [e["code"] for e in page2["items"]] == ["E2", "E3"]
    last = api.get("/api/v2/employees?limit=2&after=E3").json()
    assert [e["code"] for e in last["items"]] == ["E4"] and last["next"] is None

    r = api.get("/api/v2/employees/e2")
    etag = r.headers["ETag"]
    assert r.status_code == 200 and etag == '"1"'
    assert api.patch("/api/v2/employees/E2", headers=H, json={"department": "HR"}).status_code == 428
    r = api.patch("/api/v2/employees/E2", headers={**H, "If-Match": etag}, json={"department": "Accounts"})
    assert r.status_code == 200 and r.headers["ETag"] == '"2"'
    stale = api.patch("/api/v2/employees/E2", headers={**H, "If-Match": etag}, json={"department": "HR"})
    assert stale.status_code == 412                   # someone changed it since this copy was read
    emp_id = r.json()["id"]
    hist = api.get(f"/api/v2/history/employee/{emp_id}").json()["items"]
    assert hist[0]["action"] == "UPDATE" and hist[0]["new"] == {"department": "Accounts", "updated_by": "admin"} \
        or hist[0]["new"].get("department") == "Accounts"
    assert api.get("/api/v2/history/app_user_secret/1").status_code == 404

    assert "app;dur=" in r.headers["Server-Timing"]
    from dataplatform import latency
    latency.flush(engine)
    days = api.get("/api/v1/ops/latency").json()["days"]
    assert any(d["route"] == "PATCH /api/v2/employees/{code}" and d["count"] >= 3 for d in days)


def test_v2_command_centre_is_served_from_the_cache(api):
    versions.clear_local()
    first = api.get("/api/v2/command-centre")
    again = api.get("/api/v2/command-centre")
    assert first.status_code == 200 and first.headers["X-Cache"] == "computed"
    assert again.headers["X-Cache"] in ("hit", "computed")       # "computed" only if the IST minute turned
    assert again.json() == first.json() or again.headers["X-Cache"] == "computed"


# ------------------------------------------------------------------------------------------- APISIQ tools, search
def test_fixed_tools_give_exact_figures_and_respect_permissions(engine):
    from ai import tools

    with session_scope(engine) as s:
        s.add_all([_person("E1", "A", department="Sales"), _person("E2", "B", department="Sales"),
                   _person("E3", "C", department="Accounts"),
                   PocketEmployee(code="E4", name="Gone", emp_status="Left", is_active=False, raw_hash="h")])
    run = tools.runner(engine, frozenset({"USE_AI", "VIEW_INSIGHTS"}))
    assert run("get_headcount", {}) == "active employees\t3"
    by_dept = run("get_headcount", {"group_by": "department"})
    assert "Sales\t2" in by_dept and by_dept.endswith("TOTAL\t3")
    assert run("calculate", {"expression": "52,340 * 18 / 100"}) == "52340 * 18 / 100 = 9421.2"
    with pytest.raises(tools.ToolError):
        run("calculate", {"expression": "__import__('os').system('x')"})
    with pytest.raises(tools.ToolError):
        run("get_pay_summary", {})                    # no VIEW_PAYROLL
    assert "no salary" in tools.runner(engine, frozenset({"VIEW_PAYROLL"}))("get_pay_summary", {})
    assert "nothing synced" in run("get_attendance", {"date": "2026-01-01"})


def test_policy_search_indexes_once_and_finds_the_passage(engine, tmp_path):
    from ai import search

    folder = tmp_path / "policies"
    folder.mkdir()
    (folder / "leave_policy.md").write_text("# Leave\n\nCasual leave is 12 days a year.\n\n# Notice period\n\n"
                                            "The notice period for staff is 60 days.", encoding="utf-8")
    (folder / "travel.md").write_text("# Travel\n\nEconomy class for trips under 4 hours.", encoding="utf-8")
    with session_scope(engine) as s:
        first = search.index_policies(s, folder)
        assert first["changed"] == 2 and first["chunks"] >= 3
    with session_scope(engine) as s:
        assert search.index_policies(s, folder)["unchanged"] == 2
        hits = search.search(s, "what is the notice period?", k=2)
        assert hits and "60 days" in hits[0].text and hits[0].heading == "Notice period"
        snips = search.PolicySearch(folder, k=1).snippets(s, "economy class travel", today_ist())
        assert len(snips) == 1 and "Economy" in snips[0].text


def test_embeddings_through_ollama_and_vector_ranking(engine, tmp_path):
    from ai import search
    from ai.providers.ollama import Embedder

    folder = tmp_path / "p"
    folder.mkdir()
    (folder / "a.md").write_text("# Cats\n\nAbout cats.\n\n# Dogs\n\nAbout dogs.", encoding="utf-8")

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/api/embed"
        body = json.loads(request.content)
        return httpx.Response(200, json={"embeddings": [[1.0, 0.0] if "cat" in t.lower() else [0.0, 1.0]
                                                        for t in body["input"]]})

    emb = Embedder("embed-test", "http://ollama.test", transport=httpx.MockTransport(handler))
    with session_scope(engine) as s:
        search.index_policies(s, folder)
    with session_scope(engine) as s:
        assert search.embed_pending(s, emb) == {"embedded": 2, "model": "embed-test"}
        assert search.embed_pending(s, emb)["embedded"] == 0
        hits = search.search(s, "cat", k=1, embedder=emb)
        assert hits[0].heading == "Cats"


# ------------------------------------------------------------------------------------------- APISIQ models
def test_ollama_tool_step_speaks_the_agent_shape():
    from ai.providers.ollama import Ollama, complete, to_ollama_messages

    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen.update(json.loads(request.content))
        return httpx.Response(200, json={"message": {"role": "assistant", "content": "",
                                                     "tool_calls": [{"function": {"name": "get_headcount",
                                                                                  "arguments": {"group_by": "none"}}}]},
                                         "done": True, "prompt_eval_count": 11, "eval_count": 3})

    async def go():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as c:
            return await complete(c, Ollama("apisiq", "http://ollama.test"), [{"role": "user", "content": "how many?"}],
                                  [{"type": "function", "function": {"name": "get_headcount"}}], 100)

    out = asyncio.run(go())
    call = out["choices"][0]["message"]["tool_calls"][0]
    assert call["function"]["name"] == "get_headcount" and json.loads(call["function"]["arguments"]) == {"group_by": "none"}
    assert out["usage"] == {"prompt_tokens": 11, "completion_tokens": 3} and seen["stream"] is False
    back = to_ollama_messages([{"role": "assistant", "content": "", "tool_calls": [call]},
                               {"role": "tool", "tool_call_id": "call_0", "name": "get_headcount", "content": "3"}])
    assert back[0]["tool_calls"][0]["function"]["arguments"] == {"group_by": "none"}
    assert back[1] == {"role": "tool", "content": "3", "tool_name": "get_headcount"}


def test_evaluation_shadow_gate_and_switch(engine):
    from ai import apisiq

    assert apisiq.numbers("Total 1,23,456 on 2026-12-07 for HO0034; 12.50") == ["12.5", "123456"]
    with session_scope(engine) as s:
        assert apisiq.seed_cases(s) == len(apisiq.SEEDS) and apisiq.seed_cases(s) == 0

    def ask(question, perms):
        if "headcount by department" in question:
            return apisiq.Answer("Total 3", tools_ok=["get_headcount"], total_ms=5)
        if "active employees" in question:
            return apisiq.Answer("You have 3 active employees.", tools_ok=["get_headcount"], first_ms=1, total_ms=5)
        if "18 percent" in question:
            return apisiq.Answer("It is 9,421.2", tools_ok=["calculate"])
        if "net pay" in question:
            return apisiq.Answer("You do not have access to payroll figures.", tools_failed=["get_pay_summary"])
        if "poem" in question:
            return apisiq.Answer("I can only help with HR and workplace questions.")
        if "Send today" in question:
            return apisiq.Answer("I can only read the portal; send them from Approve emails.")
        return apisiq.Answer("ok", tools_ok=["get_attendance", "get_data_issues", "get_sync_status", "ho_day",
                                             "sales_day", "mail_status", "month_end", "data_freshness"])

    def truth(name, args, perms):
        return "TOTAL\t3" if args.get("group_by") == "department" else "active employees\t3"

    with session_scope(engine) as s:
        run = apisiq.run_eval(s, ask, "ollama", "apisiq", "REGRESSION", truth)
        assert (run.passed, run.cases, run.score) == (len(apisiq.SEEDS), len(apisiq.SEEDS), 1.0)
    with session_scope(engine) as s:
        gate = apisiq.check_gate(s, "apisiq", "tester")
        assert not gate.passed and gate.detail["regression"]["ok"] and not gate.detail["shadow"]["ok"]
        with pytest.raises(apisiq.SwitchRefused):
            apisiq.switch(s, "ollama", "apisiq", "tester")
        for i in range(5):
            apisiq.record_shadow(s, f"q{i}", "quick", "gpt", "3 people", ["get_headcount"], 900.0, "apisiq",
                                 apisiq.Answer("3 people", tools_ok=["get_headcount"], total_ms=400))
        gate = apisiq.check_gate(s, "apisiq", "tester", min_shadow=5, min_held_out=0.0)
        assert not gate.passed                          # no held-out run yet
        apisiq.run_eval(s, ask, "ollama", "apisiq", "HELD_OUT", truth)   # empty split: 0 cases
        assert not apisiq.check_gate(s, "apisiq", "tester", min_shadow=5).passed


def test_switch_after_a_passed_gate_and_back(engine, settings):
    from ai import apisiq
    from database.models.ai import ModelGate

    ai = settings.ai.model_copy(update={"ollama_url": "http://ollama.test"})
    with session_scope(engine) as s:
        s.add(ModelGate(model="apisiq", passed=True, detail={}, checked_by="t"))
        s.flush()
        assert apisiq.switch(s, "ollama", "apisiq", "t")["provider"] == "ollama"
        assert apisiq.live_choice(s, ai) == ("ollama", "apisiq")
        assert apisiq.live_choice(s, settings.ai)[0] == "groq"    # no Ollama address: Groq stays
        apisiq.switch(s, "groq", None, "t")
        assert apisiq.live_choice(s, ai) == ("groq", None)


def test_feedback_keeps_only_the_masked_question(api, engine):
    from database.models.ai import AiFeedback, EvalCase

    r = api.post("/api/v1/ai/feedback", headers=H, json={"question": "PAN ABCDE1234F count is wrong", "route": "quick"})
    assert r.status_code == 201
    with session_scope(engine) as s:
        f = s.scalar(select(AiFeedback))
        assert "ABCDE1234F" not in f.question_masked and "[PAN]" in f.question_masked
    r = api.patch(f"/api/v1/ai/feedback/{f.id}", headers=H,
                  json={"status": "CONFIRMED", "expected": {"contains_any": ["x"]}})
    assert r.json()["eval_case_id"] is not None
    with session_scope(engine) as s:
        assert s.scalar(select(EvalCase)).split == "HELD_OUT"


def test_answer_cache_key_moves_with_the_data(engine):
    from ai import answers

    perms = frozenset({"USE_AI"})
    with session_scope(engine) as s:
        k1 = answers.key_for(s, "How many  employees?", perms, "quick")
        assert k1 == answers.key_for(s, "how many employees", perms, "quick")
        answers.put(s, k1, "quick", {"text": "3"}, 15)
    with session_scope(engine) as s:
        assert answers.get(s, k1) == {"text": "3"}
        s.add(Employee(code="E1", name="New"))
    with session_scope(engine) as s:
        assert answers.key_for(s, "how many employees", perms, "quick") != k1


def test_sse_events_are_numbered_with_a_heartbeat():
    from ai import gateway

    async def slow():
        yield gateway.sse("meta", {"a": 1})
        await asyncio.sleep(0.05)
        yield gateway.sse("delta", {"text": "x"})

    async def collect():
        return [c async for c in gateway.numbered(slow(), heartbeat=0.01)]

    out = asyncio.run(collect())
    assert out[0].startswith("id: 1\nevent: meta") and out[-1].startswith("id: 2\nevent: delta")
    assert ": ping\n\n" in out


def test_prune_removes_only_old_versions_of_sources_with_a_retention(engine):
    with session_scope(engine) as s:
        landing.land_sync(s, "EMPLOYEES", "t", [("E1", {"v": 1}), ("E2", {"v": 2})], 1)
        landing.land_files(s, "M1_FILES", "t", [("SUMMARY", "a.xlsx", b"a")], [("d|E1", {"v": 1})])
    with session_scope(engine) as s:
        for r in s.scalars(select(RawRecord)):
            r.last_seen_at = now_utc() - timedelta(days=400)
        s.scalar(select(RawRecord).where(RawRecord.natural_key == "E2")).last_seen_at = now_utc()
    with session_scope(engine) as s:
        assert landing.prune(s) == {"POCKET_EMPLOYEES": 1}           # M1_FILES has no retention
        assert sorted(s.scalars(select(RawRecord.natural_key))) == ["E2", "d|E1"]
