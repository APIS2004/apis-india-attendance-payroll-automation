"""Phase P13: Module 1 API mode and the payroll check. Golden rule: the same day, given as the uploaded Attendance Summary
or as Pocket HRMS day status + HR's mapping, gives the same statuses. Synthetic data only."""

from __future__ import annotations

from datetime import date

import httpx
import pytest

from daily import apimode, mail
from daily import service as m1
from database.connection import session_scope
from database.models.daily import DayUpload, EmployeeDay
from database.models.staff import PocketSalary
from integrations.pockethrms.auth import AuthenticationManager
from integrations.pockethrms.client import PocketHRMSClient
from integrations.pockethrms.daysync import sync_day_status
from integrations.pockethrms.sync import sync_employees
from tests.integration.test_daily import CASES, summary_file
from tests.integration.test_permissions import permission_file

DAY = date(2026, 11, 13)


def _json(body):
    return PocketHRMSClient(auth=AuthenticationManager(token="unit-test-token"), backoff_seconds=0.0,
                            transport=httpx.MockTransport(lambda r: httpx.Response(200, json=body)))


EMPLOYEES = [{"Code": c, "FName": n, "Category": cat, "EmpStatus": "Live"} for c, n, cat, *_ in CASES if c != "test"]


def _row(code, status, shift="General Shift", times=(), apply_type="-", remarks="-"):
    t = list(times) + ["-", "-"]
    return {"EmployeeCode": code, "AttendanceDate": "13/11/2026", "PlannedShift": shift, "PlannedShiftTime": "09:30 - 18:00",
            "InTime": t[0], "OutTime": t[1], "Status": status, "ApplyType": apply_type, "Remarks": remarks}


# The CASES day as Pocket HRMS would report it (statuses are Pocket's words; applications carry the leave / on duty)
DAY_STATUS = [
    _row("E1", "Present", times=("09:10", "18:30")), _row("E2", "Present", times=("11:15", "19:30")),
    _row("E3", "Present", times=("09:00", "16:00")), _row("E4", "Present", times=("09:05",)),
    _row("E5", "Absent"), _row("E6", "Absent", shift="Shift Not Assigned"),
    _row("E7", "Leave", shift="Shift Not Assigned", apply_type="PL - FD", remarks="Approved"),
    _row("E8", "On Duty", apply_type="OD - FD", remarks="Approved"),
    _row("E9", "Half Day Present", times=("14:00", "18:30"), apply_type="SL - SH", remarks="Approved"),
]
MAPPING = {"status_map": {s: {"kind": "PUNCHES"} for s in ("Present", "Absent", "Leave", "On Duty", "Half Day Present")},
           "apply_map": {"PL - FD": {"kind": "LEAVE", "code": "PL"}, "OD - FD": {"kind": "ON_DUTY"},
                         "SL - SH": {"kind": "HALF_DAY_LEAVE", "code": "SL"}}}


@pytest.fixture
def day_with_pocket(settings, engine, monkeypatch):
    monkeypatch.setenv("POCKET_HRMS_AUTH_TOKEN", "unit-test-token")
    with session_scope(engine) as s:
        m1.upload_files_and_send(s, settings, [("AttendanceSummary.xlsx", summary_file(CASES))], "tester")
        sync_employees(s, "t", client=_json(EMPLOYEES))
        sync_day_status(s, DAY, DAY, "t", client=_json(DAY_STATUS))
    return engine


def _statuses(s, upload_id):
    return {r.employee_code: (r.status, r.late_minutes, r.early_minutes) for r in s.query(EmployeeDay).filter_by(upload_id=upload_id)}


