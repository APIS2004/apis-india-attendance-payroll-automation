"""Centralized HTTP client for the read-only Pocket HRMS APIs: Employee Master, Attendance (punches), Get Attendance (day\nstatus), Get Holidays and Get Punch Status."""

from __future__ import annotations

import logging
import time
from datetime import date, timedelta
from typing import Any

import httpx

from integrations.pockethrms.auth import AuthenticationManager
from integrations.pockethrms.errors import (
    PocketHRMSAuthError,
    PocketHRMSForbiddenError,
    PocketHRMSInvalidResponseError,
    PocketHRMSNetworkError,
    PocketHRMSServerError,
    PocketHRMSTimeoutError,
)
from integrations.pockethrms import daystatus
from integrations.pockethrms.validator import AttendanceBatch, EmployeeBatch, ResponseValidator

log = logging.getLogger("integrations.pockethrms")

EMPLOYEE_MASTER_URL = "https://api.pockethrms.com/api/EmployeeMaster/GetEmployeeMasterfiltered"
ATTENDANCE_URL = "https://api.pockethrms.com/api/EmployeeMaster/GetAttendanceAPI"
# Phase P11 (vendor reference "Pocket HRMS Attendance APIs - Reference", 25-Nov-2026)
DAY_STATUS_URL = "https://api.pockethrms.com/api/EmployeeMaster/GetAttendance"
HOLIDAYS_URL = "https://api.pockethrms.com/api/EmployeeMaster/GetHolidays"
PUNCH_STATUS_URL = "https://api.pockethrms.com/api/EmployeeMaster/GetPunchStatus"
MAX_RANGE_DAYS = 30                  # GetAttendance / GetAttendanceAPI: "Range up to 30 days"
# Phase P12 (vendor catalogue "Pocket HRMS API" v1.4) - read-only only
PRODUCTION_BASE = "https://api.pockethrms.com/"
STAGING_BASE = "https://essapistaging.pockethrms.com/"
ENV_ENVIRONMENT_KEY = "POCKET_HRMS_ENVIRONMENT"           # production (default) | staging
EMPLOYEE_SP_URL = PRODUCTION_BASE + "api/EmployeeMaster/GetEmployeeMasterSP"
CATEGORIES_URL = PRODUCTION_BASE + "api/EmployeeMaster/GetCategories"
COMBO_VALUES_URL = PRODUCTION_BASE + "api/EmployeeMaster/GetComboValues"
LATEST_SALARY_URL = PRODUCTION_BASE + "api/EmployeeMaster/GetLastMonthSalary"
TIMESHEET_URL = PRODUCTION_BASE + "api/EmployeeMaster/GetManagerTimesheetReport"
PROJECTS_URL = PRODUCTION_BASE + "api/EmployeeMaster/GetProjectMasterDetails"
CLIENTS_URL = PRODUCTION_BASE + "api/EmployeeMaster/GetClientDetails"
EXPENSE_URL = PRODUCTION_BASE + "api/EmployeeMaster/ExpenseHRReports"
SP_PAGE_SIZE = 500
# Never called: secrets, bank / identity data, or writes to Pocket HRMS (decision D1: read-only).
BLOCKED_ENDPOINTS = frozenset({"GetESSPassword", "GetEmployeeLending", "EmployeeCreation", "UpdateMultipleEmployeeFields",
                               "UploadEmployeeDocument", "saveMonthlyInput", "SaveSeparation"})


def pocket_environment(env: dict | None = None) -> str:
    import os

    from core.config import load_dotenv_if_present

    if env is None:
        load_dotenv_if_present()
        env = os.environ
    v = (env.get(ENV_ENVIRONMENT_KEY) or "production").strip().lower()
    return "staging" if v == "staging" else "production"


def modified_since_header(since: date) -> str:
    """ModifiedDate header value for "changed on or after" (catalogue v1.4: >=dd/MM/yyyy)."""
    return f">={since:%d/%m/%Y}"

# Verified non-sensitive EmployeeFields supported by APIS India Limited's Pocket HRMS tenant.
DEFAULT_EMPLOYEE_FIELDS: tuple[str, ...] = (
    "Code",
    "FName",
    "MName",
    "LName",
    "Name",
    "Company",
    "Category",
    "Department",
    "Designation",
    "Grade",
    "Branch",
    "Location",
    "City",
    "State",
    "CostCentre",
    "HOD",
    "EmpStatus",
    "DateOfJoining",
    "ConfirmationDate",
    "ResignationDate",
    "LastWorkingDate",
    "Email",
)

