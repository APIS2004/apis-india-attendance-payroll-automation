"""Read-only Pocket HRMS API probe - run ON THE SERVER, paste the output back to the developer.

Prints only the STRUCTURE of each response: HTTP status, timing, JSON shape, record count, field names, value types,
how many values are empty / distinct, and masked value shapes for code- and date-like fields (letters -> A, digits -> 9).
It never prints employee names, values or the token. Standard library only (no install needed).

Usage (Windows, from any folder; the app's own Python works):
  python pocket_hrms_probe.py --env-file C:\\APIS_Attendance_Automation\\app\\.env employee
  python pocket_hrms_probe.py --env-file ...\\.env attendance --param FromDate=01-11-2026 --param ToDate=02-11-2026
  python pocket_hrms_probe.py --env-file ...\\.env employee --auth none      # what a missing token looks like
  python pocket_hrms_probe.py --env-file ...\\.env employee --auth invalid   # what a wrong token looks like

Phase P11 endpoints (vendor reference "Pocket HRMS Attendance APIs - Reference", 25-Nov-2026):
  python pocket_hrms_probe.py --env-file ...\\.env day-status --param FromDate=2026-11-24 --param ToDate=2026-11-25 --values
  python pocket_hrms_probe.py --env-file ...\\.env holidays --param year=2026 --values
  python pocket_hrms_probe.py --env-file ...\\.env holidays-simple
  python pocket_hrms_probe.py --env-file ...\\.env punch-status --param Employeecode=<one code>
  python pocket_hrms_probe.py --env-file ...\\.env leave --param Employeecode=<one code>
  python pocket_hrms_probe.py --env-file ...\\.env employee-sp --header EmployeeFields=CODE,DEPARTMENT,CATEGORY,ShiftList --header Take=5
  python pocket_hrms_probe.py --env-file ...\\.env employee-config --values

--values also prints the distinct values (with counts) of category-like fields that hold no personal data: Status,
ApplyType, PlannedShift, PlannedShiftTime, location, isOptional, and Remarks only when it is an application-status word
(Approved, Pending, ...; any other remark is counted as "other text", never shown). For employee-config every value is
printed (it describes the company's field set, not people).

Only GET requests are made. The token is read from POCKET_HRMS_AUTH_TOKEN (environment variable or --env-file) and sent
as the header "Authorization: <token>".
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter

BASE = "https://api.pockethrms.com/api/EmployeeMaster/"
STAGING_BASE = "https://essapistaging.pockethrms.com/api/EmployeeMaster/"   # vendor catalogue v1.4
ENDPOINTS = {"employee": "GetEmployeeMasterfiltered", "attendance": "GetAttendanceAPI",
             # phase P11
             "day-status": "GetAttendance", "holidays": "GetHolidays", "holidays-simple": "GetHolidayAPI",
             "punch-status": "GetPunchStatus", "leave": "GetLeaveData", "employee-sp": "GetEmployeeMasterSP",
             "employee-config": "GetEmployeeConfig",
             # vendor catalogue v1.4 - read-only lookups
             "employee-filtered-v2": "GetEmployeeMasterFiltered", "categories": "GetCategories", "combo-values": "GetComboValues",
             # P12 - used by the application; structure only (amounts are never printed)
             "salary": "GetLastMonthSalary", "timesheets": "GetManagerTimesheetReport", "projects": "GetProjectMasterDetails",
             "clients": "GetClientDetails", "expenses": "ExpenseHRReports",
             # Command Centre discovery (Dec 2026): the legacy master and the project lookups
             "employee-legacy": "GetEmployeeMaster", "project-details": "GetProjectDetails",
             "subproject-details": "GetSubProjectDetails"}
# Never called by this tool or the application: they return secrets or bank / salary data, or they write to Pocket HRMS.
BLOCKED = frozenset({"GetESSPassword", "GetEmployeeLending", "EmployeeCreation",
                     "UpdateMultipleEmployeeFields", "UploadEmployeeDocument", "saveMonthlyInput", "SaveSeparation"})
VALUE_FIELDS = {"status", "applytype", "plannedshift", "plannedshifttime", "location", "isoptional", "daytype", "type"}
STATUS_WORDS = {"approved", "pending", "applied", "rejected", "cancelled", "canceled", "withdrawn", "partially approved"}
SAFE_HEADERS = {"employeefields", "take", "offset", "empstatus", "modifieddate", "filterparams", "filter", "employeecode"}
TOKEN_VAR = "POCKET_HRMS_AUTH_TOKEN"
INVALID_TOKEN = "invalid-token-for-probe"
MAX_BYTES = 200 * 1024 * 1024
_SAFE_SHAPE = re.compile(r"^(?=.*[0-9])[A-Za-z]{0,4}[0-9 :/\-.T+Z]*$")   # must contain a digit: codes, dates, times - never names


def read_token(env_file: str | None) -> str | None:
    if os.environ.get(TOKEN_VAR):
        return os.environ[TOKEN_VAR].strip()
    if env_file:
        with open(env_file, encoding="utf-8-sig") as fh:
            for line in fh:
                m = re.match(rf"^\s*{TOKEN_VAR}\s*=\s*(.*?)\s*$", line)
                if m:
                    return m.group(1).strip().strip('"') or None
    return None


def shape(value: str) -> str:
    return re.sub(r"[0-9]", "9", re.sub(r"[A-Za-z]", "A", value))


def type_name(v) -> str:
    if v is None:
        return "null"
    if isinstance(v, bool):
        return "bool"
    if isinstance(v, (int, float)):
        return type(v).__name__
    if isinstance(v, str):
        return "empty-string" if not v.strip() else "string"
    return type(v).__name__


VALUES: dict = {"on": False, "all": False}


def value_lines(name: str, values: list, indent: str) -> list[str]:
    """Distinct values of a category-like field (see --values). Never called for names, codes or free text."""
    low = name.lower()
    if VALUES["all"] or low in VALUE_FIELDS:
        c = Counter(str(v) for v in values)
        return [f"{indent}  values: {dict(c.most_common(40))}" + (" (more not shown)" if len(c) > 40 else "")]
    if low == "remarks":
        c = Counter(str(v).strip() if str(v).strip().casefold() in STATUS_WORDS else "(other text)" for v in values)
        return [f"{indent}  values: {dict(c)}"]
    return []


def summarize_records(records: list, out: list[str], indent: str = "  ") -> None:
    """Field-by-field structure of a list of JSON objects. Values are never printed."""
    dicts = [r for r in records if isinstance(r, dict)]
    out.append(f"{indent}records: {len(records)} ({len(dicts)} objects)")
    if not dicts:
        if records:
            out.append(f"{indent}item types: {dict(Counter(type_name(r) for r in records))}")
        return
    fields: dict[str, list] = {}
    for r in dicts:
        for k, v in r.items():
            fields.setdefault(k, []).append(v)
    out.append(f"{indent}fields: {len(fields)}")
    for name, values in fields.items():
        types = Counter(type_name(v) for v in values)
        present = [v for v in values if type_name(v) not in ("null", "empty-string")]
        hashable = [json.dumps(v, sort_keys=True) if isinstance(v, (dict, list)) else str(v) for v in present]
        distinct = len(set(hashable))
        line = (f"{indent}- {name}: types={dict(types)} present={len(present)}/{len(dicts)} distinct={distinct}"
                + (" UNIQUE" if present and distinct == len(present) == len(dicts) else ""))
        strings = [v for v in present if isinstance(v, str)]
        if strings and all(_SAFE_SHAPE.match(s) for s in strings):
            top = Counter(shape(s) for s in strings).most_common(3)
            line += f" shapes={[s for s, _ in top]}"
        if strings and distinct <= 12 and all(len(s) <= 20 and _SAFE_SHAPE.match(s) is None for s in strings):
            line += " (few distinct text values - category-like; values not shown)"
        out.append(line)
        if VALUES["on"]:
            out.extend(value_lines(name, [v for v in present if not isinstance(v, (dict, list))], indent))
        nested = [v for v in present if isinstance(v, (dict, list))]
        if nested and isinstance(nested[0], dict):
            out.append(f"{indent}  {name} is an object with keys: {sorted(nested[0].keys())}")
    dup_fields = [n for n, vs in fields.items() if len(vs) == len(dicts)]
    out.append(f"{indent}fields present on every record: {len(dup_fields)} of {len(fields)}")


def summarize(body: bytes, out: list[str]) -> None:
    try:
        data = json.loads(body.decode("utf-8-sig"))
    except (UnicodeDecodeError, ValueError) as exc:
        out.append(f"body is NOT valid JSON ({type(exc).__name__}); first bytes shape: {shape(body[:60].decode('latin-1'))!r}")
        return
    out.append(f"top-level JSON type: {type(data).__name__}")
    if isinstance(data, (bool, int, float)) or data is None:
        out.append(f"value: {data!r}")                         # e.g. Get Punch Status true / false
        return
    if isinstance(data, list):
        summarize_records(data, out)
        return
    if isinstance(data, dict):
        out.append(f"top-level keys: {list(data.keys())}")
        for k, v in data.items():
            if isinstance(v, list):
                out.append(f"key '{k}': list")
                summarize_records(v, out, "    ")
            elif isinstance(v, dict):
                out.append(f"key '{k}': object with keys {list(v.keys())}")
                for k2, v2 in v.items():
                    if isinstance(v2, list):
                        out.append(f"  key '{k}.{k2}': list")
                        summarize_records(v2, out, "      ")
            elif k.lower() in ("message", "msg", "error", "errors", "status", "success", "statuscode", "code",
                               "totalrecords", "totalcount", "count", "pagecount", "pageno", "pagesize", "total"):
                text = str(v)
                out.append(f"key '{k}': {type_name(v)} = {text[:200]!r}")     # API status/paging fields only
            else:
                out.append(f"key '{k}': {type_name(v)}")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Read-only Pocket HRMS API probe (structure only).")
    ap.add_argument("endpoint", choices=sorted(ENDPOINTS))
    ap.add_argument("--env-file", help="path to the app's .env holding POCKET_HRMS_AUTH_TOKEN")
    ap.add_argument("--param", action="append", default=[], help="query parameter name=value (repeatable)")
    ap.add_argument("--header", action="append", default=[], help="request header name=value (EmployeeFields, Take, OffSet, "
                    "EmpStatus, ModifiedDate, FilterParams only)")
    ap.add_argument("--values", action="store_true", help="also print distinct values of category-like fields (no personal data)")
    ap.add_argument("--auth", choices=("token", "none", "invalid"), default="token")
    ap.add_argument("--timeout", type=int, default=120)
    ap.add_argument("--staging", action="store_true", help="call the vendor's staging server instead of production")
    args = ap.parse_args(argv)

    params = []
    for p in args.param:
        if "=" not in p:
            ap.error(f"--param needs name=value: {p}")
        params.append(tuple(p.split("=", 1)))
    VALUES["on"], VALUES["all"] = args.values, args.values and args.endpoint == "employee-config"
    extra = {}
    for h in args.header:
        if "=" not in h or h.split("=", 1)[0].strip().lower() not in SAFE_HEADERS:
            ap.error(f"--header must be name=value with one of {sorted(SAFE_HEADERS)}: {h}")
        k, v = h.split("=", 1)
        extra[k.strip()] = v.strip()
    base = STAGING_BASE if args.staging else BASE
    if ENDPOINTS[args.endpoint] in BLOCKED:
        raise SystemExit("refusing a blocked endpoint")
    url = base + ENDPOINTS[args.endpoint] + (("?" + urllib.parse.urlencode(params)) if params else "")
    headers = {"Accept": "application/json", "User-Agent": "apis-hr-portal-probe/1.0", **extra}
    if args.auth == "token":
        token = read_token(args.env_file)
        if not token:
            print(f"{TOKEN_VAR} not found (environment or --env-file). Nothing was sent.")
            return 2
        headers["Authorization"] = token
        auth_note = f"token from {'environment' if os.environ.get(TOKEN_VAR) else 'env file'} (length {len(token)})"
    elif args.auth == "invalid":
        headers["Authorization"] = INVALID_TOKEN
        auth_note = "deliberately invalid token"
    else:
        auth_note = "no Authorization header"

    out = [f"GET {base}{ENDPOINTS[args.endpoint]}", f"query parameters: {[k for k, _ in params] or 'none'}",
           f"extra headers: {sorted(extra) or 'none'}", f"auth: {auth_note}"]
    if urllib.parse.urlparse(url).scheme != "https" or not url.startswith((BASE, STAGING_BASE)):   # fixed Pocket HRMS https bases only
        raise SystemExit("refusing to call a non-Pocket HRMS URL")
    req = urllib.request.Request(url, headers=headers, method="GET")
    started = time.monotonic()
    try:
        with urllib.request.urlopen(req, timeout=args.timeout) as resp:  # nosec B310 - https Pocket HRMS URL checked above
            status, rheaders, body = resp.status, dict(resp.headers), resp.read(MAX_BYTES + 1)
    except urllib.error.HTTPError as exc:
        status, rheaders, body = exc.code, dict(exc.headers or {}), exc.read(MAX_BYTES + 1)
    except urllib.error.URLError as exc:
        print("\n".join(out + [f"NETWORK ERROR: {type(exc.reason).__name__ if hasattr(exc, 'reason') else type(exc).__name__}"]))
        return 3
    except TimeoutError:
        print("\n".join(out + [f"TIMEOUT after {args.timeout} s"]))
        return 3
    elapsed = time.monotonic() - started
    out.append(f"HTTP {status} in {elapsed:.1f} s, {len(body):,} bytes, content-type {rheaders.get('Content-Type', '?')}")
    paging = {k: v for k, v in rheaders.items() if re.search(r"page|total|count|link|next", k, re.I)}
    if paging:
        out.append(f"paging-like response headers: {paging}")
    if len(body) > MAX_BYTES:
        out.append("body larger than 200 MB - truncated, not analysed")
    else:
        summarize(body, out)
    print("\n".join(out))
    return 0


if __name__ == "__main__":
    sys.exit(main())
