"""Workforce360: overview, hours register, workforce master, data checks, label map and the sheet import.

Permissions
  VIEW_INSIGHTS    every screen and read endpoint
  UPLOAD_AND_SEND  preview and import the daily working-hours sheet
  MANAGE_SETTINGS  confirm or rename department / designation labels

Imports and label changes are in the audit log (counts only, never names or file contents).
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from api.deps import get_db, get_settings, require
from core.config import Settings
from security.audit import record_activity
from security.permissions import Perm, Principal
from workforce360 import decisions, service
from workforce360.sheet import SheetError

router = APIRouter(prefix="/workforce360", tags=["workforce360"])


def _err(exc: Exception) -> HTTPException:
    code = getattr(exc, "status_code", status.HTTP_422_UNPROCESSABLE_CONTENT)
    return HTTPException(code, str(exc))


async def _read(file: UploadFile, settings: Settings) -> bytes:
    limit = settings.uploads.max_file_size_mb * 1024 * 1024
    data = await file.read(limit + 1)
    if len(data) > limit:
        raise HTTPException(status.HTTP_413_CONTENT_TOO_LARGE, f"File is larger than {settings.uploads.max_file_size_mb} MB.")
    if not (file.filename or "").lower().endswith((".xlsx", ".xlsm", ".csv")):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Upload an Excel workbook (.xlsx) or a CSV file.")
    return data


@router.get("/overview")
def overview(month: str | None = None, department: str | None = None, employment: str | None = None,
             _: Principal = Depends(require(Perm.VIEW_INSIGHTS)), db: Session = Depends(get_db)) -> dict:
    try:
        return service.overview(db, month, department, employment)
    except service.Workforce360Error as exc:
        raise _err(exc) from None


@router.get("/entries")
def entries(month: str | None = None, department: str | None = None, employment: str | None = None,
            flag: str | None = None, q: str | None = Query(None, max_length=100), day: str | None = None,
            _: Principal = Depends(require(Perm.VIEW_INSIGHTS)), db: Session = Depends(get_db)) -> dict:
    try:
        return service.register(db, month, department, employment, flag, q, day)
    except service.Workforce360Error as exc:
        raise _err(exc) from None


@router.get("/workers")
def workers(q: str | None = Query(None, max_length=100), employment: str | None = None, department: str | None = None,
            _: Principal = Depends(require(Perm.VIEW_INSIGHTS)), db: Session = Depends(get_db)) -> dict:
    rows = service.workers(db, q, employment, department)
    return {"rows": rows, "employment_types": [{"value": k, "text": v} for k, v in service.EMPLOYMENT_TEXT.items()
                                               if k != service.NO_ID]}


@router.get("/workers/{workforce_id}")
def worker(workforce_id: str, _: Principal = Depends(require(Perm.VIEW_INSIGHTS)), db: Session = Depends(get_db)) -> dict:
    try:
        return service.worker(db, workforce_id)
    except service.Workforce360Error as exc:
        raise _err(exc) from None


@router.get("/checks")
def checks(month: str | None = None, _: Principal = Depends(require(Perm.VIEW_INSIGHTS)),
           db: Session = Depends(get_db)) -> dict:
    try:
        return service.checks(db, month)
    except service.Workforce360Error as exc:
        raise _err(exc) from None


@router.get("/labels")
def labels(kind: str | None = None, _: Principal = Depends(require(Perm.VIEW_INSIGHTS)),
           db: Session = Depends(get_db)) -> list[dict]:
    return service.labels(db, kind)


class LabelIn(BaseModel):
    kind: str = Field(pattern="^(DEPARTMENT|DESIGNATION)$")
    raw: str = Field(min_length=1, max_length=150)
    label: str = Field(min_length=1, max_length=150)
    confirmed: bool = True


@router.put("/labels")
def set_label(body: LabelIn, principal: Principal = Depends(require(Perm.MANAGE_SETTINGS)),
              db: Session = Depends(get_db)) -> dict:
    try:
        out = service.set_label(db, body.kind, body.raw, body.label, body.confirmed, principal.username)
    except service.Workforce360Error as exc:
        raise _err(exc) from None
    record_activity(db, "WORKFORCE360_LABEL", "SUCCESS", username=principal.username,
                    detail={"kind": body.kind, "confirmed": body.confirmed})
    return out


@router.get("/imports")
def imports(_: Principal = Depends(require(Perm.VIEW_INSIGHTS)), db: Session = Depends(get_db)) -> list[dict]:
    return service.imports(db)


@router.post("/import/preview")
async def import_preview(file: UploadFile = File(...), _: Principal = Depends(require(Perm.UPLOAD_AND_SEND)),
                         settings: Settings = Depends(get_settings), db: Session = Depends(get_db)) -> dict:
    data = await _read(file, settings)
    try:
        return service.preview(db, data, file.filename or "upload.xlsx")
    except (SheetError, service.Workforce360Error) as exc:
        raise _err(exc) from None


@router.post("/import")
async def import_confirm(file: UploadFile = File(...), replace: bool = Form(False),
                         principal: Principal = Depends(require(Perm.UPLOAD_AND_SEND)),
                         settings: Settings = Depends(get_settings), db: Session = Depends(get_db)) -> dict:
    data = await _read(file, settings)
    try:
        out = service.confirm(db, data, file.filename or "upload.xlsx", principal.username, replace)
    except (SheetError, service.Workforce360Error) as exc:
        raise _err(exc) from None
    record_activity(db, "WORKFORCE360_IMPORT", "SUCCESS", username=principal.username,
                    detail={k: out[k] for k in ("batch_id", "rows", "replaced", "workers", "flagged_rows")})
    return out


@router.get("/decisions")
def open_decisions(_: Principal = Depends(require(Perm.VIEW_INSIGHTS))) -> list[dict]:
    return decisions.decisions()
