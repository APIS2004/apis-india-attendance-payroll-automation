"""Module 1 (Head Office daily attendance): the data gaps, tested before and after the Pocket HRMS API.

"Before" = the day from HR's uploaded files (Attendance Summary, On Duty, Permission Report) and HR's routing master.
"After"  = the same day built from the Pocket HRMS API (GetEmployeeMasterfiltered, GetAttendanceAPI, GetAttendance) with
           HR's value mapping (daily/apimode.py) and the routing master mapped from the API (workforce/ho_automap.py).

Each test is one gap (G1..G7 in docs/modules/MODULE_1_API_GAPS.md). Synthetic data only: the codes E1..E9 and the
example.com addresses are made up. The API is replayed with httpx.MockTransport; nothing calls Pocket HRMS and no mail
leaves the test (the outbox is a local folder).
"""

from __future__ import annotations

import httpx
import pytest
from sqlalchemy import inspect

from daily import apimode, routing
from daily import service as m1
from database.connection import session_scope
from database.models.daily import Employee, EmployeeDay
from database.models.staff import PocketAttendance, PocketDayStatus, PocketEmployee
from integrations.pockethrms.auth import AuthenticationManager
from integrations.pockethrms.client import PocketHRMSClient
from integrations.pockethrms.daysync import sync_day_status
from integrations.pockethrms.sync import sync_attendance, sync_employees
from tests.integration.test_api_mode_p13 import DAY, DAY_STATUS, EMPLOYEES, MAPPING, _json, _row
from tests.integration.test_daily import CASES, summary_file
from tests.integration.test_permissions import permission_file
from workforce import ho_automap


def _punches_only():
    """The same day as GetAttendanceAPI returns it: punches, no status, no shift, no application."""
    rows = []
    for code, _n, _c, _s, times, *_ in CASES:
        if code == "test":
            continue
        t = list(times) + ["-", "-"]
        rows.append({"EmployeeCode": code, "EmployeeName": "x", "Date": "13/11/2026", "InTime": t[0], "OutTime": t[1],
                     "EarlyTime": "-", "LateTime": "-", "TotalWorkingHrs": "-", "OTHours": "-", "NormalWorkingHours": "-",
                     "NormalWorkingHoursWOHO": "-"})
    return rows


def _master_and_punches():
    def handler(request: httpx.Request) -> httpx.Response:
        if "GetEmployeeMasterfiltered" in str(request.url):
            return httpx.Response(200, json=EMPLOYEES)
        return httpx.Response(200, json=_punches_only())

    return PocketHRMSClient(auth=AuthenticationManager(token="unit-test-token"), backoff_seconds=0.0,
                            transport=httpx.MockTransport(handler))


def _cols(model) -> set[str]:
    return {c.key for c in inspect(model).columns}


def _day(s, upload_id) -> dict[str, tuple]:
    return {r.employee_code: (r.status, r.late_minutes, bool(r.permission))
            for r in s.query(EmployeeDay).filter_by(upload_id=upload_id)}


@pytest.fixture
def before(settings, engine, monkeypatch):
    """The uploaded day (files only), plus the Pocket HRMS employee master."""
    monkeypatch.setenv("POCKET_HRMS_AUTH_TOKEN", "unit-test-token")
    with session_scope(engine) as s:
        m1.upload_files_and_send(s, settings, [("AttendanceSummary.xlsx", summary_file(CASES))], "tester")
        sync_employees(s, "t", client=_json(EMPLOYEES))
    return engine


# ------------------------------------------------------------------ G1 the day verdict (Present / Absent / Leave ...)
def test_g1_get_attendance_api_alone_cannot_build_the_day(settings, before):
    """Before: the Attendance Summary gives every status. After with GetAttendanceAPI only: punches, no verdict, so the
    day is refused. The verdict exists only in the legacy GetAttendance endpoint."""
    with session_scope(before) as s:
        sync_attendance(s, DAY, DAY, "t", client=_master_and_punches())
        assert s.query(PocketAttendance).count() == len(CASES) - 1
        assert "status" not in _cols(PocketAttendance) and "planned_shift" not in _cols(PocketAttendance)
        apimode.save_config(s, {"mode": "parallel", **MAPPING}, "t")
        with pytest.raises(apimode.NotReady, match="No Pocket HRMS day status"):
            apimode.build_rows(s, DAY, _rules(s, settings))
        # After, with the legacy GetAttendance as well: every status agrees with the files
        sync_day_status(s, DAY, DAY, "t", client=_json(DAY_STATUS))
        cmp = apimode.compare(s, settings, DAY)
    assert cmp["agreement_pct"] == 100.0 and cmp["compared"] == len(CASES) - 1


