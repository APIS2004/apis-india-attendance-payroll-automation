"""End-to-end, opt-in: real Chrome + the real Selenium code (sales.bizom_fetch) against a local mock of reports.bizom.in
(tests/integration/mock_bizom.py), then the portal's own daily job on a test database. Needs Google Chrome:

    set BIZOM_E2E=1   (and, if Selenium Manager cannot fetch a driver, BIZOM_CHROMEDRIVER=<path to chromedriver>)
    pytest tests/integration/test_sales_bizom_fetch_e2e.py -s

Takes ~2 minutes (the mock prepares 4218 in the background, as Bizom does, so the Recent Downloads path is used).
"""
import os

import pytest

from tests.integration import mock_bizom
from tests.integration import test_sales as ts  # noqa: E402
from tests.integration.test_sales import staffed  # noqa: F401,E402

from sales import bizom_fetch as bf, jobs  # noqa: E402
from daily.jobs import yesterday_ist  # noqa: E402


@pytest.mark.skipif(os.environ.get("BIZOM_E2E") != "1", reason="opt-in: set BIZOM_E2E=1 (needs Google Chrome)")
def test_end_to_end(settings, staffed, monkeypatch, tmp_path):
    y = yesterday_ist().isoformat()
    files = {"20447": ts.attendance_csv(), "6472": ts.eod_csv(), "4218": ts.calls_csv()}
    monkeypatch.setattr(mock_bizom, "csv_for", lambda rid, d: files[rid].decode("utf-8-sig").replace(ts.D, d.isoformat()))
    srv = mock_bizom.serve(8765)
    monkeypatch.setattr(bf, "BASE_URL", "http://127.0.0.1:8765")
    monkeypatch.setenv("BIZOM_USERNAME", mock_bizom.USER)
    monkeypatch.setenv("BIZOM_PASSWORD", mock_bizom.PASS)
    if os.name != "nt":
        monkeypatch.setenv("BIZOM_CHROME_ARGS", os.environ.get("BIZOM_CHROME_ARGS") or "--no-sandbox --disable-dev-shm-usage")
    monkeypatch.setattr(jobs, "_alert", lambda *a: "alert")
    try:
        f = jobs.fetch_bizom(settings, staffed)
    finally:
        srv.shutdown()
    print("\nFETCH:", f)
    print("MOCK LOG:", mock_bizom.LOG)
    assert f["ok"], f
    inbox = jobs.inbox_dir(settings)
    print("INBOX:", sorted(p.name for p in inbox.iterdir()))
    assert all(("download" in e[0] or e[0] == "queued") and e[2] == e[3] == y for e in mock_bizom.LOG if e[0] in ("download", "queued"))
    r = jobs.run_daily(settings, staffed, trigger="TEST", actor="tester")
    print("DAILY:", {k: r.get(k) for k in ("status", "processed", "people", "emails", "problem", "incomplete")})
    assert r["status"] in ("SUCCESS", "PARTIAL") and not r.get("incomplete"), r
    assert sorted(r["processed"]) == sorted(f"bizom_{i}_{y}.csv" for i in ("20447", "4218", "6472"))
    assert not any(inbox.iterdir())          # complete day: raw files deleted from the inbox
