"""APISIQ across all modules: the generated catalogue, the module lookups (with source and as-of), read-only
guarantees, the figure check (grounding) and who may use it. All people and codes here are synthetic."""

from __future__ import annotations

import json
from datetime import date, datetime, timezone

import pytest
from sqlalchemy import func, select

from ai import catalog, grounding, portal
from ai import tools as fixed_tools
from database.connection import session_scope
from tests.integration.test_ai_assistant import FakeNet, H, audit_rows, login, make_client, parse
from tests.integration.test_ai_portal import final, tool_call

HR = frozenset({"VIEW_INSIGHTS", "UPLOAD_AND_SEND", "MANAGE_EMPLOYEES", "USE_AI"})
ADMIN = HR | {"MANAGE_SETTINGS", "ADMIN_USERS", "VIEW_PAYROLL"}


def seed(engine) -> None:
    from database.models.daily import DayUpload, Employee, EmployeeDay, JobRun, MailItem, MonthlySummary
    from database.models.sales import SalesDayUpload, SalesEmployee, SalesEmployeeDay, SalesMailItem
    from database.models.staff import PocketEmployee, PocketReportingLine, PocketSyncRun

    with session_scope(engine) as s:
        s.add_all([
            PocketEmployee(code="TST001", name="Test Person A", category="Head Office", department="Finance",
                           designation="Analyst", location="Delhi", emp_status="Live", is_active=True, raw_hash="x"),
            PocketEmployee(code="TST002", name="Test Person B", category="Plant", department="Stores",
                           emp_status="Live", is_active=True, raw_hash="y"),
            PocketEmployee(code="FS001", name="Field Person C", category="Sales", department="Sales",
                           emp_status="Live", is_active=True, raw_hash="z"),
            PocketReportingLine(employee_code="TST001", manager_raw="M", manager_code="TST009", manager_name="Test Manager"),
            Employee(code="TST001", name="Test Person A", department="Finance", hod_name="Test Hod One",
                     hod_email="hod.one@example.com", team_lead_email="lead@example.com", status="ACTIVE"),
            Employee(code="TST002", name="Test Person B", department="Stores", hod_name="Test Hod One",
                     hod_email="hod.one@example.com", status="ACTIVE"),
            SalesEmployee(code="FS001", name="Field Person C", designation="SO", zone="North", manager_name="Test Asm",
                          status="ACTIVE"),
            PocketSyncRun(sync_type="ATTENDANCE", status="SUCCESS", triggered_by="test",
                          started_at=datetime(2026, 12, 1, 4, 0, tzinfo=timezone.utc),
                          finished_at=datetime(2026, 12, 1, 4, 5, tzinfo=timezone.utc)),
            MonthlySummary(month="2026-11", days=25, employees=2, attendance_pct="92.5", summary="{}",
                           status="GENERATED", generated_by="test"),
            JobRun(job="MONTHLY", target="2026-11", trigger="MANUAL", status="SUCCESS", started_by="test"),
        ])
        old = DayUpload(report_date=date(2026, 12, 1), is_current=False, employees=1, insights="{}", rules="{}",
                        uploaded_by="test")
        up = DayUpload(report_date=date(2026, 12, 1), is_current=True, employees=3, insights="{}", rules="{}",
                       uploaded_by="test")
        s.add_all([old, up])
        s.flush()
        s.add(EmployeeDay(upload_id=old.upload_id, employee_code="TST001", employee_name="Test Person A",
                          category="Head Office", status="ABSENT"))                                       # superseded version: never counted
        for code, name, st, flags, hod in (("TST001", "Test Person A", "PRESENT", "LATE", "Test Hod One"),
                                           ("TST002", "Test Person B", "ABSENT", "", "Test Hod One"),
                                           ("TST003", "Test Person D", "LEAVE", "", "Test Hod Two")):
            s.add(EmployeeDay(upload_id=up.upload_id, employee_code=code, employee_name=name, category="Head Office",
                              department="Finance", hod_name=hod, status=st, flags=flags, in_time="09:47",
                              late_minutes=17 if flags else 0))
        s.add_all([
            MailItem(upload_id=up.upload_id, report_date=date(2026, 12, 1), recipient_key="hod.one@example.com",
                     recipient_name="Test Hod One", role="HOD", subject="s", content="{}", counts="{}", status="SENT"),
            MailItem(upload_id=up.upload_id, report_date=date(2026, 12, 1), recipient_key="HR",
                     recipient_name="HR", role="HR", subject="s", content="{}", counts="{}", status="PENDING"),
        ])
        su = SalesDayUpload(report_date=date(2026, 12, 1), is_current=True, people=2, summary="{}", uploaded_by="test")
        s.add(su)
        s.flush()
        s.add_all([
            SalesEmployeeDay(upload_id=su.upload_id, code="FS001", name="Field Person C", zone="North",
                             manager_name="Test Asm", status="PRESENT", calls=14, productive_calls=9,
                             order_value=12500.5, market_minutes=380, km=42.0),
            SalesEmployeeDay(upload_id=su.upload_id, code="FS002", name="Field Person E", zone="North",
                             manager_name="Test Asm", status="ABSENT", calls=0, productive_calls=0, order_value=0),
            SalesMailItem(upload_id=su.upload_id, report_date=date(2026, 12, 1), recipient_key="m@example.com",
                          recipient_name="Test Asm", role="MANAGER", subject="s", content="{}", status="HELD"),
        ])