def _rules(s, settings):
    from daily.settings_store import get_rules

    return get_rules(s, settings)


# ------------------------------------------------------------------ G2 the shift
def test_g2_without_the_planned_shift_no_punch_people_are_miscounted(settings, before):
    """The counting rules need the shift: no punch + "Shift Not Assigned" is NOT TRACKED, no punch with a shift is
    ABSENT. GetAttendanceAPI has no shift; GetAttendance has PlannedShift. A blank PlannedShift turns E6 into ABSENT."""
    with session_scope(before) as s:
        file_up = m1.current_upload(s, DAY)
        assert _day(s, file_up.upload_id)["E6"][0] == "NOT_TRACKED"
        apimode.save_config(s, {"mode": "parallel", **MAPPING}, "t")
        no_shift = [r if r["EmployeeCode"] != "E6" else _row("E6", "Absent", shift="") for r in DAY_STATUS]
        sync_day_status(s, DAY, DAY, "t", client=_json(no_shift))
        cmp = apimode.compare(s, settings, DAY)
    diff = {i["code"]: (i["file_status"], i["api_status"]) for i in cmp["items"]}
    assert diff == {"E6": ("NOT_TRACKED", "ABSENT")}


# ------------------------------------------------------------------ G3 leave, on duty, half day (applications)
def test_g3_applications_come_as_free_labels_that_hr_must_map(settings, before):
    """Before: the Summary's Type/Day columns carry the leave code and portion (PL, Full Day). After: GetAttendance gives
    one ApplyType label ("PL - FD") per person and day. Unmapped labels stop the day; once HR maps them the statuses
    agree with the files."""
    with session_scope(before) as s:
        sync_day_status(s, DAY, DAY, "t", client=_json(DAY_STATUS))
        apimode.save_config(s, {"mode": "parallel", "status_map": MAPPING["status_map"]}, "t")
        with pytest.raises(apimode.NotReady) as e:
            apimode.compare(s, settings, DAY)
        assert e.value.unmapped["apply_type"] == ["OD - FD", "PL - FD", "SL - SH"]
        assert "apply_type" in _cols(PocketDayStatus) and "apply_type_2" not in _cols(PocketDayStatus)   # one per day
        apimode.save_config(s, {"mode": "parallel", **MAPPING}, "t")
        cmp = apimode.compare(s, settings, DAY)
    assert cmp["items"] == [] and cmp["build"]["applications_applied"] == 3


# ------------------------------------------------------------------ G4 approval status inside free-text Remarks
def test_g4_approval_read_from_remarks_free_text_is_lost(settings, before):
    """The approval state of an application is not a field: it is read from Remarks, and only when Remarks is a bare
    status word. "Approved by HOD" is free text, so the on-duty application is treated as not approved and E8 becomes
    ABSENT, while the On Duty Report counted E8 on duty."""
    with session_scope(before) as s:
        rows = [r if r["EmployeeCode"] != "E8" else _row("E8", "On Duty", apply_type="OD - FD", remarks="Approved by HOD")
                for r in DAY_STATUS]
        sync_day_status(s, DAY, DAY, "t", client=_json(rows))
        apimode.save_config(s, {"mode": "parallel", **MAPPING}, "t")
        cmp = apimode.compare(s, settings, DAY)
    diff = {i["code"]: (i["file_status"], i["api_status"]) for i in cmp["items"]}
    assert diff == {"E8": ("ON_DUTY", "ABSENT")}
    assert cmp["build"]["pending_applications"] == [{"code": "E8", "application": "OD - FD", "status": "(no status)"}]


