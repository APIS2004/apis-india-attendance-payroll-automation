"""The assistant's access to the HR Command Centre: read anything the user can read, propose actions the user confirms.

READ  `read_portal(path, params)` calls the application's own GET endpoints in-process, AS THE SIGNED-IN USER (their
      session cookie is forwarded), so the assistant sees exactly what that user may see on screen - permissions are
      enforced by the same routes. Downloads (Excel, PDF, payslips, previews) and the auth / AI routes are refused.
      Answers are trimmed so a reply stays inside the provider's per-minute token limits.
ACT   `propose_action(action, ...)` never runs anything. It returns a card the browser shows; only when the user clicks
      Confirm does the browser call the normal endpoint with the user's own session (permission checks, job locks and
      the audit log exactly as for the button on the Automation / Sync pages).
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from urllib.parse import urlencode

import httpx

API_PREFIX = "/api/v1"
MAX_RESULT_CHARS = 5000           # one tool result; keeps a data answer well inside Groq's tokens-per-minute limit
MAX_LIST_ITEMS = 25
MAX_STRING = 300

# GET paths the assistant may NOT read: downloads, rendered HTML, secrets and its own routes.
_DENY = re.compile(r"(excel|/days/[^/]+/dashboard|preview|attachment|archive|export|/csv|template|\.pdf|payslips|"
                   r"^/ai/|^/auth/|^/feedback/|^/usage/)", re.I)
_DENY_PARAMS = {"reveal"}         # e.g. payroll /employees/{code}?reveal=... shows masked bank details in full

# What the model is told it can read. Paths are relative to /api/v1; {..} are filled in by the model.
CATALOG = """\
Overview and data health
- /command-centre : today's KPIs - workforce, Head Office attendance, HR attention items, data health
- /command-centre/attendance?date=&status=&hod=&location=&manager= : people behind an attendance number (status e.g. ABSENT, LATE)
- /command-centre/workforce?department=&location=&hod=&category= : people behind a workforce number
- /command-centre/conflicts?kind= : data-quality conflicts between Pocket HRMS and the local masters
- /sync-centre : Pocket HRMS sync status per API, last / next run, last error, history
- /api-mode/coverage : what Pocket HRMS delivers live vs what is still manual
- /reports/sync?days= ; /reports/data-quality : sync log and open data-quality items
Head Office / Plant attendance (Module 1)
- /days : uploaded days (newest first) with attendance %, absent, late, emails
- /days/{YYYY-MM-DD} : one day in detail (insights, highlights, statuses, by HOD)
- /days/{YYYY-MM-DD}/pack?scope=ALL : the day's dashboard figures (scope ALL or HOD:<name>)
- /days/{YYYY-MM-DD}/mail : that day's emails (recipients, status: waiting, sent, held)
- /days/{YYYY-MM-DD}/permissions : permissions typed in for the day
- /days/{YYYY-MM-DD}/reconciliation : the day checked against Pocket HRMS
- /reports/attendance?from=&to=&hod=&department=&team=&manager=&status=&q= : attendance report for a date range (from/to YYYY-MM-DD)
- /reports/employee/{CODE}?from=&to= : one person's attendance day by day
- /emails : email log ; /routing : who receives which daily email ; /employees : HO routing master
- /employees/{CODE}/history : changes to one person in the routing master ; /routing/suggestions : routing from Pocket HRMS
- /jobs : scheduled jobs and their history ; /monthly ; /monthly/{YYYY-MM} : month-end reports
- /analytics/attendance?days= ; /analytics/workforce?months= : trends and forecasts
- /holidays ; /holidays/pocket?year= : holiday lists ; /settings : counting rules and email settings
Staff (Pocket HRMS)
- /staff/dashboard?q=&department=&location=&hod=&category=&status_filter=&page_size= : staff directory search (q = name or code)
- /staff/employees/{CODE}?from_date=&to_date= : one employee's profile and punches
- /staff/attendance?from_date=&to_date=&q=&department= : punches for a day or range
- /staff/sync/status ; /staff/lookups : sync state and official lists
- /staff/employees/{CODE}/punch-status : punched in right now (live)
Field Sales (Module 2, Bizom)
- /sales/days ; /sales/days/{YYYY-MM-DD} ; /sales/days/{YYYY-MM-DD}/pack ; /sales/days/{YYYY-MM-DD}/mail
- /sales/days/{YYYY-MM-DD}/pocket-exceptions : Bizom codes not matched in Pocket HRMS
- /sales/cases?start=&end=&status=&hod=&kind= : warning signs needing a check ; /sales/photos?start=&end= : selfie checks
- /sales/calibration ; /sales/learning : warning-sign calibration
- /sales/reports/attendance?start=&end=&q=&hod=&team= ; /sales/reports/employee/{CODE}?start=&end=
- /sales/staff ; /sales/routing ; /sales/staff/issues ; /sales/emails ; /sales/jobs ; /sales/monthly ; /sales/holidays ; /sales/settings
Payroll (Module 4; only for users allowed to see payroll)
- /payroll/overview ; /payroll/policy ; /payroll/employees ; /payroll/employees/{CODE}
- /payroll/runs ; /payroll/runs/{id} ; /payroll/runs/{id}/lines/{CODE}
- /payroll/salaries?month= : latest processed salary (Pocket HRMS) ; /payroll/check?month= : attendance next to pay
- /reports/expenses?from_date=&to_date= ; /reports/timesheets?from_date=&to_date= ; /reports/projects
Administration (administrators only)
- /admin/audit?action=&username= : audit log ; /admin/usage?days= : page use ; /users : users
- /db/tables ; /db/tables/{name}?q=&limit= : read-only database viewer
Dates are YYYY-MM-DD, months YYYY-MM, employee codes upper case (e.g. HO0034)."""


def _trim(value, depth: int = 0):
    """Keep the shape, cut the bulk: long lists, long strings, deep nesting."""
    if isinstance(value, dict):
        return {k: _trim(v, depth + 1) for k, v in value.items()} if depth < 6 else "{...}"
    if isinstance(value, list):
        items = [_trim(v, depth + 1) for v in value[:MAX_LIST_ITEMS]]
        if len(value) > MAX_LIST_ITEMS:
            items.append(f"... {len(value) - MAX_LIST_ITEMS} more not shown (narrow the query to see them)")
        return items
    if isinstance(value, str) and len(value) > MAX_STRING:
        return value[:MAX_STRING] + "..."
    return value


def compact(body) -> str:
    text = json.dumps(_trim(body), ensure_ascii=False, separators=(",", ":"), default=str)
    return text if len(text) <= MAX_RESULT_CHARS else text[:MAX_RESULT_CHARS] + '..."[cut: narrow the query]"'


class ReadError(ValueError):
    """Told to the model (and shown as a failed step), never raised to the browser."""


def clean_path(path: str, params: dict | None) -> str:
    p = (path or "").strip()
    if p.startswith(API_PREFIX):
        p = p[len(API_PREFIX):]
    p = p.split("?", 1)[0]
    if not p.startswith("/") or ".." in p or "//" in p or not re.fullmatch(r"[A-Za-z0-9/_\-.{}:@ ]+", p):
        raise ReadError(f"Not a portal path: {path!r}")
    if "{" in p:
        raise ReadError(f"Fill in the placeholder in {path!r}")
    if _DENY.search(p):
        raise ReadError(f"{p} is a download or a protected route; it cannot be read here")
    q = {k: v for k, v in (params or {}).items() if v not in (None, "") and k not in _DENY_PARAMS}
    return API_PREFIX + p + (("?" + urlencode({k: str(v) for k, v in q.items()})) if q else "")


@dataclass
class PortalReader:
    """GET the app's own API as the signed-in user (in-process, nothing leaves the server)."""
    app: object
    cookies: dict[str, str]
    host: str

    async def read(self, path: str, params: dict | None = None) -> tuple[int, str]:
        url = clean_path(path, params)
        transport = httpx.ASGITransport(app=self.app)
        async with httpx.AsyncClient(transport=transport, base_url=f"http://{self.host}", cookies=self.cookies,
                                     timeout=60) as client:
            r = await client.get(url, headers={"Accept": "application/json"})
        if "application/json" not in r.headers.get("content-type", ""):
            raise ReadError(f"{path} did not return data")
        body = r.json()
        if r.status_code >= 400:
            detail = body.get("detail") if isinstance(body, dict) else None
            raise ReadError(f"{path}: HTTP {r.status_code} {detail if isinstance(detail, str) else ''}".strip())
        return r.status_code, compact(body)


