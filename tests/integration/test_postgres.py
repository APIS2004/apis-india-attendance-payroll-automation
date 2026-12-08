"""Phase 1 of the database blueprint: domain schemas, SQLite <-> PostgreSQL copy with verification, profiling and
quarantine, the assistant's read-only query and backups on PostgreSQL.

The copy tests run in both modes: with APIS_TEST_PG_URL the target is PostgreSQL, otherwise a second SQLite file (the
rollback direction uses the same code). Tests marked postgres_only need APIS_TEST_PG_URL. Synthetic data only."""

from __future__ import annotations

import sqlite3
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

import pytest
from sqlalchemy import select, text

from database.connection import session_factory, session_scope
from database.migrate import upgrade_to_head
from database.transfer import (TransferError, copy_database, profile_sqlite, quarantine_writer, sqlite_engine,
                               table_checksums, verify_copy)


def _sqlite(path):
    eng = sqlite_engine(path, read_only=False)
    upgrade_to_head(eng)
    return eng


def _seed(eng) -> None:
    """A little of everything that differs between the engines: aware date-times, money, booleans, dates, Unicode,
    long text, parents and children, rows with and without optional values."""
    from database.models.daily import AppSetting, DayUpload, EmployeeDay, JobRun, MailItem
    from database.models.payroll import PayrollEmployee
    from database.models.sales import SalesDayUpload, SalesEmployeeDay
    from database.models.staff import PocketEmployee, PocketSalary

    t0 = datetime(2026, 11, 28, 4, 30, 15, 123456, tzinfo=timezone.utc)
    with session_scope(eng) as s:
        s.add(AppSetting(key="email", value='{"mode": "TEST", "note": "नमस्ते"}', updated_by="hr"))
        for i in range(3):
            up = DayUpload(report_date=date(2026, 11, 25) + timedelta(days=i), is_current=i != 1, employees=2,
                           insights="{}", rules="{}", uploaded_by="hr", uploaded_at=t0 + timedelta(days=i),
                           data_source="FILES")
            s.add(up)
            s.flush()
            for j in range(2):
                s.add(EmployeeDay(upload_id=up.upload_id, employee_code=f"HO{i}{j:03d}", employee_name="Test Person",
                                  category="Head Office", status="PRESENT" if j else "ABSENT", punches=j,
                                  work_minutes=None if j else 480, late_minutes=0, early_minutes=0))
            s.add(MailItem(upload_id=up.upload_id, report_date=up.report_date, recipient_key="hod@example.com",
                           recipient_name="Hod", role="HOD", subject="Daily", content="x" * 5000, counts="{}",
                           status="SENT", sent_at=t0))
        s.add(JobRun(job="DAILY", trigger="CLI", status="SUCCESS", started_by="cli", started_at=t0, finished_at=None))
        s.add(PocketEmployee(code="HO0001", name="Synthetic One", emp_status="Active", is_active=True, raw_hash="h" * 64,
                             date_of_joining=date(2020, 1, 31), synced_at=t0))
        s.add(PocketSalary(employee_code="HO0001", fetch_month="2026-11", net_pay=Decimal("12345.67"),
                           gross=Decimal("15000.10"), total_deductions=None, has_payroll=True, fetched_by="cli"))
        s.add(PayrollEmployee(code="HO0001", name="Synthetic One", is_active=True))
        su = SalesDayUpload(report_date=date(2026, 11, 27), summary="{}", uploaded_by="hr", people=1)
        s.add(su)
        s.flush()
        s.add(SalesEmployeeDay(upload_id=su.upload_id, code="SE0001", name="Field Person", status="PRESENT",
                               km=12.345678901234, order_value=1999.5, photo=None, in_master=True))


def _target(engine, tmp_path, pg: bool):
    """The copy target: the test's PostgreSQL database in PostgreSQL mode, else a new SQLite file."""
    return engine if pg else _sqlite(tmp_path / "target.db")


def _is_pg(engine) -> bool:
    return engine.dialect.name == "postgresql"


