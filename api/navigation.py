"""The screens of the APIS HR Command Centre, in menu order, each shown only to users with its permission.

Eight sections (one application shell for all four modules). Every page's URL is kept from before:
Head Office pages live at /<slug>, Field Sales pages under /sales/..., so bookmarks and email links keep working.

Head Office (Module 1) and Field Sales (Module 2) form ONE section, "Attendance Automation". Where both do the same
job, their pages share one menu ENTRY: the menu shows the entry once, and the page frame shows a
Head Office | Field Sales switch (`side`) and, where one side has several views, tabs (`tab`).
The pages, their data, rules and emails stay separate; only the menu and the frame around a page are shared.
"""

from __future__ import annotations

from dataclasses import dataclass

from security.authorization import has_permission
from security.permissions import Perm, Principal

OVERVIEW = "Overview"
ATTENDANCE = "Attendance Automation"      # Module 1 (Head Office) + Module 2 (Field Sales)
M1 = M2 = ATTENDANCE                       # old names, kept for imports
M3 = ATTENDANCE                            # Staff directory now sits in Attendance Automation
M4 = "Payroll Management"
SYNC = "Data Synchronization"
REPORTS = "Reports"
SETTINGS = "Settings"
ADMIN = "Administration"
SECTIONS = (OVERVIEW, ATTENDANCE, M4, SYNC, REPORTS, ADMIN, SETTINGS)

HO, FS = "HO", "FS"

# Menu entries shared by several pages: key -> the title shown in the menu.
ENTRIES = {
    "att-overview": "Daily overview",
    "att-upload": "Data upload",
    "att-insights": "Insights",
    "att-mail": "Approve emails",
    "att-automation": "Automation",
    "att-routing": "Routing master",
    "att-review": "Review",
    "att-staff": "Staff & routing",
    "rep-attendance": "Attendance report",
    "rep-employee": "Employee report",
    "rep-emails": "Email log",
    "settings": "Settings",
}

# What the switch says on each side; an entry may name its sides differently (Data upload: by data source).
SIDE_LABELS = {HO: "HO/Plant", FS: "Sales"}
ENTRY_SIDE_LABELS = {"att-upload": {HO: "Pocket HRMS", FS: "Bizom"}}


def side_label(entry: str | None, side: str | None) -> str | None:
    if not side:
        return None
    return ENTRY_SIDE_LABELS.get(entry or "", {}).get(side) or SIDE_LABELS[side]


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
    entry: str | None = None         # menu entry shared with other pages (key of ENTRIES); None = its own entry
    side: str | None = None          # HO or FS: which workforce the page is for (the switch in the page frame)
    tab: str | None = None           # tab label inside its entry and side, when that side has several views

    @property
    def entry_title(self) -> str | None:
        return ENTRIES.get(self.entry) if self.entry else None

    @property
    def side_label(self) -> str | None:
        return side_label(self.entry, self.side)