# --------------------------------------------------------------------------------------------- catalogue
def test_every_table_and_every_column_is_readable():
    """Full read access (08-Dec-2026): every model table and column, for every APISIQ user."""
    tables = catalog._tables()
    assert catalog.readable(HR) == catalog.readable(ADMIN) == set(tables)
    assert not catalog.NEVER and not catalog.DENY_COLUMNS
    assert "password_hash" in catalog.describe(["app_user"], HR)
    assert "payload" in catalog.describe(["raw_record"], HR)
    assert "may not read" not in catalog.describe(["payroll_line", "app_setting"], HR)


def test_the_index_lists_every_table_for_every_user():
    hr = catalog.index_text("sqlite", HR)
    admin = catalog.index_text("postgresql", ADMIN)
    assert admin.startswith(catalog.POSTGRES_HEADER)
    for name in ("employee_day(", "pocket_salary(", "app_user(", "app_setting(", "raw_record(", "row_change(", "outbox("):
        assert name in hr and name in admin, name
    grouped = {n for names in catalog.AREA.values() for n in names}
    assert set(catalog._tables()) <= grouped | {line.split("(")[0].strip() for line in hr.splitlines() if "(" in line}


@pytest.mark.sqlite_only
def test_describe_tables_reads_status_values_live(settings, engine):
    from ai import dataquery

    seed(engine)
    describe = dataquery.describer(settings, engine, HR)
    text = describe(["sales_employee_day", "mail_item"])
    assert "status text [PRESENT LATE HALF_DAY LEAVE WEEK_OFF ABSENT]" in text
    assert "zone text [values: North]" in text                       # read from the database, not hard-coded
    assert "photo_url" in text and "\n  content " in text.split("mail_item", 1)[1]     # nothing held back


@pytest.mark.sqlite_only
def test_query_data_reads_every_table_but_never_writes(settings, engine):
    from ai import dataquery as dq

    seed(engine)
    db = settings.database.path
    assert dq.run(db, "SELECT COUNT(*) AS n FROM dq_rule", HR).splitlines()[0] == "1 row(s)"
    assert dq.run(db, "SELECT status, COUNT(*) FROM sales_mail_item GROUP BY status", HR).splitlines()[-1] == "HELD\t1"
    for sql in ("SELECT payload FROM raw_record", "SELECT old FROM row_change", "SELECT stored_path FROM day_upload",
                "SELECT photo_url FROM sales_employee_day", "SELECT key FROM answer_cache",
                "SELECT value FROM app_setting", "SELECT * FROM user_department_access",
                "SELECT username, password_hash FROM app_user"):
        dq.run(db, sql, HR)                                             # full read access: all of these run
    for sql in ("INSERT INTO company(code, name) VALUES ('X', 'X')", "UPDATE employee SET name = 'x'",
                "PRAGMA table_info(employee)", "ATTACH DATABASE 'x.db' AS x", "SELECT * FROM sqlite_master"):
        with pytest.raises(dq.QueryError):
            dq.run(db, sql, ADMIN)
    with pytest.raises(dq.QueryError):                                  # a write hidden in a CTE
        dq.run(db, "WITH x AS (DELETE FROM employee_day RETURNING 1) SELECT * FROM x", ADMIN)


