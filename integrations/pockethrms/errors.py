"""Typed error hierarchy for Pocket HRMS API integration."""

from __future__ import annotations

from core.exceptions import AppError


class PocketHRMSError(AppError):
    """Base error for Pocket HRMS API failures (never contains credentials)."""

    kind = "API_ERROR"

    def __init__(self, message: str, *, status_code: int | None = None, kind: str | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code
        if kind is not None:
            self.kind = kind


class PocketHRMSAuthError(PocketHRMSError):
    kind = "AUTH_FAILED"


class PocketHRMSForbiddenError(PocketHRMSError):
    kind = "FORBIDDEN"


class PocketHRMSTimeoutError(PocketHRMSError):
    kind = "TIMEOUT"


class PocketHRMSNetworkError(PocketHRMSError):
    kind = "NETWORK_ERROR"


class PocketHRMSServerError(PocketHRMSError):
    kind = "SERVER_ERROR"


class PocketHRMSInvalidResponseError(PocketHRMSError):
    kind = "INVALID_RESPONSE"


class PocketHRMSEmptyResponseError(PocketHRMSError):
    kind = "EMPTY_RESPONSE"
