"""One Attendance Automation module: HO/Plant and Sales share menu entries; every page and URL stays separate."""

from __future__ import annotations

from collections import Counter, defaultdict

from fastapi.testclient import TestClient

from api.main import create_app
from api.navigation import ATTENDANCE, ENTRIES, FS, HO, PAGES, SECTIONS


def menu(pages):
    """What the sidebar shows: one item per entry (or per page without an entry), hidden pages left out."""
    return list(dict.fromkeys(p.entry or p.slug for p in pages if not p.hidden))


def test_one_attendance_module_with_the_nine_requested_entries():
    assert "Sales Attendance" not in SECTIONS and "Staff & Attendance" not in SECTIONS and ATTENDANCE in SECTIONS
    att = [p for p in PAGES if p.section == ATTENDANCE]
    assert menu(att) == ["att-overview", "att-upload", "att-insights", "att-mail", "att-automation", "att-routing",
                         "api-mode", "att-review", "att-staff"]
    titles = [ENTRIES.get(k, "API mode (Pocket HRMS)") for k in menu(att)]
    assert titles == ["Daily overview", "Data upload", "Insights", "Approve emails", "Automation", "Routing master",
                      "API mode (Pocket HRMS)", "Review", "Staff & routing"]
    assert len(menu(PAGES)) == 30 and len(PAGES) == 45          # +4 Module 4 payroll pages (run, master, payslips, policy)


def test_every_shared_entry_is_consistent():
    by_entry = defaultdict(list)
    for p in PAGES:
        if p.entry:
            by_entry[p.entry].append(p)
    assert set(by_entry) == set(ENTRIES)
    for key, pages in by_entry.items():
        assert len({p.section for p in pages}) == 1, key
        assert all(p.side in (HO, FS) for p in pages), key
        for side, n in Counter(p.side for p in pages).items():
            tabs = [p.tab for p in pages if p.side == side]
            assert (n == 1) or (None not in tabs and len(set(tabs)) == n), (key, side, tabs)


def test_both_sides_where_the_job_is_the_same_and_review_tabs():
    entry = {p.slug: p.entry for p in PAGES}
    for ho, fs in [("home", "sales"), ("upload", "sales-upload"), ("insights", "sales-day"), ("mail", "sales-mail"),
                   ("automation", "sales-automation"), ("employees", "sales-routing"), ("staff-management", "sales-staff"),
                   ("reports", "sales-report"), ("employee-report", "sales-employee"), ("emails", "sales-emails"),
                   ("settings", "sales-settings")]:
        assert entry[ho] == entry[fs] is not None, (ho, fs)
    review = [p for p in PAGES if p.entry == "att-review"]
    assert [p.tab for p in review] == ["Needs checking", "Calibration review", "Selfie checks"]
    labels = {p.slug: p.side_label for p in PAGES}
    assert (labels["upload"], labels["sales-upload"]) == ("Pocket HRMS", "Bizom")
    assert (labels["insights"], labels["sales-day"]) == ("HO/Plant", "Sales")
    paths = {p.slug: p.path or f"/{p.slug}" for p in PAGES}
    assert len(set(paths.values())) == len(paths)                 # no URL lost or shared


def test_auth_me_sends_entry_side_label_and_tab(settings, engine, tmp_path):
    with TestClient(create_app(settings, engine, frontend_dist=tmp_path / "no-dist")) as c:   # no-login mode: local admin
        nav = {p["slug"]: p for p in c.get("/api/v1/auth/me").json()["navigation"]}
    m = nav["sales-upload"]
    assert (m["entry"], m["entry_title"], m["side"], m["side_label"], m["tab"]) == ("att-upload", "Data upload", "FS", "Bizom", None)
    assert (nav["sales-photos"]["entry_title"], nav["sales-photos"]["tab"]) == ("Review", "Selfie checks")
    assert nav["api-mode"]["entry"] is None and nav["sales-map"]["hidden"] is True