# --------------------------------------------------------------------------------------------- module lookups
def test_module_lookups_give_exact_figures_with_source_and_as_of(engine):
    seed(engine)
    call = fixed_tools.runner(engine, HR)

    ho = call("ho_day", {})
    assert "date\t2026-12-01\npeople\t3\nat_work\t1\nabsent\t1\nlate\t1\n" in ho     # superseded upload ignored
    assert ho.rstrip().endswith("as_of\t2026-12-01") and "source\tHead Office daily report" in ho
    by_hod = call("ho_day", {"group_by": "hod", "list_status": "ABSENT"})
    assert "Test Hod One\t2\t1\t1\t1\t0" in by_hod and "ABSENT: 1 people\n" in by_hod and "TST002" in by_hod
    assert "LATE: 1 people" in call("ho_day", {"list_status": "LATE"})
    assert call("ho_day", {"date": "2026-11-30"}).startswith("no processed Head Office day for 2026-11-30")

    sales = call("sales_day", {"group_by": "zone"})
    assert "people\t2\ncalls\t14\nproductive_calls\t9\norder_value\t12500.5" in sales and "as_of\t2026-12-01" in sales
    assert "North\t2\t14\t9\t12500.5\t380\t42.0" in sales                        # averages skip the empty values

    mail = call("mail_status", {})
    assert "Head Office 2026-12-01" in mail and "PENDING\t1" in mail and "SENT\t1" in mail
    assert "not sent (1)" in mail and "Field Sales 2026-12-01" in mail and "HELD\t1" in mail
    assert "module\twaiting\toldest_day\nHead Office\t1\t2026-12-01\nField Sales\t0\t-\n" in mail   # Command Centre count

    month = call("month_end", {"month": "2026-11"})
    assert "2026-11\t25\t2\t92.5\tGENERATED" in month and "2026-11\tSUCCESS\tMANUAL" in month


    found = call("find_employee", {"query": "person"})
    assert "TST001\tTest Person A\tPocket HRMS+HO routing" in found and "FS001\tField Person C\tPocket HRMS+Field Sales" in found
    assert "nobody matches" in call("find_employee", {"query": "zzz"})

    profile = call("employee_profile", {"code": "tst001", "month": "2026-12"})
    assert "Pocket HRMS: name Test Person A; category Head Office; department Finance" in profile
    assert "reporting manager: Test Manager (TST009)" in profile and "HOD Test Hod One" in profile
    assert "latest HO day 2026-12-01: PRESENT" in profile and "HO days in 2026-12: PRESENT 1" in profile
    assert "latest Field Sales day 2026-12-01: PRESENT" in call("employee_profile", {"code": "FS001", "month": "2026-12"})

    assert "hod.one@example.com\t2" in call("routing", {"hod": "hod one"})
    assert "not in the HO routing master" in call("routing", {"code": "FS001"})

    fresh = call("data_freshness", {})
    assert "Head Office daily report\tlatest processed day\t2026-12-01" in fresh
    assert "Pocket HRMS ATTENDANCE\tlast successful sync (UTC)\t2026-12-01T04:05" in fresh

    with pytest.raises(fixed_tools.ToolError):
        call("ho_day", {"list_status": "ABSENT' OR 1=1 --"})


def test_sales_day_gives_the_apps_own_attendance_figure(engine):
    """Live test 09-Dec-2026: on a Sunday (most people on week off) the model divided PRESENT by everyone and said
    4.07% where the app says 96.9%. The lookup now hands over the app's figure with what it leaves out."""
    from database.models.sales import SalesDayUpload, SalesEmployeeDay

    with session_scope(engine) as s:
        su = SalesDayUpload(report_date=date(2026, 12, 6), is_current=True, people=3, uploaded_by="test",
                            summary=json.dumps({"attendance_pct": 96.9, "expected": 32, "marked": 31, "off_day": "Sunday"}))
        s.add(su)
        s.flush()
        for i, st in enumerate(("PRESENT", "WEEK_OFF", "WEEK_OFF")):
            s.add(SalesEmployeeDay(upload_id=su.upload_id, code=f"FS10{i}", name=f"Field Person {i}", status=st))
    out = fixed_tools.runner(engine, HR)("sales_day", {})
    assert "date\t2026-12-06\nattendance_pct\t96.9\t" in out and "expected\t32\nmarked\t31\n" in out
    assert "off_day\tSunday" in out


def test_mail_status_counts_waiting_emails_from_every_day(engine):
    """Live test 09-Dec-2026: APISIQ said none were waiting (latest day only); the Command Centre said 68."""
    from database.models.daily import DayUpload, MailItem

    seed(engine)
    with session_scope(engine) as s:
        up = DayUpload(report_date=date(2026, 12, 3), is_current=True, employees=1, insights="{}", rules="{}",
                       uploaded_by="test")
        s.add(up)
        s.flush()
        s.add_all([MailItem(upload_id=up.upload_id, report_date=date(2026, 12, 3), recipient_key="hod.one@example.com",
                            recipient_name="Test Hod One", role="HOD", subject="s", content="{}", counts="{}", status="SENT"),
                   MailItem(upload_id=up.upload_id, report_date=date(2026, 12, 3), recipient_key="MONTHLY:2026-11",
                            recipient_name="HR", role="HR", subject="s", content="{}", counts="{}", status="PENDING")])
    mail = fixed_tools.runner(engine, HR)("mail_status", {"module": "ho"})
    assert "Head Office\t1\t2026-12-01" in mail                          # the older day's mail, month-end apart
    assert "Head Office 2026-12-03" in mail                              # the latest day still listed by status