PAGES: tuple[PageSpec, ...] = (
    PageSpec(OVERVIEW, "Command Centre", "command-centre", Perm.VIEW_INSIGHTS),
    # Attendance Automation: Head Office / Plant (Pocket HRMS) and Field Sales (Bizom 20447 / 4218 / 6472) in one menu
    PageSpec(ATTENDANCE, "Daily overview", "home", Perm.VIEW_INSIGHTS, entry="att-overview", side=HO),
    PageSpec(ATTENDANCE, "Field Sales overview", "sales", Perm.VIEW_INSIGHTS, path="/sales", entry="att-overview", side=FS),
    PageSpec(ATTENDANCE, "Upload", "upload", Perm.UPLOAD_AND_SEND, entry="att-upload", side=HO),
    PageSpec(ATTENDANCE, "Upload centre", "sales-upload", Perm.UPLOAD_AND_SEND, path="/sales/upload", entry="att-upload",
             side=FS),
    PageSpec(ATTENDANCE, "Insights", "insights", Perm.VIEW_INSIGHTS, entry="att-insights", side=HO),
    PageSpec(ATTENDANCE, "Day insights", "sales-day", Perm.VIEW_INSIGHTS, path="/sales/day", entry="att-insights", side=FS),
    PageSpec(ATTENDANCE, "Approve emails", "mail", Perm.VIEW_INSIGHTS, entry="att-mail", side=HO),
    PageSpec(ATTENDANCE, "Approve emails (Field Sales)", "sales-mail", Perm.VIEW_INSIGHTS, path="/sales/mail",
             entry="att-mail", side=FS),
    PageSpec(ATTENDANCE, "Automation", "automation", Perm.VIEW_INSIGHTS, entry="att-automation", side=HO),
    PageSpec(ATTENDANCE, "Field Sales automation", "sales-automation", Perm.VIEW_INSIGHTS, path="/sales/automation",
             entry="att-automation", side=FS),
    PageSpec(ATTENDANCE, "Routing master", "employees", Perm.VIEW_INSIGHTS, entry="att-routing", side=HO),
    PageSpec(ATTENDANCE, "Routing check", "sales-routing", Perm.VIEW_INSIGHTS, path="/sales/routing",
             entry="att-routing", side=FS),
    PageSpec(ATTENDANCE, "API mode (Pocket HRMS)", "api-mode", Perm.VIEW_INSIGHTS),
    PageSpec(ATTENDANCE, "API mode settings", "api-mode-settings", Perm.VIEW_INSIGHTS, path="/api-mode/settings", hidden=True),
    PageSpec(ATTENDANCE, "Needs checking", "sales-cases", Perm.VIEW_INSIGHTS, path="/sales/cases", entry="att-review",
             side=FS, tab="Needs checking"),
    PageSpec(ATTENDANCE, "Calibration review", "sales-calibration", Perm.VIEW_INSIGHTS, path="/sales/calibration",
             entry="att-review", side=FS, tab="Calibration review"),
    PageSpec(ATTENDANCE, "Selfie checks", "sales-photos", Perm.VIEW_INSIGHTS, path="/sales/photos", entry="att-review",
             side=FS, tab="Selfie checks"),
    PageSpec(ATTENDANCE, "Day map", "sales-map", Perm.VIEW_INSIGHTS, path="/sales/map", hidden=True, side=FS),
    PageSpec(ATTENDANCE, "Staff directory", "staff-management", Perm.VIEW_INSIGHTS, entry="att-staff", side=HO),
    PageSpec(ATTENDANCE, "Sales staff & routing", "sales-staff", Perm.VIEW_INSIGHTS, path="/sales/staff",
             entry="att-staff", side=FS),
    # Module 4 - payroll (salary figures: VIEW_PAYROLL only). Payslips go to employees only under an APIS-approved policy.
    PageSpec(M4, "Payroll dashboard", "payroll", Perm.VIEW_PAYROLL),
    PageSpec(M4, "Payroll run", "payroll-run", Perm.VIEW_PAYROLL, path="/payroll/run"),
    PageSpec(M4, "Salary master", "payroll-master", Perm.VIEW_PAYROLL, path="/payroll/master"),
    PageSpec(M4, "Payslip sharing", "payroll-payslips", Perm.VIEW_PAYROLL, path="/payroll/payslips"),
    PageSpec(M4, "Payroll policy", "payroll-policy", Perm.VIEW_PAYROLL, path="/payroll/policy"),
    PageSpec(M4, "Latest salary (Pocket HRMS)", "payroll-salary", Perm.VIEW_PAYROLL, path="/payroll/salary"),
    PageSpec(M4, "Payroll check", "payroll-check", Perm.VIEW_PAYROLL, path="/payroll/check"),
    PageSpec(SYNC, "Sync centre", "sync-centre", Perm.VIEW_INSIGHTS),
    PageSpec(REPORTS, "Analytics & forecast", "analytics", Perm.VIEW_INSIGHTS),
    PageSpec(REPORTS, "Attendance report", "reports", Perm.VIEW_INSIGHTS, entry="rep-attendance", side=HO),
    PageSpec(REPORTS, "Sales attendance report", "sales-report", Perm.VIEW_INSIGHTS, path="/sales/report",
             entry="rep-attendance", side=FS),
    PageSpec(REPORTS, "Employee report", "employee-report", Perm.VIEW_INSIGHTS, entry="rep-employee", side=HO),
    PageSpec(REPORTS, "Sales employee report", "sales-employee", Perm.VIEW_INSIGHTS, path="/sales/employee",
             entry="rep-employee", side=FS),
    PageSpec(REPORTS, "Email log", "emails", Perm.VIEW_INSIGHTS, entry="rep-emails", side=HO),
    PageSpec(REPORTS, "Sales email log", "sales-emails", Perm.VIEW_INSIGHTS, path="/sales/emails", entry="rep-emails",
             side=FS),
    PageSpec(REPORTS, "Data sync & quality", "data-reports", Perm.VIEW_INSIGHTS),
    PageSpec(REPORTS, "Timesheets & projects", "timesheets", Perm.VIEW_INSIGHTS),
    PageSpec(REPORTS, "Expense claims", "expenses", Perm.VIEW_PAYROLL),
    PageSpec(SETTINGS, "Head Office settings", "settings", Perm.MANAGE_SETTINGS, entry="settings", side=HO),
    PageSpec(SETTINGS, "Sales settings", "sales-settings", Perm.MANAGE_SETTINGS, path="/sales/settings", entry="settings",
             side=FS),
    PageSpec(ADMIN, "Users", "users", Perm.ADMIN_USERS),
    PageSpec(ADMIN, "Audit log", "audit-log", Perm.ADMIN_USERS),
    PageSpec(ADMIN, "Page use", "page-use", Perm.ADMIN_USERS),
    PageSpec(ADMIN, "Database", "database", Perm.MANAGE_SETTINGS),
)


def visible_pages(principal: Principal | None) -> list[PageSpec]:
    return [p for p in PAGES if has_permission(principal, p.permission)]
