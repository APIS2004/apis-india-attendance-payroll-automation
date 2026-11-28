"""UAT data: synthetic only. Module 1 (3 days + master), Module 2 (one complete and one incomplete Bizom day),
Module 3 (Pocket HRMS through the real sync code with a mock API). Nothing leaves this machine."""
import sys
from datetime import date, timedelta
sys.path.insert(0, ".")
import httpx
import main
from core.config import get_settings
from daily import employees as emp
from daily import service as m1
from database.connection import create_db_engine, session_scope
from database.models.daily import EmployeeDay
from demo.synthetic import build_master_xlsx, build_permission_xlsx, build_summary_xlsx
from integrations.pockethrms.auth import AuthenticationManager
from integrations.pockethrms.client import PocketHRMSClient
from integrations.pockethrms.sync import sync_attendance, sync_employees
from sales import service as m2, staff as m2staff
from tests.integration.test_sales import STAFF, STAFF_HEAD, attendance_csv, calls_csv, eod_csv

assert main.main(["init-db"]) == 0
settings = get_settings()
engine = create_db_engine(settings)
D = date(2026, 11, 13)
with session_scope(engine) as s:
    emp.import_rows(s, emp.read_master_file("m.xlsx", build_master_xlsx()), "uat")
for i in (2, 1, 0):
    d = D - timedelta(days=i)
    with session_scope(engine) as s:
        m1.process_files(s, settings, [("AttendanceSummary.xlsx", build_summary_xlsx(d)), ("Permission.xlsx", build_permission_xlsx(d))], "uat")
        up = m1.current_upload(s, d)
        from daily import mail
        mail.build_plan(s, settings, up, "uat")
with session_scope(engine) as s:
    m2staff.import_rows(s, [STAFF_HEAD] + STAFF, "uat", "uat")
    m2.process(s, [("Attendancereport.csv", attendance_csv()), ("EOD.csv", eod_csv()), ("Calls.csv", calls_csv())], "uat")
    m2.process(s, [("Attendancereport.csv", attendance_csv("2026-11-19"))], "uat")          # incomplete day (D3)
    rows = s.query(EmployeeDay.employee_code, EmployeeDay.employee_name, EmployeeDay.category, EmployeeDay.department,
                   EmployeeDay.hod_name, EmployeeDay.in_time, EmployeeDay.out_time).distinct().all()
codes = {}
for c, n, cat, dept, hod, i, o in rows:
    codes[c] = (n, cat, dept, hod, i, o)
locs = ["HO Delhi", "Rudrapur", "Chennai"]
emps = [{"Code": c, "FName": v[0], "Department": v[2] or "Admin", "Category": v[1], "Location": locs[k % 3], "HOD": v[3] or "",
         "EmpStatus": "Live" if k % 17 else "Resignation"} for k, (c, v) in enumerate(sorted(codes.items()))][:-2]   # 2 missing on purpose
emps += [{"Code": "SL00001", "FName": "Asha Field", "Department": "Sales", "Category": "Sales", "Location": "Delhi", "HOD": "Hod One", "EmpStatus": "Live"},
         {"Code": "SL00002", "FName": "Bina Lathe", "Department": "Sales", "Category": "Sales", "Location": "Delhi", "HOD": "Hod One", "EmpStatus": "Live"}]
att = [{"EmployeeCode": c, "EmployeeName": v[0], "Date": f"{D:%d/%m/%Y}", "InTime": v[4] or "-", "OutTime": v[5] or "-", "EarlyTime": "-",
        "LateTime": "-", "TotalWorkingHrs": "-", "OTHours": "-", "NormalWorkingHours": "-", "NormalWorkingHoursWOHO": "-"}
       for c, v in codes.items()]
att[0]["InTime"] = "07:59"                                                                # one punch difference on purpose

def client(body):
    return PocketHRMSClient(auth=AuthenticationManager(token="uat-mock-token"), backoff_seconds=0.0,
                            transport=httpx.MockTransport(lambda r: httpx.Response(200, json=body)))
with session_scope(engine) as s:
    sync_employees(s, "uat", client=client(emps))
    sync_attendance(s, D, D, "uat", client=client(att))
import os, pathlib
files = pathlib.Path(os.environ.get("UAT_DIR", os.path.dirname(os.environ["DB_SQLITE_PATH"]))) / "files"
files.mkdir(parents=True, exist_ok=True)                                                  # Bizom files for walkthrough step 8
(files / "Attendancereport.csv").write_bytes(attendance_csv("2026-11-20"))
(files / "EOD.csv").write_bytes(eod_csv().replace(b"2026-11-18", b"2026-11-20"))
(files / "Calls.csv").write_bytes(calls_csv().replace(b"2026-11-18", b"2026-11-20"))
print("UAT data loaded:", len(codes), "Head Office people,", len(emps), "Pocket HRMS employees")