# --------------------------------------------------------------------------- actions (the user confirms each one)
@dataclass(frozen=True)
class ActionSpec:
    label: str
    method: str
    path: str                     # may contain {month}
    permission: str
    effect: str                   # one sentence shown on the card


ACTIONS: dict[str, ActionSpec] = {
    "pocket_sync_all": ActionSpec("Sync Pocket HRMS now (employees and attendance)", "POST", "/staff/sync",
                                  "MANAGE_EMPLOYEES", "Fetches the employee master and attendance from Pocket HRMS now."),
    "pocket_sync_employees": ActionSpec("Sync the Pocket HRMS employee master", "POST", "/staff/sync/employees",
                                        "MANAGE_EMPLOYEES", "Fetches the employee master from Pocket HRMS now."),
    "pocket_sync_day_status": ActionSpec("Sync Pocket HRMS day status", "POST", "/staff/sync/day-status",
                                         "MANAGE_EMPLOYEES", "Fetches day status, shifts and applications for the dates."),
    "pocket_sync_holidays": ActionSpec("Sync Pocket HRMS holidays", "POST", "/staff/sync/holidays",
                                       "MANAGE_EMPLOYEES", "Fetches the holiday calendar for the year."),
    "ho_daily_job": ActionSpec("Run the Head Office daily job", "POST", "/jobs/daily", "UPLOAD_AND_SEND",
                               "Processes the day from the inbox / Pocket HRMS and prepares the daily emails."),
    "ho_month_end": ActionSpec("Prepare Head Office month-end reports", "POST", "/monthly", "UPLOAD_AND_SEND",
                               "Builds the month-end summary and archive; the emails wait for approval."),
    "sales_daily_job": ActionSpec("Run the Field Sales daily job", "POST", "/sales/jobs/daily", "UPLOAD_AND_SEND",
                                  "Processes the Bizom files in the Field Sales inbox for the day."),
    "sales_month_end": ActionSpec("Prepare Field Sales month-end reports", "POST", "/sales/monthly/generate",
                                  "UPLOAD_AND_SEND", "Builds the Field Sales month-end reports; emails wait for approval."),
}