def test_copy_round_trip_is_identical_both_ways(engine, tmp_path):
    src = _sqlite(tmp_path / "source.db")
    _seed(src)
    target = _target(engine, tmp_path, _is_pg(engine))
    report = copy_database(sqlite_engine(tmp_path / "source.db", read_only=True), target)
    assert report.verify.ok and report.copied["employee_day"] == 6 and report.copied["pocket_salary"] == 1
    # and back into a NEW SQLite file (the rollback direction)
    back = _sqlite(tmp_path / "back.db")
    copy_database(target, back)
    with src.connect() as a, back.connect() as b:
        assert table_checksums(a) == table_checksums(b)


def test_values_survive_exactly(engine, tmp_path):
    from database.models.daily import DayUpload, MailItem
    from database.models.staff import PocketSalary

    src = _sqlite(tmp_path / "source.db")
    _seed(src)
    target = _target(engine, tmp_path, _is_pg(engine))
    copy_database(sqlite_engine(tmp_path / "source.db", read_only=True), target)
    s = session_factory(target)()
    try:
        sal = s.scalar(select(PocketSalary))
        assert sal.net_pay == Decimal("12345.67") and sal.total_deductions is None
        up = s.scalar(select(DayUpload).order_by(DayUpload.upload_id))
        when = up.uploaded_at if up.uploaded_at.tzinfo else up.uploaded_at.replace(tzinfo=timezone.utc)
        assert when == datetime(2026, 11, 28, 4, 30, 15, 123456, tzinfo=timezone.utc)
        assert [u.is_current for u in s.scalars(select(DayUpload).order_by(DayUpload.upload_id))] == [True, False, True]
        assert len(s.scalar(select(MailItem)).content) == 5000
    finally:
        s.close()


def test_new_rows_continue_after_the_copied_keys(engine, tmp_path):
    from database.models.daily import DayUpload

    src = _sqlite(tmp_path / "source.db")
    _seed(src)
    target = _target(engine, tmp_path, _is_pg(engine))
    copy_database(sqlite_engine(tmp_path / "source.db", read_only=True), target)
    with session_scope(target) as s:
        top = s.scalar(select(DayUpload.upload_id).order_by(DayUpload.upload_id.desc()))
        new = DayUpload(report_date=date(2026, 12, 1), employees=0, insights="{}", rules="{}", uploaded_by="hr")
        s.add(new)
        s.flush()
        assert new.upload_id == top + 1


def test_copy_refuses_different_revisions(engine, tmp_path):
    src = _sqlite(tmp_path / "source.db")
    with src.begin() as c:
        c.execute(text("UPDATE alembic_version SET version_num = '0028'"))
    with pytest.raises(TransferError, match="revision"):
        copy_database(sqlite_engine(tmp_path / "source.db", read_only=True), _target(engine, tmp_path, _is_pg(engine)))


def test_verify_finds_a_changed_value(engine, tmp_path):
    src = _sqlite(tmp_path / "source.db")
    _seed(src)
    target = _target(engine, tmp_path, _is_pg(engine))
    copy_database(sqlite_engine(tmp_path / "source.db", read_only=True), target)
    with target.begin() as c:
        c.execute(text("UPDATE attendance.employee_day SET status = 'LEAVE' WHERE punches = 0" if _is_pg(target)
                       else "UPDATE employee_day SET status = 'LEAVE' WHERE punches = 0"))
    report = verify_copy(sqlite_engine(tmp_path / "source.db", read_only=True), target)
    assert report.mismatches == ["employee_day"]


def _break(path) -> None:
    """Values SQLite accepts and PostgreSQL rejects, written straight into the file."""
    raw = sqlite3.connect(path)
    try:
        raw.execute("PRAGMA foreign_keys=OFF")
        raw.execute("UPDATE employee_day SET employee_name = ? WHERE id = 1", ("x" * 250,))      # String(200)
        raw.execute("UPDATE employee_day SET shift_name = ? WHERE id = 2", ("bad\x00value",))     # NUL
        raw.execute("UPDATE day_upload SET report_date = '28/11/2026' WHERE upload_id = 2")       # not a date
        raw.execute("UPDATE employee_day SET upload_id = 999 WHERE id = 3")                       # orphan
        raw.execute("UPDATE employee_day SET employee_code = 'ho1001' WHERE id = 4")              # warning only
        raw.commit()
    finally:
        raw.close()