_TRANSIENT_STATUSES = frozenset({429, 502, 503, 504})


class EmployeeMasterAPI:
    def __init__(self, client: "PocketHRMSClient") -> None:
        self._client = client

    def fetch_all(self, fields: tuple[str, ...] = DEFAULT_EMPLOYEE_FIELDS, *, modified_since: date | None = None) -> EmployeeBatch:
        """The whole master, or (modified_since) only employees Pocket HRMS says changed on or after that day. The scheduled
        sync always reads the whole master: it is one call and it is how people no longer returned are noticed.

        Verified 07-Dec-2026: without Take / OffSet this endpoint returns every record in one answer (2,503, all statuses),
        and the EmpStatus header does not filter it (EmpStatus: Live still returns all eight statuses). Who is currently
        employed is therefore decided here, from each record's EmpStatus == "Live" (validator), never from the request."""
        headers = {"EmployeeFields": ",".join(fields)}
        if modified_since is not None:
            headers["ModifiedDate"] = modified_since_header(modified_since)
        payload = self._client._get_json(EMPLOYEE_MASTER_URL, headers=headers, endpoint_name="Employee Master API")
        rows = self._client.validator.ensure_list_payload(payload, endpoint_name="Employee Master API")
        if modified_since is not None and not rows:
            return EmployeeBatch(records=[], total_raw=0, duplicates_skipped=0, partial_skipped=0)
        return self._client.validator.validate_employees(rows)

    def fetch_fields_sp(self, fields: tuple[str, ...], *, page_size: int = SP_PAGE_SIZE, max_pages: int = 50) -> list[dict]:
        """Get Employee Data (GetEmployeeMasterSP): the named fields for everyone, page by page (Take / OffSet) until a page
        is shorter than Take. Used for fields the main master call does not carry (e.g. the reporting manager).

        OffSet is a 0-based count of rows to skip on this tenant, verified against live responses on 07-Dec-2026 (see
        docs/audits/POCKET_HRMS_API_DISCOVERY_REPORT.md): OffSet 0 and 1 share 199 of 200 rows, and paging 1, 201, 401 ...
        as the support note suggests leaves out exactly the first employee. So pages start at 0: 0, 500, 1000 ..."""
        out: list[dict] = []
        for page in range(max_pages):
            headers = {"EmployeeFields": ",".join(fields), "Take": str(page_size), "OffSet": str(page * page_size), "EmpStatus": "ALL"}
            payload = self._client._get_json(EMPLOYEE_SP_URL, headers=headers, endpoint_name="Get Employee Data API")
            rows = daystatus.unwrap_list(payload, endpoint_name="Get Employee Data API")
            out += [r for r in rows if isinstance(r, dict)]
            if len(rows) < page_size:
                return out
        raise PocketHRMSInvalidResponseError(f"Get Employee Data API: more than {max_pages * page_size} rows; stopped.")


class AttendanceAPI:
    def __init__(self, client: "PocketHRMSClient") -> None:
        self._client = client

    def fetch(
        self,
        from_date: date,
        to_date: date,
        employee_code: str | None = None,
    ) -> AttendanceBatch:
        if to_date < from_date:
            raise ValueError("to_date must not be before from_date.")
        params: dict[str, str] = {
            "FromDate": from_date.isoformat(),
            "ToDate": to_date.isoformat(),
        }
        if employee_code:
            params["EmployeeCode"] = employee_code.strip().upper()
        payload = self._client._get_json(ATTENDANCE_URL, params=params, endpoint_name="Attendance API")
        rows = self._client.validator.ensure_list_payload(payload, endpoint_name="Attendance API")
        return self._client.validator.validate_attendance(rows)


class DayStatusAPI:
    """GetAttendance: one row per employee per day with status, planned shift, punches and any applied leave / OD / WFH.
    Ranges longer than 30 days are fetched in 30-day calls."""

    def __init__(self, client: "PocketHRMSClient") -> None:
        self._client = client

    def fetch(self, from_date: date, to_date: date, employee_code: str | None = None) -> daystatus.DayStatusBatch:
        if to_date < from_date:
            raise ValueError("to_date must not be before from_date.")
        rows: list = []
        start = from_date
        while start <= to_date:
            end = min(to_date, start + timedelta(days=MAX_RANGE_DAYS - 1))
            params = {"FromDate": start.isoformat(), "ToDate": end.isoformat()}
            if employee_code:
                params["Employeecode"] = employee_code.strip().upper()
            payload = self._client._get_json(DAY_STATUS_URL, params=params, endpoint_name="Get Attendance API")
            rows += daystatus.unwrap_list(payload, endpoint_name="Get Attendance API")
            start = end + timedelta(days=1)
        return daystatus.validate_day_status(rows)


