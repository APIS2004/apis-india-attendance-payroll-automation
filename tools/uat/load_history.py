"""Six weeks of synthetic history for the analytics screens (UAT only)."""
import sys
from datetime import date, timedelta
sys.path.insert(0, ".")
import main
from core.config import get_settings
from daily import employees as emp, service as m1
from database.connection import create_db_engine, session_scope
from demo.synthetic import build_master_xlsx, build_permission_xlsx, build_summary_xlsx
from sales import service as m2, staff as m2staff
from tests.integration.test_sales import STAFF, STAFF_HEAD, attendance_csv, calls_csv, eod_csv

assert main.main(["init-db"]) == 0
settings = get_settings(); engine = create_db_engine(settings)
END = date(2026, 11, 27)
with session_scope(engine) as s:
    emp.import_rows(s, emp.read_master_file("m.xlsx", build_master_xlsx()), "uat")
    m2staff.import_rows(s, [STAFF_HEAD] + STAFF, "uat", "uat")
d = END - timedelta(weeks=6)
while d <= END:
    if d.weekday() < 6:
        with session_scope(engine) as s:
            if d.weekday() < 5:
                m1.process_files(s, settings, [("s.xlsx", build_summary_xlsx(d)), ("p.xlsx", build_permission_xlsx(d))], "uat")
            iso = d.isoformat().encode()
            files = [("a.csv", attendance_csv(d.isoformat())), ("e.csv", eod_csv().replace(b"2026-11-18", iso))]
            if d.toordinal() % 9:                                    # now and then a day without 6472 (incomplete)
                files.append(("c.csv", calls_csv().replace(b"2026-11-18", iso)))
            try:
                m2.process(s, files, "uat", plan_mail=False)
            except Exception as exc:
                print("sales", d, exc)
    d += timedelta(days=1)
print("history loaded")
import httpx, random
from integrations.pockethrms.auth import AuthenticationManager
from integrations.pockethrms.client import PocketHRMSClient
from integrations.pockethrms.sync import sync_employees
from database.models.daily import EmployeeDay
rnd = random.Random(3)
with session_scope(engine) as s:
    people = sorted({(c, n, cat, dept) for c, n, cat, dept in s.query(EmployeeDay.employee_code, EmployeeDay.employee_name, EmployeeDay.category, EmployeeDay.department)})
emps = []
for k, (c, n, cat, dept) in enumerate(people):
    doj = date(2024, 1, 1) + timedelta(days=rnd.randint(0, 1050))
    row = {"Code": c, "FName": n, "Department": dept or "Admin", "Category": cat, "Location": ["HO Delhi", "Rudrapur", "Chennai"][k % 3],
           "EmpStatus": "Live", "DateOfJoining": f"{doj}T00:00:00"}
    if k % 11 == 0:
        row.update(EmpStatus="Resignation", LastWorkingDate=f"{date(2026, 1, 1) + timedelta(days=rnd.randint(0, 320))}T00:00:00")
    emps.append(row)
client = PocketHRMSClient(auth=AuthenticationManager(token="uat-mock-token"), backoff_seconds=0.0,
                          transport=httpx.MockTransport(lambda r: httpx.Response(200, json=emps)))
with session_scope(engine) as s:
    sync_employees(s, "uat", client=client)
print("pocket employees", len(emps))