def test_unmapped_values_block_the_day_and_switching_on(settings, day_with_pocket):
    with session_scope(day_with_pocket) as s:
        with pytest.raises(apimode.NotReady) as e:
            apimode.compare(s, settings, DAY)
        assert "Present" in e.value.unmapped["status"] and "OD - FD" in e.value.unmapped["apply_type"]
        with pytest.raises(apimode.NotReady):
            apimode.save_config(s, {"mode": "on"}, "t")
        with pytest.raises(ValueError):
            apimode.save_config(s, {"mode": "parallel", "apply_map": {"PL - FD": {"kind": "LEAVE"}}}, "t")   # leave needs a code


def test_parallel_run_matches_the_uploaded_day_exactly(settings, day_with_pocket):
    with session_scope(day_with_pocket) as s:
        apimode.save_config(s, {"mode": "parallel", **MAPPING}, "t")
        cmp = apimode.compare(s, settings, DAY)
        files_before = s.query(DayUpload).count()
    assert cmp["agreement_pct"] == 100.0 and cmp["items"] == [] and cmp["compared"] == len(CASES) - 1
    assert cmp["build"]["applications_applied"] == 3
    with session_scope(day_with_pocket) as s:
        assert s.query(DayUpload).count() == files_before                # parallel run stores nothing


def test_build_day_from_pocket_gives_the_same_statuses_and_waits_for_approval(settings, day_with_pocket):
    with session_scope(day_with_pocket) as s:
        file_up = m1.current_upload(s, DAY)
        file_statuses = _statuses(s, file_up.upload_id)
        apimode.save_config(s, {"mode": "on", **MAPPING}, "t")
        up, report = apimode.build_day(s, settings, DAY, "t")
        assert up.data_source == "API" and up.is_current and not s.get(DayUpload, file_up.upload_id).is_current   # history kept
        assert _statuses(s, up.upload_id) == file_statuses
        from database.models.daily import MailItem
        items = s.query(MailItem).filter_by(upload_id=up.upload_id).all()
        assert not any(i.status in (mail.SENT, mail.SAVED) for i in items)                  # nothing sent: HR approves
        assert report["note"] and "Approve emails" in report["note"]


def test_pending_application_is_not_applied(settings, day_with_pocket):
    with session_scope(day_with_pocket) as s:
        sync_day_status(s, DAY, DAY, "t", client=_json(DAY_STATUS[:7] + [
            _row("E8", "On Duty", apply_type="OD - FD", remarks="Pending"), DAY_STATUS[8]]))
        apimode.save_config(s, {"mode": "on", **MAPPING}, "t")
        up, report = apimode.build_day(s, settings, DAY, "t")
        assert _statuses(s, up.upload_id)["E8"][0] == "ABSENT"            # no punch, OD not approved
        assert report["pending_applications"] == [{"code": "E8", "application": "OD - FD", "status": "Pending"}]


def test_permission_report_on_an_api_day_rebuilds_from_pocket_and_keeps_api_source(settings, day_with_pocket):
    with session_scope(day_with_pocket) as s:
        apimode.save_config(s, {"mode": "on", **MAPPING}, "t")
        apimode.build_day(s, settings, DAY, "t")
        up = m1.process_files(s, settings, [("PermissionReport.xlsx", permission_file([("E2", "13/11/2026", "09:30", "11:30", "Approved")]))], "t")
        assert up.data_source == "API" and up.permission_path
        e2 = s.query(EmployeeDay).filter_by(upload_id=up.upload_id, employee_code="E2").one()
        assert e2.late_minutes == 0 and e2.permission                    # the approved permission excused the late arrival
        assert m1.recalculate(s, settings, DAY, "t").data_source == "API"


