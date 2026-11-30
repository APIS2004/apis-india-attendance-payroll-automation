"""The screens of the APIS HR Command Centre, in menu order, each shown only to users with its permission.

Eight sections (one application shell for all four modules). Every page's URL is kept from before:
Module 1 pages live at /<slug>, Module 2 pages under /sales/..., so bookmarks and email links keep working.
"""

from __future__ import annotations

from dataclasses import dataclass

from security.authorization import has_permission
from security.permissions import Perm, Principal

OVERVIEW = "Overview"
M1 = "Attendance Automation"
M2 = "Sales Attendance"
M3 = "Staff & Attendance"
M4 = "Payroll Management"
SYNC = "Data Synchronization"
REPORTS = "Reports"
SETTINGS = "Settings"
ADMIN = "Administration"
SECTIONS = (OVERVIEW, M1, M2, M3, M4, SYNC, REPORTS, ADMIN, SETTINGS)


@dataclass(frozen=True)
class PageSpec:
    section: str
    title: str
    slug: str
    permission: Perm
    implemented: bool = True
    phase: int | None = None
    path: str | None = None          # web route; default /<slug>
    hidden: bool = False             # routable (deep links) but not listed in the menu


PAGES: tuple[PageSpec, ...] = (
    PageSpec(OVERVIEW, "Command Centre", "command-centre", Perm.VIEW_INSIGHTS),
    # Module 1 - Head Office attendance automation (Pocket HRMS exports)
    PageSpec(M1, "Daily overview", "home", Perm.VIEW_INSIGHTS),
    PageSpec(M1, "Upload", "upload", Perm.UPLOAD_AND_SEND),
    PageSpec(M1, "Insights", "insights", Perm.VIEW_INSIGHTS),
    PageSpec(M1, "Approve emails", "mail", Perm.VIEW_INSIGHTS),
    PageSpec(M1, "Automation", "automation", Perm.VIEW_INSIGHTS),
    PageSpec(M1, "Routing master", "employees", Perm.VIEW_INSIGHTS),
    PageSpec(M1, "API mode (Pocket HRMS)", "api-mode", Perm.VIEW_INSIGHTS),
    # Module 2 - field sales attendance (Bizom 20447 / 4218 / 6472)
    PageSpec(M2, "Overview", "sales", Perm.VIEW_INSIGHTS, path="/sales"),
    PageSpec(M2, "Upload centre", "sales-upload", Perm.UPLOAD_AND_SEND, path="/sales/upload"),
    PageSpec(M2, "Day insights", "sales-day", Perm.VIEW_INSIGHTS, path="/sales/day"),
    PageSpec(M2, "Approve emails", "sales-mail", Perm.VIEW_INSIGHTS, path="/sales/mail"),
    PageSpec(M2, "Needs checking", "sales-cases", Perm.VIEW_INSIGHTS, path="/sales/cases"),
    PageSpec(M2, "Calibration review", "sales-calibration", Perm.VIEW_INSIGHTS, path="/sales/calibration"),
    PageSpec(M2, "Selfie checks", "sales-photos", Perm.VIEW_INSIGHTS, path="/sales/photos"),
    PageSpec(M2, "Day map", "sales-map", Perm.VIEW_INSIGHTS, path="/sales/map", hidden=True),
    PageSpec(M2, "Sales staff & routing", "sales-staff", Perm.VIEW_INSIGHTS, path="/sales/staff"),
    PageSpec(M2, "Routing check", "sales-routing", Perm.VIEW_INSIGHTS, path="/sales/routing"),
    PageSpec(M2, "Automation", "sales-automation", Perm.VIEW_INSIGHTS, path="/sales/automation"),
    # Module 3 - central workforce data (Pocket HRMS API)
    PageSpec(M3, "Staff directory", "staff-management", Perm.VIEW_INSIGHTS),
    # Module 4 - reserved: no payroll processing until APIS approves rules and data
    PageSpec(M4, "Payroll", "payroll", Perm.VIEW_INSIGHTS, implemented=False),
    PageSpec(M4, "Latest salary (Pocket HRMS)", "payroll-salary", Perm.VIEW_PAYROLL, path="/payroll/salary"),
    PageSpec(M4, "Payroll check", "payroll-check", Perm.VIEW_PAYROLL, path="/payroll/check"),
    PageSpec(SYNC, "Sync centre", "sync-centre", Perm.VIEW_INSIGHTS),
    PageSpec(REPORTS, "Analytics & forecast", "analytics", Perm.VIEW_INSIGHTS),
    PageSpec(REPORTS, "Attendance report", "reports", Perm.VIEW_INSIGHTS),
    PageSpec(REPORTS, "Employee report", "employee-report", Perm.VIEW_INSIGHTS),
    PageSpec(REPORTS, "Email log", "emails", Perm.VIEW_INSIGHTS),
    PageSpec(REPORTS, "Sales attendance report", "sales-report", Perm.VIEW_INSIGHTS, path="/sales/report"),
    PageSpec(REPORTS, "Sales employee report", "sales-employee", Perm.VIEW_INSIGHTS, path="/sales/employee"),
    PageSpec(REPORTS, "Sales email log", "sales-emails", Perm.VIEW_INSIGHTS, path="/sales/emails"),
    PageSpec(REPORTS, "Data sync & quality", "data-reports", Perm.VIEW_INSIGHTS),
    PageSpec(REPORTS, "Timesheets & projects", "timesheets", Perm.VIEW_INSIGHTS),
    PageSpec(REPORTS, "Expense claims", "expenses", Perm.VIEW_PAYROLL),
    PageSpec(SETTINGS, "Head Office settings", "settings", Perm.MANAGE_SETTINGS),
    PageSpec(SETTINGS, "Sales settings", "sales-settings", Perm.MANAGE_SETTINGS, path="/sales/settings"),
    PageSpec(ADMIN, "Users", "users", Perm.ADMIN_USERS),
    PageSpec(ADMIN, "Audit log", "audit-log", Perm.ADMIN_USERS),
    PageSpec(ADMIN, "Page use", "page-use", Perm.ADMIN_USERS),
    PageSpec(ADMIN, "Database", "database", Perm.MANAGE_SETTINGS),
)


def visible_pages(principal: Principal | None) -> list[PageSpec]:
    return [p for p in PAGES if has_permission(principal, p.permission)]