def test_page_times_in_utc_reach_the_model_in_ist():
    """Live test 09-Dec-2026: a sync at 13:45 IST was given as "08:15 IST" because pages send UTC."""
    body = {"synced": {"attendance": "2026-12-09T08:15:38.791629+00:00", "z": "2026-12-09T20:00:00Z"},
            "today": "2026-12-09", "median_in": "09:21", "note": "2026-12-09T08:15:38+05:30"}
    out = json.loads(portal.compact(body))
    assert out["synced"] == {"attendance": "2026-12-09 13:45 IST", "z": "2026-12-10 01:30 IST"}
    assert out["today"] == "2026-12-09" and out["median_in"] == "09:21"
    assert out["note"] == "2026-12-09T08:15:38+05:30"                    # already local: left as it is


def test_lookups_cannot_change_data(engine, monkeypatch):
    """Every tool runs in a session that is rolled back (READ ONLY on PostgreSQL): even a tool that tried to write
    would leave nothing behind."""
    from database.models.platform import Company

    seed(engine)
    call = fixed_tools.runner(engine, ADMIN)
    for name in sorted(fixed_tools.NAMES - {"calculate"}):
        call(name, {"query": "test", "code": "TST001", "hod": "hod"} if name in ("find_employee", "employee_profile",
                                                                              "routing") else {})

    def sneaky(s, perms, args):
        s.add(Company(code="ZZ", name="should not persist"))
        s.flush()
        return "ok"

    monkeypatch.setitem(fixed_tools.TOOLS, "find_employee", sneaky)
    if engine.dialect.name == "postgresql":                 # READ ONLY transaction: the write is refused outright
        from sqlalchemy.exc import DBAPIError
        with pytest.raises(DBAPIError, match="read-only transaction"):
            call("find_employee", {})
    else:                                                    # SQLite: the write is rolled back afterwards
        assert call("find_employee", {}) == "ok"
    with session_scope(engine) as s:
        assert s.scalar(select(func.count()).select_from(Company).where(Company.code == "ZZ")) == 0


# --------------------------------------------------------------------------------------------- read-only surface
def test_no_tool_can_write_run_a_job_or_send_email():
    from ai.agent import _FIXED_LABELS
    from ai.catalog import DESCRIBE_TOOL
    from ai.dataquery import QUERY_TOOL

    offered = [t["function"]["name"] for t in fixed_tools.TOOL_SPECS + portal.TOOLS + [QUERY_TOOL, DESCRIBE_TOOL]]
    assert "propose_action" not in offered and not hasattr(portal, "ACTIONS") and not hasattr(portal, "action_card")
    verbs = {name.split("_")[0] for name in offered}
    assert verbs <= {"get", "find", "employee", "ho", "sales", "mail", "month", "routing", "data", "calculate",
                     "read", "query", "describe"}, verbs                       # lookups only: no send / sync / run
    assert set(fixed_tools.NAMES) <= set(_FIXED_LABELS)


def test_the_portal_allow_list_only_names_real_read_routes(settings, engine, tmp_path):
    import re

    from api.main import create_app

    app = create_app(settings, engine, frontend_dist=tmp_path / "no-dist")
    gets = [path for path, ops in app.openapi()["paths"].items() if "get" in ops]
    patterns = [re.compile("^" + re.sub(r"\{[^/]+\}", "[^/]+", path) + "$") for path in gets]
    for rx in portal.ALLOWED:
        sample = rx.pattern.strip("^$").replace("\\", "").replace("[^/]+", "X1")
        assert any(p.match("/api/v1" + sample) for p in patterns), f"no GET route for {sample}"
    for path in ("/staff/sync", "/jobs/daily", "/sales/jobs/daily", "/monthly", "/days/2026-12-01/mail"):
        assert portal.allowed(path) == (path in ("/monthly", "/days/2026-12-01/mail"))


