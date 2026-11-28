"""Phase P11: the Pocket HRMS endpoints from the vendor reference (25-Nov-2026) - Get Attendance (day status), Get Holidays
and Get Punch Status. Synthetic data shaped like the reference's samples; the real responses are confirmed on the server
with tools/pocket_hrms_probe.py before HR approves any use beyond comparison."""

from __future__ import annotations

import json
from datetime import date, datetime, timezone

import httpx
import pytest
from fastapi.testclient import TestClient

from api.main import create_app
from daily import reconcile
from daily import service as m1
from database.connection import session_scope
from database.models.daily import DayUpload
from database.models.staff import PocketChange, PocketDayStatus, PocketHoliday, PocketSyncRun
from integrations.pockethrms import autosync, daystatus
from integrations.pockethrms.auth import AuthenticationManager
from integrations.pockethrms.client import PocketHRMSClient
from integrations.pockethrms.daysync import sync_day_status, sync_holidays
from integrations.pockethrms.errors import PocketHRMSInvalidResponseError
from integrations.pockethrms.sync import sync_employees
from tests.integration.test_daily import CASES, summary_file

DAY = date(2026, 11, 13)


def _day_row(code, status="Present", apply_type="-", remarks="-", shift="General Shift", **kw):
    row = {"EmployeeCode": code, "AttendanceDate": "13/11/2026", "PlannedShift": shift, "PlannedShiftTime": "09:30 - 18:00",
           "InTime": "09:30", "OutTime": "18:05", "TotalWorkingHrs": "08:35", "CheckInLocation": "Somewhere 1", "CheckOutLocation": "-",
           "Status": status, "ReportingManagerName": "Pradeep Kumar", "ReportingManagerCode": "ho0016", "ApplyType": apply_type,
           "ApplyDate": "13/11/2026" if apply_type != "-" else "-", "Remarks": remarks, "AcceptedDate": "-", "AcceptedManagerName": "-",
           "AcceptedManagerCode": "-", "TotalWorkingDays": "1", "LeaveBalance": "16.75", "DeviceId": "D-1",
           "CheckInLongitude": "77.1", "CheckInLatitude": "28.6", "CheckOutLongitude": "-", "CheckOutLatitude": "-"}
    row.update(kw)
    return row


def _client(handler):
    return PocketHRMSClient(auth=AuthenticationManager(token="unit-test-token"), backoff_seconds=0.0,
                            transport=httpx.MockTransport(handler))


def _json(body):
    return _client(lambda r: httpx.Response(200, json=body))


# ------------------------------------------------------------------ validation
def test_day_status_reads_the_reference_fields_and_never_keeps_location_device_or_free_text():
    batch = daystatus.validate_day_status([
        _day_row("ho0218", "Half Day Present", "OD - FH", "Approved", AcceptedDate="17/11/2026", AcceptedManagerName="Pradeep Kumar"),
        _day_row("E2", remarks="Stuck in traffic near the office"),           # free text: dropped
        {"EmployeeCode": "", "AttendanceDate": "13/11/2026"}, "not a row",
    ])
    b, a = batch.records                                                  # sorted by code: E2, HO0218
    assert (a.employee_code, a.status, a.apply_type, a.apply_status, a.shift_start, a.shift_end) == \
        ("HO0218", "Half Day Present", "OD - FH", "Approved", "09:30", "18:00")
    assert a.reporting_manager_code == "HO0016" and a.accepted_date == date(2026, 11, 17)
    assert b.apply_type is None and b.apply_status is None and batch.free_text_remarks == 1 and batch.partial_skipped == 2
    stored = set(daystatus.DayStatusRecord.__dataclass_fields__)
    assert not stored & {"check_in_location", "latitude", "longitude", "device_id", "leave_balance", "remarks"}


def test_lists_may_be_wrapped_and_errors_are_reported():
    assert daystatus.unwrap_list({"Data": [1]}, endpoint_name="x") == [1]
    with pytest.raises(PocketHRMSInvalidResponseError):
        daystatus.unwrap_list({"success": False, "message": "Invalid key"}, endpoint_name="x")
    with pytest.raises(PocketHRMSInvalidResponseError):
        daystatus.unwrap_list({"foo": 1}, endpoint_name="x")
    assert daystatus.parse_punch_status(True) is True and daystatus.parse_punch_status("false") is False
    assert daystatus.parse_punch_status({"isPunchedIn": True}) is True
    with pytest.raises(PocketHRMSInvalidResponseError):
        daystatus.parse_punch_status({"a": True, "b": False})


