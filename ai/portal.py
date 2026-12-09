"""APISIQ's access to the HR Command Centre pages: read what the user can read. Nothing else: APISIQ never runs a job,
changes data or sends an email (no action tool exists; read_portal issues GET requests only).

READ  `read_portal(path, params)` calls the application's own GET endpoints in-process, AS THE SIGNED-IN USER (their
      session cookie is forwarded), so the assistant sees exactly what that user may see on screen - permissions are
      enforced by the same routes. Downloads (Excel, PDF, payslips, previews) and the auth / AI routes are refused.
      Answers are trimmed so a reply stays inside the provider's per-minute token limits.
ALLOW Every GET page of the application under /api/v1 can be read (since 09-Dec-2026: complete application access),
      taken from the app's own route table, so a new page is readable without a change here. The routes still apply
      the user's own permissions. Downloads, rendered HTML, the sign-in and AI routes are never readable, and nothing
      but GET is ever sent. The catalogues below tell the model what the main pages hold.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import datetime, timedelta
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
Live now (Pocket HRMS, today)
- /command-centre/live : who is in, late, absent right now ; /command-centre/live/people?status= : the people behind it
- /command-centre/people-events?days= : joiners, leavers and changes ; /staff/employees/{CODE}/punch-status
History (past days and months)
- /command-centre/history?days= ; /command-centre/module-history?days= : KPIs per past day, per module
- /analytics/scopes ; /overview ; /routing/map ; /routing/from-pocket ; /api-mode ; /api-mode/compare?date=
- /sales/geo/{YYYY-MM-DD} ; /sales/map/{YYYY-MM-DD}/{CODE} ; /sales/monthly/{YYYY-MM} ; /sales/staff/states ; /sales/retention
- /data-issues ; /ingest/sources ; /ingest/batches : loads from each source ; /ops/latency : response times
- /db/tables ; /db/tables/{name}?limit= : any database table's rows (the database browser)
Administration (administrators only)
- /admin/audit?action=&username= : audit log ; /admin/usage?days= : page use ; /users : users
Any other GET page of the application can be read the same way (downloads excepted).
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
    if isinstance(value, str) and _UTC_STAMP.match(value):
        return _to_ist(value)
    if isinstance(value, str) and len(value) > MAX_STRING:
        return value[:MAX_STRING] + "..."
    return value


# pages give sync and run times in UTC ("2026-12-09T08:15:38+00:00"); the model read them as IST (08:15 for 13:45)
_UTC_STAMP = re.compile(r"^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(:\d{2}(\.\d+)?)?(\+00:00|Z)$")


def _to_ist(value: str) -> str:
    try:
        when = datetime.fromisoformat(value)                 # Python 3.11+ reads the "Z" suffix too
    except ValueError:
        return value
    return (when + timedelta(hours=5, minutes=30)).strftime("%Y-%m-%d %H:%M IST")


def compact(body) -> str:
    text = json.dumps(_trim(body), ensure_ascii=False, separators=(",", ":"), default=str)
    return text if len(text) <= MAX_RESULT_CHARS else text[:MAX_RESULT_CHARS] + '..."[cut: narrow the query]"'


class ReadError(ValueError):
    """Told to the model (and shown as a failed step), never raised to the browser."""


def clean_path(path: str, params: dict | None, app=None) -> str:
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
    if not allowed(p, app):
        raise ReadError(f"{p} is not a page of the application; use a path from the catalogue (or query_data)")
    q = {k: v for k, v in (params or {}).items() if v not in (None, "") and k not in _DENY_PARAMS}
    return API_PREFIX + p + (("?" + urlencode({k: str(v) for k, v in q.items()})) if q else "")


@dataclass
class PortalReader:
    """GET the app's own API as the signed-in user (in-process, nothing leaves the server)."""
    app: object
    cookies: dict[str, str]
    host: str

    async def read(self, path: str, params: dict | None = None) -> tuple[int, str]:
        url = clean_path(path, params, self.app)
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


TOOLS = [
    {"type": "function", "function": {
        "name": "read_portal",
        "description": "Read data from the APIS HR Command Centre as the signed-in user (read-only). Use a path from "
                       "the catalogue in the instructions, relative to /api/v1, with query parameters in params.",
        "parameters": {"type": "object", "properties": {
            "path": {"type": "string", "description": "e.g. /days/2026-11-29 or /staff/dashboard"},
            "params": {"type": "object", "description": "query parameters, e.g. {\"q\": \"HO0034\"}",
                       "additionalProperties": {"type": "string"}}},
            "required": ["path"]}}}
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
- /settings ; /sales/settings : counting rules and email settings ; /holidays : HR's holiday list
- /command-centre/live ; /command-centre/live/people?status= : who is in, late or absent right now (live)
- /command-centre/history?days= ; /command-centre/module-history?days= : KPIs for past days (history)
- /api-mode/compare?date= : a day from the upload next to the same day from Pocket HRMS
Any other GET page of the application can be read too (downloads excepted)."""


def _catalog_patterns(*catalogs: str) -> list[re.Pattern]:
    """Every path named in the catalogues, as a pattern: {..} placeholders match one path segment."""
    paths: set[str] = set()
    for text in catalogs:
        for m in re.finditer(r"(?<![\w}])(/[A-Za-z0-9_\-/{}:.]+)", text):
            paths.add(m.group(1).rstrip(".:"))
    out = []
    for p in sorted(paths):
        rx = re.sub(r"\\{[^/]*?\\}", r"[^/]+", re.escape(p))
        out.append(re.compile(rf"^{rx}$"))
    return out


ALLOWED = _catalog_patterns(CATALOG, CATALOG_SHORT)


def _template(path: str) -> re.Pattern:
    return re.compile("^" + re.sub(r"\\{[^/]*?\\}", r"[^/]+", re.escape(path)) + "$")


def app_pages(app) -> list[re.Pattern]:
    """Every GET page of the app under /api/v1 except downloads and protected routes (cached on the app)."""
    state = getattr(app, "state", None)
    cached = getattr(state, "apisiq_pages", None) if state is not None else None
    if cached is not None:
        return cached
    pages = []
    for path, ops in (app.openapi().get("paths") or {}).items():
        if "get" in ops and path.startswith(API_PREFIX + "/"):
            rel = path[len(API_PREFIX):]
            if not _DENY.search(rel):
                pages.append(_template(rel))
    if state is not None:
        state.apisiq_pages = pages
    return pages


def allowed(path: str, app=None) -> bool:
    """With the app: any of its GET pages. Without (unit checks): the pages the catalogues name."""
    if app is not None:
        return any(rx.match(path) for rx in app_pages(app))
    return any(rx.match(path) for rx in ALLOWED)
