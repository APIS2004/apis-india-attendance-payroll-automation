"""Automatic Bizom download: the checks around the browser steps (no Chrome, no network). Synthetic rows only."""

from __future__ import annotations

import io
import zipfile
from datetime import date

import pytest

from sales import bizom_fetch as bf
from sales import jobs

DAY = date(2026, 12, 20)
ATT = "Date,Emp Id,Emp Name,Status,Attendance Time,Time Spent In Market\n2026-12-20,SL00157,A B,Present,09:10:00,300\n"
CALLS = "Call_Start_Date,EMP_Id,Call_ID,Call_Start_Time,Distance_Variance(Mtrs)\n2026-12-20,SL00157,1,10:00:00,5\n"


def zipped(name: str, text: str, extra: dict[str, str] | None = None) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr(name, text)
        for k, v in (extra or {}).items():
            zf.writestr(k, v)
    return buf.getvalue()


def test_range_must_be_t1_at_both_ends():
    assert bf.range_text_matches(" 2026-12-20 to 2026-12-20 ", DAY)
    assert not bf.range_text_matches("2026-12-21 to 2026-12-21", DAY)       # picker still on Today
    assert not bf.range_text_matches("2026-12-14 to 2026-12-20", DAY)       # Last 7 Days
    assert not bf.range_text_matches("", DAY)


def test_unpack_reads_the_single_csv_in_memory():
    name, data = bf.unpack("CallVarianceReport-1797831879-9c3cd2e.csv.zip", zipped("../../evil/CallVariance.csv", CALLS))
    assert name == "CallVariance.csv" and data.decode() == CALLS                # no folders from the archive are used
    assert bf.unpack("Attendancereport-1.csv", b"x") == ("Attendancereport-1.csv", b"x")


def test_unpack_refuses_odd_archives():
    with pytest.raises(bf.FetchError):
        bf.unpack("r.csv.zip", zipped("a.csv", CALLS, {"b.csv": CALLS}))
    with pytest.raises(bf.FetchError):
        bf.unpack("r.csv.zip", b"not a zip")


def test_check_file_needs_the_right_report_and_date():
    bf.check_file("20447", "a.csv", ATT.encode(), DAY)
    bf.check_file("4218", "c.csv", CALLS.encode(), DAY)                         # Bizom's 4218 = Call Variance
    with pytest.raises(bf.FetchError, match="not the Attendance And EOD"):
        bf.check_file("6472", "c.csv", CALLS.encode(), DAY)
    with pytest.raises(bf.FetchError, match="not 19-Dec-2026"):
        bf.check_file("20447", "a.csv", ATT.encode(), date(2026, 12, 19))


def test_credentials_only_from_env():
    assert bf.credentials({}) is None
    assert bf.credentials({"BIZOM_USERNAME": "u", "BIZOM_PASSWORD": ""}) is None
    assert bf.credentials({"BIZOM_USERNAME": " u ", "BIZOM_PASSWORD": "p"}) == ("u", "p")


def test_refuses_other_days_and_missing_credentials_before_starting_chrome(tmp_path, monkeypatch):
    monkeypatch.setattr(bf, "_driver", lambda *a: pytest.fail("Chrome must not start"))
    monkeypatch.setattr("daily.jobs.yesterday_ist", lambda: DAY)
    with pytest.raises(bf.FetchError, match="Only yesterday"):
        bf.fetch_yesterday(tmp_path, day=date(2026, 12, 18), env={"BIZOM_USERNAME": "u", "BIZOM_PASSWORD": "p"})
    with pytest.raises(bf.FetchError, match="BIZOM_USERNAME"):
        bf.fetch_yesterday(tmp_path, env={})


def test_one_report_failing_does_not_stop_the_others(tmp_path, monkeypatch):
    class Drv:
        def quit(self):
            pass

    def fake_fetch(drv, rid, day, work):
        if rid == "6472":
            raise bf.FetchError("report 6472: Bizom did not produce the file within 10 minutes.")
        return "x.csv", (ATT if rid == "20447" else CALLS).encode()

    monkeypatch.setattr("daily.jobs.yesterday_ist", lambda: DAY)
    monkeypatch.setattr(bf, "_driver", lambda *a: Drv())
    monkeypatch.setattr(bf, "login", lambda *a: None)
    monkeypatch.setattr(bf, "fetch_report", fake_fetch)
    res = bf.fetch_yesterday(tmp_path, env={"BIZOM_USERNAME": "u", "BIZOM_PASSWORD": "p"})
    assert res.saved == {"20447": "bizom_20447_2026-12-20.csv", "4218": "bizom_4218_2026-12-20.csv"}
    assert "6472" in res.failed and not res.ok
    assert sorted(p.name for p in tmp_path.iterdir()) == ["bizom_20447_2026-12-20.csv", "bizom_4218_2026-12-20.csv"]


def test_job_alerts_hr_and_never_raises(tmp_path, monkeypatch):
    sent = []
    monkeypatch.setattr(jobs, "inbox_dir", lambda s: tmp_path)
    monkeypatch.setattr(jobs, "_alert", lambda settings, engine, subject, body: sent.append((subject, body)) or "sent")
    monkeypatch.setattr(bf, "fetch_yesterday", lambda *a, **k: (_ for _ in ()).throw(bf.FetchError("Bizom asked for an OTP")))
    res = jobs.fetch_bizom(None, None)
    assert not res["ok"] and res["failed"] == {"all": "Bizom asked for an OTP"} and res["alert"] == "sent"
    assert "Bizom download problem" in sent[0][0] and "OTP" in sent[0][1]