def action_card(action: str, args: dict, permissions: frozenset[str]) -> dict:
    """The card for the browser. Emails are never sent without approval unless the user explicitly asked for it."""
    spec = ACTIONS.get(action)
    if spec is None:
        raise ReadError(f"Unknown action {action!r}. Known: {', '.join(ACTIONS)}")
    day, month = args.get("report_date") or args.get("day"), args.get("month")
    body: dict = {}
    details: list[str] = []
    if action in ("pocket_sync_all", "pocket_sync_day_status"):
        for k in ("from_date", "to_date"):
            if args.get(k):
                body[k] = args[k]
        details.append(f"Dates: {body.get('from_date', 'default')} to {body.get('to_date', 'default')}")
    elif action == "pocket_sync_holidays":
        if args.get("year"):
            body["year"] = int(args["year"])
        details.append(f"Year: {body.get('year', 'this year')}")
    elif action == "ho_daily_job":
        body = {"report_date": day, "send_mode": "auto" if args.get("send_now") else "manual"}
        details += [f"Day: {day or 'yesterday'}",
                    "Emails: " + ("sent straight away" if args.get("send_now") else "wait on Approve emails")]
    elif action == "sales_daily_job":
        body = {"day": day, "send": bool(args.get("send_now"))}
        details += [f"Day: {day or 'yesterday'}",
                    "Emails: " + ("sent straight away" if args.get("send_now") else "wait on Approve emails")]
    elif action == "ho_month_end":
        if not month or not re.fullmatch(r"\d{4}-\d{2}", str(month)):
            raise ReadError("ho_month_end needs month as YYYY-MM")
        body = {"month": month, "send_mode": "manual"}
        details.append(f"Month: {month}")
    elif action == "sales_month_end":
        body = {"month": month} if month else {}
        details.append(f"Month: {month or 'previous month'}")
    return {"action": action, "label": spec.label, "effect": spec.effect, "details": details,
            "method": spec.method, "path": spec.path, "body": {k: v for k, v in body.items() if v is not None},
            "allowed": spec.permission in permissions, "permission": spec.permission}


TOOLS = [
    {"type": "function", "function": {
        "name": "read_portal",
        "description": "Read data from the APIS HR Command Centre as the signed-in user (read-only). Use a path from "
                       "the catalogue in the instructions, relative to /api/v1, with query parameters in params.",
        "parameters": {"type": "object", "properties": {
            "path": {"type": "string", "description": "e.g. /days/2026-11-29 or /staff/dashboard"},
            "params": {"type": "object", "description": "query parameters, e.g. {\"q\": \"HO0034\"}",
                       "additionalProperties": {"type": "string"}}},
            "required": ["path"]}}},
    {"type": "function", "function": {
        "name": "propose_action",
        "description": "Propose an automation action. It does NOT run: the user sees a card and must click Confirm. "
                       "Use only when the user asks to run, start, sync, prepare or schedule one of these.",
        "parameters": {"type": "object", "properties": {
            "action": {"type": "string", "enum": list(ACTIONS)},
            "report_date": {"type": "string", "description": "YYYY-MM-DD for a daily job (default yesterday)"},
            "month": {"type": "string", "description": "YYYY-MM for month-end"},
            "from_date": {"type": "string"}, "to_date": {"type": "string"},
            "year": {"type": "integer"},
            "send_now": {"type": "boolean", "description": "true only if the user explicitly asked to send emails now"}},
            "required": ["action"]}}},
]


# With query_data available, the model only needs the pages that hold COMPUTED or LIVE information the tables do not.
CATALOG_SHORT = """\
- /command-centre : today's KPIs, HR attention items, data health (computed)
- /command-centre/conflicts : data-quality conflicts Pocket HRMS vs local masters
- /sync-centre : sync status per Pocket HRMS API, next run, last error ; /api-mode/coverage : what is API vs manual
- /days/{YYYY-MM-DD} : one HO day's insights and highlights ; /days/{YYYY-MM-DD}/mail : that day's email plan
- /jobs : scheduled job times and history ; /sales/jobs ; /monthly ; /sales/monthly
- /analytics/attendance?days= ; /analytics/sales?days= ; /analytics/workforce?months= : trends and forecasts
- /staff/employees/{CODE}/punch-status : punched in right now (live from Pocket HRMS)
- /reports/timesheets?from_date=&to_date= ; /reports/projects ; /reports/expenses?from_date=&to_date= (live Pocket HRMS)
- /payroll/overview ; /payroll/check?month= ; /payroll/policy (payroll users only)
- /settings ; /sales/settings : counting rules and email settings ; /holidays : HR's holiday list"""
