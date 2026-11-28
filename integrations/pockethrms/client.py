"""Centralized HTTP client for Pocket HRMS read-only Employee Master & Attendance APIs."""

from __future__ import annotations

import logging
import time
from datetime import date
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
from integrations.pockethrms.validator import AttendanceBatch, EmployeeBatch, ResponseValidator

log = logging.getLogger("integrations.pockethrms")

EMPLOYEE_MASTER_URL = "https://api.pockethrms.com/api/EmployeeMaster/GetEmployeeMasterfiltered"
ATTENDANCE_URL = "https://api.pockethrms.com/api/EmployeeMaster/GetAttendanceAPI"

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

    def fetch_all(self, fields: tuple[str, ...] = DEFAULT_EMPLOYEE_FIELDS) -> EmployeeBatch:
        headers = {"EmployeeFields": ",".join(fields)}
        payload = self._client._get_json(EMPLOYEE_MASTER_URL, headers=headers, endpoint_name="Employee Master API")
        rows = self._client.validator.ensure_list_payload(payload, endpoint_name="Employee Master API")
        return self._client.validator.validate_employees(rows)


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
    ) -> None:
        self.auth = auth or AuthenticationManager()
        self.validator = validator or ResponseValidator()
        self.timeout = httpx.Timeout(connect=connect_timeout, read=read_timeout, write=10.0, pool=10.0)
        self.max_retries = max(0, max_retries)
        self.backoff_seconds = max(0.0, backoff_seconds)
        self.transport = transport
        self.employees = EmployeeMasterAPI(self)
        self.attendance = AttendanceAPI(self)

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

    def _get_json(
        self,
        url: str,
        *,
        headers: dict[str, str] | None = None,
        params: dict[str, str] | None = None,
        endpoint_name: str,
    ) -> Any:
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
