"""Reports & Analytics API (phase P9): trends, patterns, comparisons and labelled projections from stored data."""

from __future__ import annotations

from datetime import date, timedelta

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from analytics import service
from api.deps import get_db, require
from database.models.daily import DayUpload
from database.models.sales import SalesDayUpload
from security.permissions import Perm, Principal

router = APIRouter(tags=["analytics"])
MAX_DAYS = 366


def _range(db: Session, model, start: date | None, end: date | None, days: int) -> tuple[date, date]:
    if end is None:
        end = db.scalar(select(func.max(model.report_date)).where(model.is_current.is_(True))) or date.today()
    start = start or end - timedelta(days=days - 1)
    if start > end:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "The start date is after the end date.")
    if (end - start).days + 1 > MAX_DAYS:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, f"Choose at most {MAX_DAYS} days.")
    return start, end


@router.get("/analytics/scopes")
def scopes(_: Principal = Depends(require(Perm.VIEW_INSIGHTS)), db: Session = Depends(get_db)) -> list[dict]:
    return service.m1_scopes(db)


@router.get("/analytics/attendance")
def attendance(start: date | None = Query(None, alias="from"), end: date | None = Query(None, alias="to"),
               days: int = Query(90, ge=7, le=MAX_DAYS), scope: str = "ALL", horizon: int = Query(7, ge=1, le=service.MAX_HORIZON),
               _: Principal = Depends(require(Perm.VIEW_INSIGHTS)), db: Session = Depends(get_db)) -> dict:
    """Head Office attendance over a range for one scope (company, a category or an HOD), compared with the previous
    period of the same length, by weekday and HOD, plus a short labelled projection."""
    if scope != "ALL" and scope not in {s["value"] for s in service.m1_scopes(db)}:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Unknown scope.")
    s, e = _range(db, DayUpload, start, end, days)
    return service.m1_attendance(db, s, e, scope, horizon)


@router.get("/analytics/sales")
def sales(start: date | None = Query(None, alias="from"), end: date | None = Query(None, alias="to"),
          days: int = Query(90, ge=7, le=MAX_DAYS), horizon: int = Query(7, ge=1, le=service.MAX_HORIZON),
          _: Principal = Depends(require(Perm.VIEW_INSIGHTS)), db: Session = Depends(get_db)) -> dict:
    s, e = _range(db, SalesDayUpload, start, end, days)
    return service.m2_attendance(db, s, e, horizon)


@router.get("/analytics/workforce")
def workforce(months: int = Query(12, ge=3, le=36), _: Principal = Depends(require(Perm.VIEW_INSIGHTS)),
              db: Session = Depends(get_db)) -> dict:
    return service.workforce(db, months)