def test_get_attendance_is_called_in_30_day_pieces_with_the_reference_parameters():
    seen = []

    def handler(r: httpx.Request):
        seen.append(dict(r.url.params))
        assert r.headers["Authorization"] == "unit-test-token" and "GetAttendance" in r.url.path
        return httpx.Response(200, json=[])
    _client(handler).day_status.fetch(date(2026, 10, 1), date(2026, 11, 13), employee_code="e1")
    assert [(p["FromDate"], p["ToDate"]) for p in seen] == [("2026-10-01", "2026-10-30"), ("2026-10-31", "2026-11-13")]
    assert seen[0]["Employeecode"] == "E1"


# ------------------------------------------------------------------ sync
def test_day_status_sync_inserts_updates_with_history_and_failure_changes_nothing(engine):
    with session_scope(engine) as s:
        out = sync_day_status(s, DAY, DAY, "t", client=_json([_day_row("E1"), _day_row("E2", "Absent")]))
        assert (out.status, out.records_inserted, out.unmatched_count) == ("SUCCESS", 2, 2)
    with session_scope(engine) as s:
        out = sync_day_status(s, DAY, DAY, "t", client=_json([_day_row("E1"), _day_row("E2", "Present", "OD - FD", "Approved")]))
        assert (out.records_updated, out.records_unchanged) == (1, 1)
        ch = s.query(PocketChange).filter_by(entity="DAY_STATUS").one()
        assert json.loads(ch.changes)["status"] == ["Absent", "Present"] and ch.day == DAY
    with session_scope(engine) as s:
        out = sync_day_status(s, DAY, DAY, "t", client=_client(lambda r: httpx.Response(401, json={"message": "Unauthorized"})))
        assert out.status == "FAILED" and out.error_kind == "AUTH_FAILED"
        assert s.query(PocketDayStatus).filter_by(employee_code="E2").one().apply_type == "OD - FD"


def test_holiday_sync_keeps_rows_no_longer_returned(engine):
    hol = [{"location": "Company", "holidayDate": "2026-01-26T00:00:00", "holidayName": "Republic Day", "isOptional": False},
           {"location": "Company", "holidayDate": "2026-03-04T00:00:00", "holidayName": "Holi", "isOptional": False},
           {"location": "Rudrapur", "holidayDate": "2026-08-15T00:00:00", "isOptional": "true"}]
    with session_scope(engine) as s:
        out = sync_holidays(s, 2026, "t", client=_json(hol))
        assert (out.status, out.records_inserted) == ("SUCCESS", 3)
        assert s.query(PocketHoliday).filter_by(location="Rudrapur").one().is_optional
    with session_scope(engine) as s:
        sync_holidays(s, 2026, "t", client=_json(hol[:1] + hol[2:]))
        holi = s.query(PocketHoliday).filter_by(name="Holi").one()
        assert holi.missing_since is not None                     # kept, not deleted
    with session_scope(engine) as s:
        out = sync_holidays(s, 2026, "t", client=_json([{"location": "Company", "holidayDate": "not a date"}]))
        assert out.status == "FAILED" and s.query(PocketHoliday).count() == 3


def test_scheduled_tick_runs_day_status_with_punches_and_holidays_once_a_day(settings, engine, monkeypatch):
    monkeypatch.setenv("POCKET_HRMS_AUTH_TOKEN", "unit-test-token")
    calls = []

    def fake_init(self, *a, **k):
        real_init(self, auth=AuthenticationManager(token="unit-test-token"), backoff_seconds=0.0,
                  transport=httpx.MockTransport(lambda r: (calls.append(r.url.path), httpx.Response(200, json=[
                      {"Code": "E1", "FName": "A", "EmpStatus": "Live"}] if "GetEmployeeMasterfiltered" in r.url.path else []))[1]))
    real_init = PocketHRMSClient.__init__
    monkeypatch.setattr(PocketHRMSClient, "__init__", fake_init)
    noon = datetime(2026, 11, 13, 6, 30, tzinfo=timezone.utc)         # 12:00 IST
    out = autosync.run_scheduled(settings, engine, now=noon)
    assert out["day_status"] == "SUCCESS" and out["holidays"] == "SUCCESS"
    assert any(p.endswith("/GetAttendance") for p in calls) and any(p.endswith("/GetHolidays") for p in calls)
    with session_scope(engine) as s:     # the real clock is used for "last success"; the next tick the same day skips holidays
        s.query(PocketSyncRun).filter_by(sync_type="HOLIDAYS").update({"finished_at": noon})
    assert autosync.run_scheduled(settings, engine, now=noon.replace(minute=45))["holidays"].startswith("skipped")