class HolidaysAPI:
    def __init__(self, client: "PocketHRMSClient") -> None:
        self._client = client

    def fetch(self, year: int, location: str | None = None) -> tuple[list[daystatus.HolidayRecord], int, int]:
        """Returns (holidays, rows received, rows skipped)."""
        params = {"year": str(year)}
        if location:
            params["location"] = location
        payload = self._client._get_json(HOLIDAYS_URL, params=params, endpoint_name="Get Holidays API")
        rows = daystatus.unwrap_list(payload, endpoint_name="Get Holidays API")
        records, skipped = daystatus.validate_holidays(rows)
        return records, len(rows), skipped


class PunchStatusAPI:
    def __init__(self, client: "PocketHRMSClient") -> None:
        self._client = client

    def fetch(self, employee_code: str) -> bool:
        payload = self._client._get_json(PUNCH_STATUS_URL, params={"Employeecode": employee_code.strip().upper()},
                                         endpoint_name="Get Punch Status API")
        return daystatus.parse_punch_status(payload)


class LookupsAPI:
    """Get Categories and Get Combo Values: the company's official category and dropdown lists (ID and name)."""

    def __init__(self, client: "PocketHRMSClient") -> None:
        self._client = client

    def fetch(self) -> list[tuple[str, str, str]]:
        """[(field, id, name)] - CATEGORY from Get Categories plus every dropdown field from Get Combo Values."""
        out: list[tuple[str, str, str]] = []
        cats = self._client._get_json(CATEGORIES_URL, endpoint_name="Get Categories API")
        if isinstance(cats, dict):
            out += [("CATEGORY", str(k), str(v).strip()) for k, v in cats.items() if str(v).strip()]
        elif isinstance(cats, list):
            for c in cats:
                if isinstance(c, dict):
                    low = {str(k).lower(): v for k, v in c.items()}
                    if low.get("name") or low.get("categoryname"):
                        out.append(("CATEGORY", str(low.get("id") or low.get("categoryid") or ""), str(low.get("name") or low.get("categoryname")).strip()))
        else:
            raise PocketHRMSInvalidResponseError("Get Categories API returned an unexpected shape.")
        combos = self._client._get_json(COMBO_VALUES_URL, endpoint_name="Get Combo Values API")
        if not isinstance(combos, dict):
            raise PocketHRMSInvalidResponseError("Get Combo Values API did not return an object of lists.")
        for field_name, items in combos.items():
            if not isinstance(items, list):
                continue
            for it in items:
                if isinstance(it, dict):
                    low = {str(k).lower(): v for k, v in it.items()}
                    name = str(low.get("name") or "").strip()
                    if name:
                        out.append((str(field_name).upper(), str(low.get("id") or ""), name))
        return out


class SalaryAPI:
    """Get Latest Salary (GetLastMonthSalary): net pay, gross and total deductions of the latest processed payroll, for one
    employee per call. Returns None when the employee has no processed payroll yet. Bank details are never requested."""

    def __init__(self, client: "PocketHRMSClient") -> None:
        self._client = client

    def fetch(self, employee_code: str) -> dict | None:
        payload = self._client._get_json(LATEST_SALARY_URL, params={"employeeCode": employee_code.strip().upper()},
                                         endpoint_name="Get Latest Salary API")
        rows = daystatus.unwrap_list(payload, endpoint_name="Get Latest Salary API") if not isinstance(payload, dict) or \
            any(isinstance(v, list) for v in payload.values()) else [payload]
        rows = [r for r in rows if isinstance(r, dict)]
        if not rows:
            return None
        low = {str(k).lower(): v for k, v in rows[0].items()}

        def num(*keys):
            for k in keys:
                v = low.get(k)
                if isinstance(v, (int, float)) and not isinstance(v, bool):
                    return float(v)
                try:
                    return float(str(v).replace(",", "")) if v not in (None, "") else None
                except ValueError:
                    continue
            return None
        out = {"net_pay": num("netpay"), "gross": num("gross"), "total_deductions": num("td", "totaldeduction", "totaldeductions")}
        if all(v is None for v in out.values()):
            raise PocketHRMSInvalidResponseError("Get Latest Salary API: no NetPay / Gross / TD in the response.")
        return out


