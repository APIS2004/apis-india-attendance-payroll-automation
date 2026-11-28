"""The server-side Pocket HRMS probe prints structure only: never values, names or the token."""

from __future__ import annotations

import json

from tools import pocket_hrms_probe as probe

RECORDS = [
    {"EmpCode": "HO0034", "EmpName": "Ravi Kumar", "Email": "ravi.kumar@example.com", "DOJ": "01-04-2019", "Status": "Active",
     "Mobile": "9876543210", "Dept": {"Name": "Finance"}},
    {"EmpCode": "HO0077", "EmpName": "Asha Rani", "Email": None, "DOJ": "15-06-2021", "Status": "Active", "Mobile": "",
     "Dept": {"Name": "HR"}},
]


def run(body) -> str:
    out: list[str] = []
    probe.summarize(json.dumps(body).encode(), out)
    return "\n".join(out)


def test_values_never_appear_in_the_summary():
    text = run({"success": True, "data": RECORDS})
    for secret in ("Ravi", "Kumar", "Asha", "ravi.kumar", "Finance", "9876543210", "HO0034", "01-04-2019", "Active"):
        assert secret not in text, secret
    assert "EmpCode" in text and "UNIQUE" in text and "records: 2" in text
    assert "'AA9999'" in text and "'99-99-9999'" in text          # masked code / date shapes only


def test_short_names_get_no_shape():
    text = run([{"FirstName": "Ravi"}, {"FirstName": "Asha"}])
    assert "shapes" not in text


def test_status_and_paging_keys_are_shown_but_data_keys_are_not():
    text = run({"success": False, "message": "Authorization is required.", "secretField": "x-value"})
    assert "Authorization is required." in text and "x-value" not in text


def test_token_is_read_from_env_file_and_never_printed(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv(probe.TOKEN_VAR, raising=False)
    env = tmp_path / ".env"
    env.write_text("APP_ENV=production\n# POCKET_HRMS_AUTH_TOKEN=commented\nPOCKET_HRMS_AUTH_TOKEN=abc/DEF+123=\n", encoding="utf-8")
    assert probe.read_token(str(env)) == "abc/DEF+123="

    def fake_urlopen(req, timeout):
        assert req.get_header("Authorization") == "abc/DEF+123=" and req.get_method() == "GET"

        class R:
            status, headers = 200, {"Content-Type": "application/json"}

            def read(self, n):
                return b"[]"

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False
        return R()

    monkeypatch.setattr(probe.urllib.request, "urlopen", fake_urlopen)
    assert probe.main(["employee", "--env-file", str(env)]) == 0
    printed = capsys.readouterr().out
    assert "abc/DEF+123=" not in printed and "length 12" in printed and "HTTP 200" in printed


def test_invalid_json_is_reported_not_crashed():
    out: list[str] = []
    probe.summarize(b"<html>error</html>", out)
    assert "NOT valid JSON" in out[0] and "error" not in out[0]


def test_values_option_shows_only_category_fields_and_status_remarks(monkeypatch):
    monkeypatch.setitem(probe.VALUES, "on", True)
    monkeypatch.setitem(probe.VALUES, "all", False)
    text = run([{"EmployeeCode": "ho0218", "ReportingManagerName": "Pradeep Kumar", "Status": "Half Day Present", "ApplyType": "OD - FH",
                 "Remarks": "Approved"},
                {"EmployeeCode": "ho0219", "ReportingManagerName": "Pradeep Kumar", "Status": "Absent", "ApplyType": "-",
                 "Remarks": "went to the doctor at 4"}])
    assert "Half Day Present" in text and "OD - FH" in text and "'Approved': 1" in text and "(other text)" in text
    for secret in ("Pradeep", "doctor", "ho0218"):
        assert secret not in text, secret


def test_new_endpoints_and_only_safe_headers(capsys):
    assert {"day-status", "holidays", "punch-status", "employee-sp", "employee-config"} <= set(probe.ENDPOINTS)
    import pytest
    with pytest.raises(SystemExit):
        probe.main(["employee-sp", "--header", "Authorization=x"])
    assert "--header must be" in capsys.readouterr().err


def test_sensitive_and_write_endpoints_are_never_reachable():
    assert not probe.BLOCKED & set(probe.ENDPOINTS.values())
    assert probe.STAGING_BASE.startswith("https://essapistaging.pockethrms.com/")