# ------------------------------------------------------------------ G5 permissions (short leave)
def test_g5_no_permission_data_in_any_api(settings, before):
    """Before: the Permission Report excuses E2's late arrival. After: no endpoint carries permissions, so a day built
    from the API alone counts E2 late; only the uploaded Permission Report fixes it."""
    with session_scope(before) as s:
        m1.process_files(s, settings, [("PermissionReport.xlsx", permission_file([("E2", "13/11/2026", "09:30", "11:30", "Approved")]))], "t")
        files_day = _day(s, m1.current_upload(s, DAY).upload_id)
        assert files_day["E2"][1:] == (0, True)
        sync_day_status(s, DAY, DAY, "t", client=_json(DAY_STATUS))
        apimode.save_config(s, {"mode": "on", **MAPPING}, "t")
        rows, _ = apimode.build_rows(s, DAY, _rules(s, settings))
        assert not any("perm" in k.lower() for k in rows[0])                 # nothing in the API row to carry it
        cmp = apimode.compare(s, settings, DAY)                              # the API day + the uploaded permission file
    assert cmp["items"] == []
    with session_scope(before) as s:                                         # the API day with no Permission Report
        _, results, _ = m1._analyse(s, apimode.incoming(s, DAY, _rules(s, settings))[0], None, _rules(s, settings), None)
    e2 = next(r for r in results if r.code == "E2")
    assert e2.late_minutes == 15 and not e2.permission


# ------------------------------------------------------------------ G6 HOD email and team-lead email (routing)
def test_g6_routing_emails_are_not_in_the_employee_master(settings, engine, monkeypatch):
    """Before: HR's routing master has each person's HOD email (and Sub split ID), so E1's report goes to the HOD.
    After: employees are created from the API with the HOD *name* only; the API has no HOD email, team-lead email or
    reporting manager. A HOD name HR's list already knows borrows HR's email (E2). A HOD name HR's list does not know is
    held for HR (E3) until HR fills the email in the Routing master. The team-lead email is never filled."""
    monkeypatch.setenv("POCKET_HRMS_AUTH_TOKEN", "unit-test-token")

    def person(code, hod):
        return {"Code": code, "FName": f"Person {code}", "Department": "IT", "Category": "Head Office", "HOD": hod,
                "EmpStatus": "Live", "DateOfJoining": "2024-01-10T00:00:00"}

    master = [person("E1", "Hod Example"), person("E2", "Hod Example"), person("E3", "Hod Unknown")]
    with session_scope(engine) as s:
        s.add(Employee(code="E1", name="Person E1", department="IT", status="ACTIVE", hod_name="Hod Example",
                       hod_email="hod@apis.example"))
    with session_scope(engine) as s:
        before_route = routing.route_employee(s.query(Employee).filter_by(code="E1").one())
        assert (before_route.detail_to, before_route.rule) == ("hod@apis.example", "No Sub split ID: HOD")
        sync_employees(s, "t", client=_json(master))
        assert {e.code: e.hod_name for e in s.query(PocketEmployee)} == {"E1": "Hod Example", "E2": "Hod Example",
                                                                         "E3": "Hod Unknown"}
        assert not {"hod_email", "team_lead_email", "reporting_manager"} & _cols(PocketEmployee)
        ho_automap.set_on(s, True, "t")
        assert ho_automap.apply(s)["added"] == 2
        after = {e.code: e for e in s.query(Employee)}
        routes = {c: routing.route_employee(e) for c, e in after.items()}
    assert all(after[c].source == ho_automap.SOURCE and not after[c].team_lead_email for c in ("E2", "E3"))
    assert (routes["E2"].detail_to, routes["E2"].rule) == ("hod@apis.example", "No Sub split ID: HOD")   # HR's list
    assert (routes["E3"].detail_to, routes["E3"].issue) == (routing.HR, "NO_HOD_EMAIL")


# ------------------------------------------------------------------ G7 identity and category: no gap
def test_g7_identity_and_category_agree(settings, before):
    """Code, name and category: the employee master and the files agree for every person; codes join exactly."""
    with session_scope(before) as s:
        pocket = {e.code: (e.name, e.category) for e in s.query(PocketEmployee)}
    files = {c: (n, cat) for c, n, cat, *_ in CASES if c != "test"}
    assert pocket == files