class ReportsAPI:
    """Read-only reports passed through to HR as tables: timesheets, projects, clients, expense claims."""

    def __init__(self, client: "PocketHRMSClient") -> None:
        self._client = client

    def timesheets(self, from_date: date, to_date: date, **filters: str) -> list[dict]:
        if to_date < from_date or (to_date - from_date).days > 60:
            raise ValueError("Choose a range of at most 60 days.")
        params = {"fromDate": f"{from_date:%d/%m/%Y}", "toDate": f"{to_date:%d/%m/%Y}",
                  **{k: v for k, v in filters.items() if v}}
        return daystatus.unwrap_list(self._client._get_json(TIMESHEET_URL, params=params, endpoint_name="Get Timesheet Report API"),
                                     endpoint_name="Get Timesheet Report API")

    def projects(self, **filters: str) -> list[dict]:
        return daystatus.unwrap_list(self._client._get_json(PROJECTS_URL, params={k: v for k, v in filters.items() if v} or None,
                                                            endpoint_name="Get Projects API"), endpoint_name="Get Projects API")

    def clients(self, status: str | None = None) -> list[dict]:
        return daystatus.unwrap_list(self._client._get_json(CLIENTS_URL, params={"status": status} if status else None,
                                                            endpoint_name="Get Clients API"), endpoint_name="Get Clients API")

    def expenses(self, from_date: date, to_date: date, status: str = "All") -> list[dict]:
        """Get Expense Report. Its reportType defaults to Excel, so the answer may be JSON rows or an Excel file; both are
        turned into rows (header row = column names)."""
        params = {"status": status or "All", "fromDate": f"{from_date:%d/%m/%Y}", "toDate": f"{to_date:%d/%m/%Y}", "empCode": "0",
                  "empStatus": "Live", "tripReport": "ExpenseAPI"}
        body, ctype = self._client._get_raw(EXPENSE_URL, params=params, endpoint_name="Get Expense Report API")
        return parse_table_response(body, ctype, endpoint_name="Get Expense Report API")


def parse_table_response(body: bytes, content_type: str, *, endpoint_name: str) -> list[dict]:
    """JSON rows, a JSON string holding a base64 Excel file, or an Excel file -> list of row dicts."""
    import base64
    import io
    import json as _json

    data = body
    if "json" in (content_type or "") or body[:1] in (b"[", b"{", b'"'):
        try:
            parsed = _json.loads(body.decode("utf-8-sig"))
        except ValueError:
            raise PocketHRMSInvalidResponseError(f"{endpoint_name}: response was not valid JSON.") from None
        if isinstance(parsed, str):
            try:
                data = base64.b64decode(parsed, validate=True)
            except ValueError:
                raise PocketHRMSInvalidResponseError(f"{endpoint_name}: text answer, not a report.") from None
        else:
            return [r for r in daystatus.unwrap_list(parsed, endpoint_name=endpoint_name) if isinstance(r, dict)]
    if data[:2] != b"PK":
        raise PocketHRMSInvalidResponseError(f"{endpoint_name}: neither JSON rows nor an Excel file.")
    from openpyxl import load_workbook

    ws = load_workbook(io.BytesIO(data), read_only=True, data_only=True).worksheets[0]
    rows = [list(r) for r in ws.iter_rows(values_only=True)]
    head_i = next((i for i, r in enumerate(rows) if sum(1 for c in r if c not in (None, "")) >= 2), None)
    if head_i is None:
        return []
    head = [str(c).strip() if c not in (None, "") else f"Column {j + 1}" for j, c in enumerate(rows[head_i])]
    return [{head[j]: ("" if v is None else v) for j, v in enumerate(r[:len(head)])} for r in rows[head_i + 1:]
            if any(v not in (None, "") for v in r)]