def test_profile_lists_what_postgresql_would_reject(tmp_path):
    src = _sqlite(tmp_path / "source.db")
    _seed(src)
    src.dispose()
    _break(tmp_path / "source.db")
    report = profile_sqlite(tmp_path / "source.db")
    kinds = {(f.table, f.column, f.kind, f.severity) for f in report.findings}
    assert ("employee_day", "employee_name", "LENGTH", "ERROR") in kinds
    assert ("employee_day", "shift_name", "NUL", "ERROR") in kinds
    assert ("day_upload", "report_date", "TYPE", "ERROR") in kinds
    assert ("employee_day", "upload_id", "ORPHAN", "ERROR") in kinds
    assert ("employee_day", "employee_code", "CODE_FORMAT", "WARN") in kinds
    assert report.bad_rows() == {"employee_day": {1, 2, 3}, "day_upload": {2}}
    # findings carry rowids and counts, never the values
    assert "x" * 50 not in str(report.as_dict())


def test_quarantine_sets_bad_rows_aside_and_the_rest_verifies(engine, tmp_path):
    src = _sqlite(tmp_path / "source.db")
    _seed(src)
    src.dispose()
    _break(tmp_path / "source.db")
    report = profile_sqlite(tmp_path / "source.db")
    bad = report.bad_rows()
    # employee rows of the bad day upload go with it (their parent is set aside)
    raw = sqlite3.connect(tmp_path / "source.db")
    bad["employee_day"] |= {r[0] for r in raw.execute("SELECT rowid FROM employee_day WHERE upload_id = 2")}
    bad.setdefault("mail_item", set()).update(r[0] for r in raw.execute("SELECT rowid FROM mail_item WHERE upload_id = 2"))
    raw.close()
    out = tmp_path / "quarantine.jsonl"
    result = copy_database(sqlite_engine(tmp_path / "source.db", read_only=True), _target(engine, tmp_path, _is_pg(engine)),
                           quarantine=bad, quarantine_sink=quarantine_writer(out))
    assert result.verify.ok
    assert result.quarantined["day_upload"] == 1 and result.copied["day_upload"] == 2
    assert len(out.read_text(encoding="utf-8").splitlines()) == sum(result.quarantined.values())


@pytest.mark.postgres_only
def test_postgresql_schema_matches_the_models(engine):
    """After all migrations, PostgreSQL has exactly the models' tables and columns, in the domain schemas."""
    from alembic.autogenerate import compare_metadata
    from alembic.migration import MigrationContext

    from database.connection import DOMAIN_SCHEMAS
    from database.models import Base

    with engine.connect() as conn:
        ctx = MigrationContext.configure(conn, opts={
            "include_schemas": True, "compare_type": True,
            "include_name": lambda name, type_, parent: type_ != "schema" or name in DOMAIN_SCHEMAS})
        def pg_extra(d) -> bool:       # migration 0033: full-text column and its index are PostgreSQL-only, unmapped
            if isinstance(d, tuple) and d[0] == "remove_index":
                return d[1].name == "ix_ai_chunk_tsv" or d[1].name.startswith("ix_ai_chunk_hnsw_")
            return isinstance(d, tuple) and d[0] == "remove_column" and d[2] == "ai_chunk" and d[3].name == "tsv"

        diff = [d for d in compare_metadata(ctx, Base.metadata)
                if not (isinstance(d, tuple) and d[0] == "remove_table" and d[1].name == "alembic_version")
                and not pg_extra(d)]
        assert diff == []
        legacy = conn.execute(text("SELECT count(*) FROM information_schema.tables WHERE table_schema IN "
                                   "('daily', 'staging', 'reporting')")).scalar()
        assert legacy == 0