def test_daily_job_in_api_mode_builds_without_an_inbox_file_and_sends_as_settings_say(settings, engine, monkeypatch, tmp_path):
    from daily import jobs
    from daily.settings_store import get_email_settings, save_email_settings

    monkeypatch.setenv("POCKET_HRMS_AUTH_TOKEN", "unit-test-token")
    with session_scope(engine) as s:
        sync_employees(s, "t", client=_json(EMPLOYEES))
        sync_day_status(s, DAY, DAY, "t", client=_json(DAY_STATUS))
        apimode.save_config(s, {"mode": "on", **MAPPING}, "t")
        save_email_settings(s, get_email_settings(s, settings).model_copy(update={"approval_required": True}), "t")
    inbox = tmp_path / "inbox"
    inbox.mkdir()
    out = jobs.run_daily(settings, engine, day=DAY, inbox=inbox)              # approval on: prepared, never sent
    assert out["status"] in ("SUCCESS", "PARTIAL") and out["built_from_api"]["rows"] == len(CASES) - 1
    assert out["send_mode"] == "manual"
    with session_scope(engine) as s:
        assert m1.current_upload(s, DAY).data_source == "API"
        assert not any(i.status in (mail.SENT, mail.SAVED) for i in mail.items_for(s, DAY))


def test_upload_files_still_works_as_fallback_in_api_mode(settings, day_with_pocket):
    with session_scope(day_with_pocket) as s:
        apimode.save_config(s, {"mode": "on", **MAPPING}, "t")
        apimode.build_day(s, settings, DAY, "t")
        up = m1.process_files(s, settings, [("AttendanceSummary.xlsx", summary_file(CASES))], "t", replace=True)
        assert up.data_source == "FILES"


# ------------------------------------------------------------------ payroll check
def test_payroll_check_lists_facts_to_check(settings, day_with_pocket):
    from payroll.check import check

    with session_scope(day_with_pocket) as s:
        for month, rows in (("2026-11", {"E1": 50000, "E5": 40000, "E6": None}), ("2026-12", {"E1": 50000, "E5": 40000, "E7": 30000})):
            for code, gross in rows.items():
                s.add(PocketSalary(employee_code=code, fetch_month=month, gross=gross, net_pay=gross, total_deductions=0,
                                   has_payroll=gross is not None, fetched_by="t"))
        s.flush()
        out = check(s, "2026-11", "2026-12")
    by = {r["code"]: r for r in out["employees"]}
    assert out["previous_salary_month"] == "2026-11" and out["head_office_days"] == 1
    assert "ABSENT_GROSS_UNCHANGED" in by["E5"]["checks"] and by["E5"]["gross_change"] == 0
    assert "NO_PROCESSED_PAYROLL" in by["E2"]["checks"]                 # attendance, no payroll row
    assert "MISSING_PUNCHES_OPEN" in by["E4"]["checks"]
    assert by["E1"]["checks"] == [] and by["E1"]["attendance"] == {"PRESENT": 1}
    assert "calculated" in out["note"]


def test_api_mode_endpoints_and_permissions(settings, day_with_pocket):
    from fastapi.testclient import TestClient

    from api.main import create_app

    local = settings.model_copy(update={"auth": settings.auth.model_copy(update={"mode": "none"})})
    with TestClient(create_app(local, day_with_pocket), base_url="http://localhost") as c:
        st = c.get("/api/v1/api-mode").json()
        assert st["mode"] == "off" and "Present" in st["seen"]["status"] and "OD - FD" in st["unmapped"]["apply_type"]
        bad = c.put("/api/v1/api-mode", json={"mode": "on"}, headers={"X-APIS-Request": "1"})
        assert bad.status_code == 422 and bad.json()["detail"]["unmapped"]["status"]
        ok = c.put("/api/v1/api-mode", json={"mode": "parallel", **MAPPING}, headers={"X-APIS-Request": "1"})
        assert ok.status_code == 200
        cmp = c.get("/api/v1/api-mode/compare", params={"day": DAY.isoformat()}).json()
        assert cmp["agreement_pct"] == 100.0
        assert c.post("/api/v1/api-mode/build", json={"day": DAY.isoformat()}, headers={"X-APIS-Request": "1"}).status_code == 422
        chk = c.get("/api/v1/payroll/check", params={"month": "2026-11"})
        assert chk.status_code in (200, 403)