class PocketHRMSClient:
    """Reusable Pocket HRMS API client with timeouts, retries, validation, and secret-safe errors."""

    def __init__(
        self,
        auth: AuthenticationManager | None = None,
        validator: ResponseValidator | None = None,
        *,
        connect_timeout: float = 10.0,
        read_timeout: float = 30.0,
        max_retries: int = 2,
        backoff_seconds: float = 0.5,
        transport: httpx.BaseTransport | None = None,
        environment: str | None = None,
    ) -> None:
        self.auth = auth or AuthenticationManager()
        self.validator = validator or ResponseValidator()
        self.timeout = httpx.Timeout(connect=connect_timeout, read=read_timeout, write=10.0, pool=10.0)
        self.max_retries = max(0, max_retries)
        self.backoff_seconds = max(0.0, backoff_seconds)
        self.transport = transport
        self.employees = EmployeeMasterAPI(self)
        self.attendance = AttendanceAPI(self)
        self.day_status = DayStatusAPI(self)
        self.holidays = HolidaysAPI(self)
        self.punch_status = PunchStatusAPI(self)
        self.lookups = LookupsAPI(self)
        self.salary = SalaryAPI(self)
        self.reports = ReportsAPI(self)
        self.environment = environment or pocket_environment()

    def _safe_message(self, response: httpx.Response) -> str:
        try:
            body = response.json()
            if isinstance(body, dict) and body.get("message"):
                return self.auth.redact(str(body["message"]))[:300]
        except Exception:
            pass
        return self.auth.redact((response.text or "").strip())[:200]

    def _classify_http_error(self, response: httpx.Response, endpoint_name: str) -> Exception:
        status = response.status_code
        msg = self._safe_message(response)
        low = msg.lower()
        if status == 401 or (status == 400 and "authorization" in low):
            return PocketHRMSAuthError(f"{endpoint_name}: authentication failed ({msg or status}).", status_code=status)
        if status == 403:
            return PocketHRMSForbiddenError(f"{endpoint_name}: access denied ({msg or status}).", status_code=status)
        if status == 400:
            return PocketHRMSInvalidResponseError(f"{endpoint_name}: bad request ({msg or status}).", status_code=status)
        if status >= 500:
            detail = f" ({msg})" if msg else " (upstream server error or rejected token)"
            return PocketHRMSServerError(f"{endpoint_name}: HTTP {status}{detail}.", status_code=status)
        return PocketHRMSInvalidResponseError(f"{endpoint_name}: unexpected HTTP {status}.", status_code=status)

    def _url(self, url: str) -> str:
        """Production URLs are rebased on the staging server when POCKET_HRMS_ENVIRONMENT=staging. Blocked endpoints are
        refused before any request is made."""
        if url.rstrip("/").rsplit("/", 1)[-1] in BLOCKED_ENDPOINTS:
            raise PocketHRMSForbiddenError("This Pocket HRMS endpoint is never called by the application.")
        if self.environment == "staging" and url.startswith(PRODUCTION_BASE):
            return STAGING_BASE + url[len(PRODUCTION_BASE):]
        return url

    def _get_raw(self, url: str, *, params: dict[str, str] | None = None, endpoint_name: str) -> tuple[bytes, str]:
        """GET returning (body, content type), with the same retries and secret-safe errors as _get_json."""
        holder: dict = {}
        self._get_json(url, params=params, endpoint_name=endpoint_name, _raw=holder)
        return holder["body"], holder["content_type"]

    def _get_json(
        self,
        url: str,
        *,
        headers: dict[str, str] | None = None,
        params: dict[str, str] | None = None,
        endpoint_name: str,
        _raw: dict | None = None,
    ) -> Any:
        url = self._url(url)
        auth_headers = self.auth.headers()
        req_headers = {**auth_headers, **(headers or {})}

        last_exc: Exception | None = None
        for attempt in range(self.max_retries + 1):
            try:
                with httpx.Client(timeout=self.timeout, follow_redirects=True, transport=self.transport) as http:
                    resp = http.get(url, headers=req_headers, params=params)
            except httpx.TimeoutException as exc:
                last_exc = PocketHRMSTimeoutError(f"{endpoint_name}: request timed out ({type(exc).__name__}).")
                log.warning("pockethrms timeout", extra={"endpoint": endpoint_name, "attempt": attempt + 1})
            except httpx.RequestError as exc:
                last_exc = PocketHRMSNetworkError(
                    f"{endpoint_name}: network failure ({self.auth.redact(type(exc).__name__)})."
                )
                log.warning("pockethrms network error", extra={"endpoint": endpoint_name, "attempt": attempt + 1})
            else:
                if resp.status_code == 200 and _raw is not None:
                    _raw["body"], _raw["content_type"] = resp.content, resp.headers.get("content-type", "")
                    return None
                if resp.status_code == 200:
                    try:
                        return resp.json()
                    except ValueError as exc:
                        raise PocketHRMSInvalidResponseError(
                            f"{endpoint_name}: response was not valid JSON ({exc}).",
                            status_code=200,
                        ) from None
                if resp.status_code in _TRANSIENT_STATUSES and attempt < self.max_retries:
                    last_exc = self._classify_http_error(resp, endpoint_name)
                    log.warning(
                        "pockethrms transient status",
                        extra={"endpoint": endpoint_name, "status": resp.status_code, "attempt": attempt + 1},
                    )
                else:
                    raise self._classify_http_error(resp, endpoint_name)

            if attempt < self.max_retries and self.backoff_seconds > 0:
                time.sleep(self.backoff_seconds * (2**attempt))

        assert last_exc is not None
        raise last_exc