# ------------------------------------------------------------------ Module 1 day check, screens
def _staff_app(settings, engine):
    local = settings.model_copy(update={"auth": settings.auth.model_copy(update={"mode": "none"})})
    return TestClient(create_app(local, engine), base_url="http://localhost")


def test_day_check_cross_tabs_module1_against_pocket_without_changing_the_day(settings, engine):
    with session_scope(engine) as s:
        m1.upload_files_and_send(s, settings, [("AttendanceSummary.xlsx", summary_file(CASES))], "tester")
        up = s.query(DayUpload).filter_by(report_date=DAY, is_current=True).one()
        before = reconcile.reconcile_day(s, up)
        assert before["day_status"]["available"] is False
        sync_day_status(s, DAY, DAY, "t", client=_json([
            _day_row("E1"), _day_row("E2", "Present", "OD - FH", "Approved"),     # Pocket has an OD the files do not
            _day_row("E7", "Leave"),                                              # files: PL; Pocket: no application
            _day_row("E3", shift="Plant Shift A")]))
        rec = reconcile.reconcile_day(s, up)
        ds = rec["day_status"]
    assert ds["available"] and ds["checked"] == rec["employees"]
    kinds = {(i["code"], i["kind"]) for i in ds["items"]}
    assert ("E2", "APPLICATION_ONLY_IN_POCKET") in kinds and ("E7", "APPLICATION_ONLY_IN_FILE") in kinds
    assert ("E3", "SHIFT_DIFFERS") in kinds and ("E5", "NOT_IN_DAY_STATUS") in kinds
    assert sum(m["count"] for m in ds["status_matrix"]) == rec["employees"]
    assert any(m["pocket"] == "(no record)" for m in ds["status_matrix"])
    assert any(r[1] == "Day status" for r in reconcile.csv_rows(rec))


def test_staff_screens_show_pocket_manager_day_status_holidays_and_live_punch(settings, engine, monkeypatch):
    monkeypatch.setenv("POCKET_HRMS_AUTH_TOKEN", "unit-test-token")
    today = date.today()
    with session_scope(engine) as s:
        sync_employees(s, "t", client=_json([{"Code": "E1", "FName": "Asha", "Category": "Head Office", "EmpStatus": "Live"}]))
        sync_day_status(s, today, today, "t", client=_json([_day_row("E1", AttendanceDate=today.strftime("%d/%m/%Y"))]))
        sync_holidays(s, today.year, "t", client=_json([{"location": "Company", "holidayDate": f"{today.year}-01-26", "holidayName": "Republic Day"}]))
    monkeypatch.setattr("integrations.pockethrms.client.PocketHRMSClient._get_json", lambda self, url, **k: True)
    with _staff_app(settings, engine) as c:
        row = c.get("/api/v1/staff/dashboard", params={"q": "E1", "status": "ALL"}).json()["employees"][0]
        prof = c.get("/api/v1/staff/employees/E1").json()
        live = c.get("/api/v1/staff/employees/E1/punch-status").json()
        hol = c.get("/api/v1/holidays/pocket", params={"year": today.year}).json()
        sync_page = c.get("/api/v1/sync-centre").json()
    assert row["reporting_manager"] == "Pradeep Kumar (HO0016)" and row["reporting_manager_source"] == "pocket_hrms"
    assert prof["reporting_structure"]["reporting_manager_source"] == "pocket_hrms" and prof["day_status"]["status"] == "Present"
    assert live == {**live, "available": True, "punched_in": True}
    assert hol["synced"] and hol["locations"][0]["location"] == "Company"
    assert {"day_status", "holidays"} <= set(sync_page["apis"]) and sync_page["apis"]["day_status"]["core"] is False


def test_failed_new_endpoint_is_a_warning_not_a_module_failure(settings, engine, monkeypatch):
    from command_centre import service as cc

    monkeypatch.setenv("POCKET_HRMS_AUTH_TOKEN", "unit-test-token")
    with session_scope(engine) as s:
        sync_employees(s, "t", client=_json([{"Code": "E1", "FName": "A", "EmpStatus": "Live"}]))
        sync_holidays(s, 2026, "t", client=_client(lambda r: httpx.Response(404, text="Not Found")))
        summary = cc.summary(s, token_configured=True)
    m3 = next(m for m in summary["modules"] if m["module"] == "M3")
    assert m3["status"] != "fail"
    att = [a for a in summary["attention"] if a["key"] == "sync_holidays"]
    assert att and att[0]["severity"] == "warn"
