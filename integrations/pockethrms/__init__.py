"""Pocket HRMS API integration package."""

from integrations.pockethrms.auth import AuthenticationManager
from integrations.pockethrms.client import AttendanceAPI, EmployeeMasterAPI, PocketHRMSClient
from integrations.pockethrms.errors import (
    PocketHRMSAuthError,
    PocketHRMSEmptyResponseError,
    PocketHRMSError,
    PocketHRMSForbiddenError,
    PocketHRMSInvalidResponseError,
    PocketHRMSNetworkError,
    PocketHRMSServerError,
    PocketHRMSTimeoutError,
)
from integrations.pockethrms.validator import AttendanceRecord, EmployeeRecord, ResponseValidator

__all__ = [
    "AttendanceAPI",
    "AttendanceRecord",
    "AuthenticationManager",
    "EmployeeMasterAPI",
    "EmployeeRecord",
    "PocketHRMSAuthError",
    "PocketHRMSClient",
    "PocketHRMSEmptyResponseError",
    "PocketHRMSError",
    "PocketHRMSForbiddenError",
    "PocketHRMSInvalidResponseError",
    "PocketHRMSNetworkError",
    "PocketHRMSServerError",
    "PocketHRMSTimeoutError",
    "ResponseValidator",
]
