"""Performance check at APIS scale (phase P7c): 2,500 employees x 31 days, synthetic data, throwaway database.

Run:  python tools/perf_check.py [--employees 2500] [--days 31]
Never touches the real database, storage or Pocket HRMS: everything lives in a temporary folder that is deleted at the
end, and the Pocket HRMS client is a local mock. Prints a Markdown table of timings (seconds) and peak memory.
"""

from __future__ import annotations

import argparse
import io
import os
import random
import sys
import tempfile
import time
import tracemalloc
from contextlib import contextmanager
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

RESULTS: list[tuple[str, float, str]] = []


@contextmanager
def timed(label: str, note: str = ""):
    t = time.perf_counter()
    yield
    RESULTS.append((label, time.perf_counter() - t, note))


def _summary_xlsx(rows: list[tuple], day: date) -> bytes:
    from openpyxl import Workbook

    wb = Workbook(write_only=True)
    ws = wb.create_sheet()
    d = f"{day:%d/%m/%Y}"
    for line in (["Generated with Pocket HRMS"], ["Head Office : X"], ["AttendanceSummary"], ["Run Date", f"{d} 15:36"],
                 ["Code", "Name", "Category", "Date", "Shift Name", "In-Out Time", "Type", "Day", "Remarks"]):
        ws.append(line)
    for code, name, cat, shift, times, typ, portion in rows:
        t = list(times) + ["", ""]
        ws.append([code, name, cat, d, shift, t[0], typ, portion, ""])
        ws.append([code, name, cat, d, shift, t[1], typ, portion, ""])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--employees", type=int, default=2500)
    ap.add_argument("--days", type=int, default=31)
    args = ap.parse_args(argv)
    n, ndays = args.employees, args.days
    rnd = random.Random(7)                                    # deterministic synthetic data  # nosec B311 - not crypto

    tmp = tempfile.mkdtemp(prefix="apis-perf-")
    os.environ.update({"APP_ENV": "testing", "APP_STORAGE_DIR": f"{tmp}/storage", "APP_LOG_DIR": f"{tmp}/logs",
                       "DB_PROFILE": "dev_sqlite", "DB_SQLITE_PATH": f"{tmp}/perf.db", "AUTH_MODE": "none",
                       "POCKET_HRMS_AUTH_TOKEN": "perf-mock-token"})
    for k in ("GMAIL_CLIENT_ID", "GMAIL_CLIENT_SECRET", "GMAIL_REFRESH_TOKEN"):
        os.environ.pop(k, None)
    import core.config

    core.config.get_settings.cache_clear()
    import httpx
    from fastapi.testclient import TestClient

    import main as app_main
    from api.main import create_app
    from command_centre import service as cc
    from daily import reconcile
    from daily import service as m1
    from database.connection import create_db_engine, session_scope
    from database.models.daily import DayUpload
    from integrations.pockethrms.auth import AuthenticationManager
    from integrations.pockethrms.client import PocketHRMSClient
    from integrations.pockethrms.sync import sync_attendance, sync_employees

    tracemalloc.start()
    app_main.main(["init-db"])
    settings = core.config.get_settings()
    engine = create_db_engine(settings)

    cats = ["Head Office", "Plant", "Plant", "Sales", "AONE"]
    locs = ["HO Delhi", "Rudrapur", "Chennai", "Kolkata", "Mumbai", "Gurugram"]
    people = [(f"P{i:05d}", f"Synthetic Person {i}", cats[i % len(cats)], locs[i % len(locs)], f"HOD {i % 20:02d}") for i in range(1, n + 1)]
    emp_json = [{"Code": c, "FName": nm, "Department": f"Dept {i % 15}", "Category": cat, "Location": loc, "HOD": hod,
                 "EmpStatus": "Live"} for i, (c, nm, cat, loc, hod) in enumerate(people)]
    end = date(2026, 10, 31)
    days = [end - timedelta(days=k) for k in range(ndays)][::-1]

    def punch(day: date, code: str) -> dict:
        r = rnd.random()
        i, o = ("-", "-") if r < 0.08 else (f"09:{rnd.randint(0, 59):02d}", "Unswiped") if r < 0.12 else \
            (f"{rnd.choice((8, 9, 10))}:{rnd.randint(0, 59):02d}", f"{rnd.choice((17, 18, 19))}:{rnd.randint(0, 59):02d}")
        return {"EmployeeCode": code, "EmployeeName": "x", "Date": f"{day:%d/%m/%Y}", "InTime": i, "OutTime": o, "EarlyTime": "-",
                "LateTime": "-", "TotalWorkingHrs": "-", "OTHours": "-", "NormalWorkingHours": "-", "NormalWorkingHoursWOHO": "-"}

    att_json = [punch(d, c) for d in days for c, *_ in people]

    def client(body):
        return PocketHRMSClient(auth=AuthenticationManager(token="perf-mock-token"), backoff_seconds=0.0,
                                transport=httpx.MockTransport(lambda req: httpx.Response(200, json=body)))

    with session_scope(engine) as s, timed("Pocket HRMS employee sync (first, all new)", f"{n} employees"):
        sync_employees(s, "perf", client=client(emp_json))
    with session_scope(engine) as s, timed("Pocket HRMS employee sync (repeat, unchanged)", "content hash: nothing rewritten"):
        sync_employees(s, "perf", client=client(emp_json))
    with session_scope(engine) as s, timed("Pocket HRMS attendance sync", f"{len(att_json):,} records, {ndays} days in one call"):
        sync_attendance(s, days[0], days[-1], "perf", client=client(att_json))
    with session_scope(engine) as s, timed("Pocket HRMS attendance sync (repeat, unchanged)", "15-minute job steady state"):
        sync_attendance(s, days[-2], days[-1], "perf", client=client([a for a in att_json if a["Date"] in
                                                                       {f"{days[-2]:%d/%m/%Y}", f"{days[-1]:%d/%m/%Y}"}]))

    rows_for_day = []
    for c, nm, cat, *_ in people:
        r = rnd.random()
        times = [] if r < 0.08 else ["09:05"] if r < 0.12 else [f"09:{rnd.randint(0, 59):02d}", f"18:{rnd.randint(0, 59):02d}"]
        rows_for_day.append((c, nm, cat, "General Shift", times, "PL" if r < 0.03 else "", "Full Day" if r < 0.03 else ""))
    files = {d: _summary_xlsx(rows_for_day, d) for d in days}
    per_day = []
    for d in days:
        t = time.perf_counter()
        with session_scope(engine) as s:
            m1.process_files(s, settings, [(f"AttendanceSummary_{d}.xlsx", files[d])], "perf")
        per_day.append(time.perf_counter() - t)
    RESULTS.append(("Module 1 day processing (one day)", sum(per_day) / len(per_day),
                    f"average of {ndays} days; slowest {max(per_day):.2f}s; {n} employees"))

    with session_scope(engine) as s, timed("Command Centre summary", "all KPIs, breakdowns, attention, checks"):
        cc.summary(s, token_configured=True)
    with session_scope(engine) as s, timed("Module 1 day check against Pocket HRMS", f"{n} people, identity + punches"):
        up = s.query(DayUpload).filter_by(report_date=days[-1], is_current=True).one()
        reconcile.reconcile_day(s, up)
    from daily import monthly
    with timed("Module 1 month-end generation", f"{ndays} days, archive + emails planned"):
        monthly.generate(settings, engine, f"{end:%Y-%m}", mode="manual")

    api = TestClient(create_app(settings, engine), base_url="http://localhost")
    for label, url, params in (
        ("API: Command Centre", "/api/v1/command-centre", {}),
        ("API: Staff directory (first page)", "/api/v1/staff/dashboard", {}),
        ("API: Staff directory search", "/api/v1/staff/dashboard", {"q": "Person 12"}),
        ("API: Staff attendance, one day", "/api/v1/staff/attendance", {"from_date": days[-1].isoformat(), "to_date": days[-1].isoformat()}),
        ("API: Staff attendance, whole month", "/api/v1/staff/attendance", {"from_date": days[0].isoformat(), "to_date": days[-1].isoformat()}),
        ("API: Head Office day insights", f"/api/v1/days/{days[-1].isoformat()}", {}),
        ("API: Attendance report, whole month", "/api/v1/reports/attendance", {"from": days[0].isoformat(), "to": days[-1].isoformat()}),
        ("API: Data-quality report", "/api/v1/reports/data-quality", {}),
    ):
        t = time.perf_counter()
        r = api.get(url, params=params)
        RESULTS.append((label, time.perf_counter() - t, f"HTTP {r.status_code}, {len(r.content) / 1024:.0f} KB"))
    _, peak = tracemalloc.get_traced_memory()
    db_mb = Path(f"{tmp}/perf.db").stat().st_size / 1024 / 1024

    print(f"\n## Performance check: {n:,} employees x {ndays} days (synthetic, SQLite)\n")
    print("| Step | Seconds | Note |\n|---|---:|---|")
    for label, secs, note in RESULTS:
        print(f"| {label} | {secs:.2f} | {note} |")
    print(f"\nPeak Python memory (tracemalloc): {peak / 1024 / 1024:.0f} MB · database file: {db_mb:.0f} MB")
    api.close()
    engine.dispose()
    import shutil
    shutil.rmtree(tmp, ignore_errors=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
