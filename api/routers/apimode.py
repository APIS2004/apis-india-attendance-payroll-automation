"""Module 1 API mode (phase P13): map Pocket HRMS values, compare an API-built day with the uploaded day (parallel run),
and build a day from Pocket HRMS. See daily/apimode.py for the rules."""

from __future__ import annotations

from datetime import date

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from api.deps import get_db, get_settings, require
from core.config import Settings
from daily import apimode
from daily.settings_store import get_rules
from database.models.daily import DayUpload, EmployeeDay
from database.models.staff import PocketEmployee
from security.audit import record_activity
from security.permissions import Perm, Principal

router = APIRouter(prefix="/api-mode", tags=["api-mode"])


def _not_ready(exc: apimode.NotReady) -> HTTPException:
    return HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, {"message": str(exc), "unmapped": exc.unmapped})


@router.get("")
def get_api_mode(_: Principal = Depends(require(Perm.VIEW_INSIGHTS)), settings: Settings = Depends(get_settings),
                 db: Session = Depends(get_db)) -> dict:
    cfg = apimode.get_config(db)
    seen = apimode.values_seen(db)
    rules = get_rules(db, settings)
    last_file = db.scalar(select(DayUpload).where(DayUpload.is_current.is_(True), DayUpload.data_source == apimode.FILES)
                          .order_by(DayUpload.report_date.desc()))
    file_cats = sorted({c for (c,) in db.execute(select(EmployeeDay.category).where(EmployeeDay.upload_id == last_file.upload_id))
                        if c}) if last_file else []
    return {**cfg, "kinds": [{"value": k, "label": apimode.KIND_LABEL[k], "needs_code": k in apimode.NEEDS_CODE,
                              "application_only": k == "IGNORE"} for k in apimode.KINDS],
            "seen": seen, "unmapped": apimode.unmapped_values(db, cfg),
            "pocket_categories": sorted({c for (c,) in db.execute(select(PocketEmployee.category).distinct()) if c}),
            "file_categories": file_cats, "last_file_day": last_file.report_date.isoformat() if last_file else None,
            "on_duty_code": (rules.on_duty_codes or [None])[0], "wfh_code": (rules.wfh_codes or [None])[0]}


class Target(BaseModel):
    kind: str = Field(max_length=20)
    code: str | None = Field(None, max_length=10)


class ApiModeIn(BaseModel):
    mode: str = Field("off", max_length=10)
    status_map: dict[str, Target] = Field(default_factory=dict, max_length=300)
    apply_map: dict[str, Target] = Field(default_factory=dict, max_length=300)
    categories: list[str] = Field(default_factory=list, max_length=50)


@router.put("")
def put_api_mode(body: ApiModeIn, principal: Principal = Depends(require(Perm.MANAGE_SETTINGS)), db: Session = Depends(get_db)) -> dict:
    before = apimode.get_config(db)["mode"]
    try:
        out = apimode.save_config(db, {**body.model_dump(), "status_map": {k: v.model_dump() for k, v in body.status_map.items()},
                                       "apply_map": {k: v.model_dump() for k, v in body.apply_map.items()}}, principal.username)
    except apimode.NotReady as exc:
        raise _not_ready(exc) from None
    except ValueError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from None
    record_activity(db, "API_MODE_SETTINGS", "SUCCESS", username=principal.username,
                    detail={"mode": out["mode"], "was": before, "status_values": len(out["status_map"]),
                            "application_values": len(out["apply_map"])})
    return out


@router.get("/coverage")
def api_coverage(_: Principal = Depends(require(Perm.VIEW_INSIGHTS)), db: Session = Depends(get_db)) -> dict:
    """What Pocket HRMS (and other APIs) deliver right now for each attendance input, and what is still manual."""
    from workforce.coverage import coverage
    return coverage(db)


@router.get("/compare")
def compare(day: date, _: Principal = Depends(require(Perm.VIEW_INSIGHTS)), settings: Settings = Depends(get_settings),
            db: Session = Depends(get_db)) -> dict:
    """Parallel run: the day computed from Pocket HRMS (nothing stored) next to the uploaded day, person by person."""
    try:
        return apimode.compare(db, settings, day)
    except apimode.NotReady as exc:
        raise _not_ready(exc) from None


class BuildIn(BaseModel):
    day: date
    refetch: bool = True             # re-fetch the day from Pocket HRMS first, so it is built on its final data


class RefetchIn(BaseModel):
    day: date


@router.post("/refetch")
def refetch(body: RefetchIn, principal: Principal = Depends(require(Perm.UPLOAD_AND_SEND)), settings: Settings = Depends(get_settings),
            db: Session = Depends(get_db)) -> dict:
    """Re-fetch one day's punches and day status from Pocket HRMS (the 10-minute sync only takes yesterday and today),
    for example before comparing an older day. Answer: status SUCCESS | FAILED | BUSY | NOT_CONFIGURED."""
    from integrations.pockethrms.refetch import refetch as do_refetch

    out = do_refetch(db, settings, body.day, body.day, principal.username)
    record_activity(db, "POCKET_REFETCH_DAY", out["status"], username=principal.username, detail={"day": body.day.isoformat()})
    return out


@router.post("/build")
def build(body: BuildIn, principal: Principal = Depends(require(Perm.UPLOAD_AND_SEND)), settings: Settings = Depends(get_settings),
          db: Session = Depends(get_db)) -> dict:
    """Build the day from Pocket HRMS (API mode on). A new version; the earlier one is kept. Emails wait for approval."""
    fetched = None
    if body.refetch:
        from integrations.pockethrms.refetch import refetch as do_refetch

        fetched = do_refetch(db, settings, body.day, body.day, principal.username)
    try:
        up, report = apimode.build_day(db, settings, body.day, principal.username)
    except apimode.NotReady as exc:
        raise _not_ready(exc) from None
    return {"date": up.report_date.isoformat(), "upload_id": up.upload_id, **report, "refetch": fetched}