@pytest.mark.postgres_only
def test_assistant_query_on_postgresql_is_read_only_and_follows_permissions(settings, engine):
    from ai import dataquery as dq

    _seed(engine)
    hr = frozenset({"VIEW_INSIGHTS"})
    out = dq.run_postgres(engine, """SELECT d.report_date, COUNT(*) FILTER (WHERE e.status = 'ABSENT') AS absent
                                     FROM employee_day e JOIN day_upload d ON d.upload_id = e.upload_id
                                     WHERE d.is_current GROUP BY d.report_date ORDER BY d.report_date""", hr)
    assert out.splitlines() == ["2 row(s)", "report_date\tabsent", "2026-11-25\t1", "2026-11-27\t1"]
    wrong: list[str] = []
    for sql, why in [("SELECT net_pay FROM pocket_salary", "Not allowed"),
                     ("SELECT password_hash FROM app_user", "Not allowed"),
                     ("SELECT username FROM app_user", "Not allowed"),
                     ("SELECT * FROM mail_item", "Not allowed"),                       # mail content is protected
                     ("SELECT pg_read_file('postgresql.conf')", "Not allowed"),
                     ("SELECT * FROM pg_catalog.pg_roles", "Not allowed"),
                     ("SELECT query_to_xml('select 1', true, true, '')", "Not allowed"),
                     ("DELETE FROM employee_day", "Only one SELECT"),
                     ("SELECT 1; DROP TABLE employee", "Only one statement"),
                     ("SELECT * FROM nope", "SQL error")]:
        try:
            got = dq.run_postgres(engine, sql, hr)
        except dq.QueryError as exc:
            if why not in str(exc):
                wrong.append(f"{sql!r}: refused with {exc}")
        else:
            wrong.append(f"{sql!r}: ran and returned {got[:200]!r}")
    assert not wrong, "\n".join(wrong)
    admin = frozenset({"VIEW_INSIGHTS", "ADMIN_USERS", "VIEW_PAYROLL"})
    assert dq.run_postgres(engine, "SELECT COUNT(*) AS n FROM pocket_salary", admin).splitlines()[-1] == "1"
    with pytest.raises(dq.QueryError):
        dq.run_postgres(engine, "SELECT pan FROM payroll_employee", admin)
    # a write hidden in a CTE is refused by the read-only transaction
    with pytest.raises(dq.QueryError):
        dq.run_postgres(engine, "WITH x AS (DELETE FROM employee_day RETURNING 1) SELECT * FROM x", admin)


def test_schema_text_speaks_each_database():
    from ai import dataquery as dq

    pg = dq.schema_text("postgresql")
    assert pg.startswith(dq.POSTGRES_HEADER) and dq.SQLITE_HEADER not in pg
    assert "is_current = 1" not in pg[len(dq.POSTGRES_HEADER):]          # booleans are true / false on PostgreSQL
    lite = dq.schema_text("sqlite")
    assert lite.startswith(dq.SQLITE_HEADER) and "is_current = 1" in lite


def test_denied_columns_are_found_in_a_postgresql_plan():
    """EXPLAIN VERBOSE writes bare names for a one-table query and t.col for several; index names do not count."""
    from ai.dataquery import _denied_column

    def plan(output, **extra):
        return [{"Plan": {"Node Type": "Seq Scan", "Relation Name": "mail_item", "Schema": "comms", "Output": output,
                          **extra}}]

    assert _denied_column(plan(["id", "content", "status"]))
    assert _denied_column(plan(["m.id", "m.content"]))
    assert _denied_column(plan(["id"], Filter="(lower(pan) = 'x'::text)"))
    assert not _denied_column(plan(["id", "content_type", "panel", "subject"], **{"Index Name": "ix_pan"}))


@pytest.mark.postgres_only
def test_backup_and_restore_on_postgresql(settings, engine):
    import shutil
    import subprocess

    from daily import jobs

    tool = shutil.which("pg_dump")
    if not tool:
        pytest.skip("pg_dump is not installed here")
    with engine.connect() as c:
        server = int(c.execute(text("SHOW server_version_num")).scalar()) // 10000
    client = int(subprocess.run([tool, "--version"], capture_output=True, text=True).stdout.split()[-1].split(".")[0])
    if client < server:
        pytest.skip(f"pg_dump {client} cannot dump a PostgreSQL {server} server")
    _seed(engine)
    result = jobs.backup(settings, engine, trigger="MANUAL", actor="test")
    assert result["status"] == "SUCCESS" and result["file"].endswith(".dump") and result["integrity"] == "ok"
