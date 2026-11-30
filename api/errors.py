"""One error format for every API response, and a request id that ties what HR saw to the server log.

Every error body keeps `detail` exactly as before (a sentence for people; a few routes send a structured object), so
older pages keep working, and adds:
  code        a stable machine word: "not_found", "conflict", "validation_error", "internal_error", ...
  request_id  the same id as the X-Request-ID response header and the "request_id" field of every log line
  fields      (validation errors only) which fields were wrong: [{"field": "body.month", "message": "..."}]

Unexpected exceptions become a 500 with a short sentence naming the request id; the traceback goes to the log only.
"""

from __future__ import annotations

import logging
import re
import uuid

from fastapi import FastAPI, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from core.exceptions import AppError, AuthorizationError
from core.logging_setup import request_id_var

log = logging.getLogger("api")

REQUEST_ID_HEADER = "X-Request-ID"
_VALID_INCOMING_ID = re.compile(r"^[A-Za-z0-9._-]{8,64}$")   # an id from a proxy is kept only when it is this harmless

CODES = {
    400: "bad_request", 401: "unauthorized", 403: "forbidden", 404: "not_found", 405: "method_not_allowed",
    409: "conflict", 413: "too_large", 415: "unsupported_media_type", 422: "validation_error",
    423: "locked", 429: "too_many_requests", 500: "internal_error", 503: "unavailable",
}


def code_for(status_code: int) -> str:
    return CODES.get(status_code, "server_error" if status_code >= 500 else "error")


def new_request_id() -> str:
    return uuid.uuid4().hex[:16]


def request_id_of(request: Request) -> str | None:
    return getattr(request.state, "request_id", None)


def envelope(request: Request, status_code: int, detail, *, fields: list[dict] | None = None,
             headers: dict[str, str] | None = None) -> JSONResponse:
    rid = request_id_of(request)
    body: dict = {"detail": detail, "code": code_for(status_code), "request_id": rid}
    if fields is not None:
        body["fields"] = fields
    out_headers = dict(headers or {})
    if rid:
        out_headers[REQUEST_ID_HEADER] = rid
    return JSONResponse(body, status_code=status_code, headers=out_headers)


def _field_name(loc) -> str:
    return ".".join(str(part) for part in loc) if isinstance(loc, (list, tuple)) else str(loc)


def install(app: FastAPI) -> None:
    """Request-id middleware plus the exception handlers. Call after the app's own middleware so this one runs first
    (outermost) and every response, refused ones included, carries the id."""

    @app.middleware("http")
    async def request_id_middleware(request: Request, call_next):
        incoming = request.headers.get(REQUEST_ID_HEADER, "")
        rid = incoming if _VALID_INCOMING_ID.match(incoming) else new_request_id()
        request.state.request_id = rid
        token = request_id_var.set(rid)
        try:
            response = await call_next(request)
        finally:
            request_id_var.reset(token)
        response.headers[REQUEST_ID_HEADER] = rid
        return response

    @app.exception_handler(StarletteHTTPException)
    async def _http_error(request: Request, exc: StarletteHTTPException):
        return envelope(request, exc.status_code, exc.detail, headers=getattr(exc, "headers", None))

    @app.exception_handler(RequestValidationError)
    async def _validation_error(request: Request, exc: RequestValidationError):
        fields = [{"field": _field_name(e.get("loc", ())), "message": str(e.get("msg", ""))} for e in exc.errors()]
        names = sorted({f["field"].rsplit(".", 1)[-1] for f in fields if f["field"]})
        detail = "Please check: " + ", ".join(names) + "." if names else "The request could not be read."
        return envelope(request, 422, detail, fields=fields)

    @app.exception_handler(AuthorizationError)
    async def _forbidden(request: Request, exc: AuthorizationError):
        log.warning("authorization denied", extra={"path": request.url.path})
        return envelope(request, status.HTTP_403_FORBIDDEN, "Not authorised")

    @app.exception_handler(AppError)
    async def _app_error(request: Request, exc: AppError):
        log.error("application error", extra={"path": request.url.path, "error": type(exc).__name__})
        return envelope(request, status.HTTP_400_BAD_REQUEST, "Request could not be completed")

    @app.exception_handler(Exception)
    async def _unexpected(request: Request, exc: Exception):
        # Runs outside the other middleware (Starlette's ServerErrorMiddleware), so the security headers are set here.
        rid = request_id_of(request) or new_request_id()
        request.state.request_id = rid
        log.error("unexpected error", exc_info=exc,
                  extra={"path": request.url.path, "error": type(exc).__name__, "request_id": rid})
        response = envelope(request, status.HTTP_500_INTERNAL_SERVER_ERROR,
                            f"Something went wrong on the server. Reference: {rid}.")
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Cache-Control"] = "no-store"
        return response