# --------------------------------------------------------------------------------------------- grounding
def test_the_figure_check():
    evidence = ["date\t2026-12-01\npeople\t312\nabsent\t27\norder_value\t12500.5", "27 / 312 * 100 = 8.653846"]
    ok = grounding.check("On 01-Dec-2026, 27 of 312 people were absent (8.65%). Orders: 12,500.50. "
                         "1. HOD A\n2. HOD B\nTST001 was late at 09:47.", evidence)
    assert ok.untraced == [] and ok.figures == 4
    bad = grounding.check("About 300 people were absent; orders were 13,000.", evidence)
    assert bad.untraced == ["300", "13,000"]
    assert grounding.check("Two HODs and 3 teams.", []).figures == 0         # small numbers read as words


def test_an_untraced_figure_is_flagged_audited_and_never_cached(settings, engine, tmp_path, make_user):
    make_user("hr.one", ["HR"])
    seed(engine)
    net = FakeNet()
    net.groq += [tool_call("ho_day", {}), final("312 people were absent on 01-Dec-2026.\n\nSource: HO day, as of 2026-12-01"),
                 tool_call("ho_day", {}), final("1 person was absent out of 3... wait, exactly 1 of 3.")]
    with make_client(settings, engine, tmp_path, net, data_access=True) as c:
        login(c, "hr.one")
        body = {"mode": "quick", "messages": [{"role": "user", "content": "How many were absent in HO on the latest day?"}]}
        first = parse(c.post("/api/v1/ai/chat", json=body, headers=H).text)
        second = parse(c.post("/api/v1/ai/chat", json=body, headers=H).text)
    meta = dict(first)["meta"]
    assert meta["grounding"] == {"figures": 1, "untraced": 1, "examples": ["312"]}
    labels = [d["label"] for e, d in first if e == "activity" and d["status"] == "done"]
    assert labels == ["Read the Head Office day"]
    assert dict(second)["meta"].get("cached") is not True                      # the untraced answer was not cached
    detail = json.loads(audit_rows(engine)[0].detail)
    assert detail["untraced_figures"] == 1 and detail["figures"] == 1 and "312" not in audit_rows(engine)[0].detail


def test_the_system_instruction_states_the_rules(settings, engine, tmp_path, make_user):
    make_user("hr.one", ["HR"])
    net = FakeNet()
    net.groq += [final("Hello.")]
    with make_client(settings, engine, tmp_path, net, data_access=True) as c:
        login(c, "hr.one")
        c.post("/api/v1/ai/chat", json={"mode": "quick", "messages": [{"role": "user", "content": "hi"}]}, headers=H)
    system = json.loads(net.requests[0].content)["messages"][0]["content"]
    assert "You only READ" in system and "Source: <what you looked up>, as of" in system
    assert "sales_employee_day(" in system and "pocket_salary(" in system       # full read access: HR sees every table


# --------------------------------------------------------------------------------------------- who may use it
@pytest.mark.parametrize("role,code", [("HR", 200), ("ADMIN", 200), ("PAYROLL", 403), ("VIEWER", 403)])
def test_only_admin_and_hr_may_use_apisiq(settings, engine, tmp_path, make_user, role, code):
    make_user("someone", [role])
    with make_client(settings, engine, tmp_path, FakeNet(), data_access=True) as c:
        login(c, "someone")
        assert c.get("/api/v1/ai/status").status_code == code


def test_postgres_grants_give_the_readonly_role_every_table():
    """Migration 0035 grants the read-only role SELECT on every table (and later ones) and drops the RLS filters,
    matching the catalogue's full read access. It grants SELECT only: no write privilege."""
    from pathlib import Path

    src = next(Path("database/migrations/versions").glob("0035_*.py")).read_text(encoding="utf-8")
    assert 'down_revision = "0034"' in src
    assert "GRANT SELECT ON TABLES TO" in src and "DISABLE ROW LEVEL SECURITY" in src
    for word in ("INSERT", "UPDATE", "DELETE", "TRUNCATE", "GRANT ALL"):
        assert f"GRANT {word}" not in src.replace("GRANT SELECT", ""), word
    assert not catalog.NEVER and not catalog.DENY_COLUMNS


def test_lookup_steps_carry_their_source_date_and_row_count():
    """The answer's evidence panel shows where each lookup came from (activity events, ai/agent.py)."""
    from ai.agent import _rows, provenance

    assert provenance("a\tb\nsource\tHead Office report\nas_of\t2026-12-01") == {
        "source": "Head Office report", "as_of": "2026-12-01"}
    assert provenance("no trailer here") == {}
    assert provenance("") == {}
    assert _rows("3 row(s)\nx\ty") == 3 and _rows("0 rows") == 0 and _rows("ERROR: no") is None
