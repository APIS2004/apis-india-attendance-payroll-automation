"""Reports & Analytics (brief §12): data-synchronisation report and data-quality report, from stored data only."""

from __future__ import annotations

import io
import json
from datetime import date, datetime, timedelta, timezone

from fastapi import APIRouter, Depends, Query
from fastapi.responses import JSONResponse, Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from api.deps import get_db, require
from command_centre import service as cc
from database.models.daily import DayUpload
from database.models.sales import SalesDayUpload
from database.models.staff import PocketSyncRun
from security.permissions import Perm, Principal
import workforce

router = APIRouter(tags=["reports"])
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def _xlsx(sheets: list[tuple[str, list[str], list[list]]]) -> bytes:
    import xlsxwriter

    buf = io.BytesIO()
    wb = xlsxwriter.Workbook(buf, {"in_memory": True, "strings_to_formulas": False, "strings_to_urls": False})
    head = wb.add_format({"bold": True, "bg_color": "#0B2545", "font_color": "#FFFFFF"})
    for name, cols, rows in sheets:
        ws = wb.add_worksheet(name[:31])
        ws.write_row(0, 0, cols, head)
        for i, r in enumerate(rows, 1):
            ws.write_row(i, 0, ["" if v is None else v for v in r])
        ws.freeze_panes(1, 0)
        ws.autofilter(0, 0, max(len(rows), 1), max(len(cols) - 1, 0))
        for j, c in enumerate(cols):
            ws.set_column(j, j, max(12, min(48, len(c) + 4)))
    wb.close()
    return buf.getvalue()


def _download(content: bytes, stem: str) -> Response:
    return Response(content, media_type=XLSX, headers={"Content-Disposition": f'attachment; filename="{stem}_{date.today():%Y-%m-%d}.xlsx"'})


SYNC_COLS = ["Run", "API", "Status", "Started (UTC)", "Finished (UTC)", "Seconds", "Received", "Inserted", "Updated", "Unchanged",
             "Rejected", "Unmatched", "Error kind", "Error", "Triggered by", "From", "To"]


@router.get("/reports/sync")
def sync_report(days: int = Query(7, ge=1, le=31), fmt: str = Query("json", alias="format", pattern="^(json|xlsx)$"),
                _: Principal = Depends(require(Perm.VIEW_INSIGHTS)), db: Session = Depends(get_db)) -> Response:
    """Every Pocket HRMS synchronisation run of the last `days` days, with totals per API and status."""
    since = datetime.now(timezone.utc) - timedelta(days=days)
    runs = [cc._run_dict(r) | {"api": r.sync_type} for r in db.scalars(
        select(PocketSyncRun).where(PocketSyncRun.started_at >= since).order_by(PocketSyncRun.id.desc()))]
    totals: dict[str, dict] = {}
    for r in runs:
        t = totals.setdefault(r["api"], {"api": r["api"], "runs": 0, "SUCCESS": 0, "PARTIAL": 0, "FAILED": 0, "received": 0,
                                         "inserted": 0, "updated": 0, "rejected": 0})
        t["runs"] += 1
        t[r["status"]] = t.get(r["status"], 0) + 1
        for k, src in (("received", "fetched"), ("inserted", "inserted"), ("updated", "updated"), ("rejected", "rejected")):
            t[k] += r[src] or 0
    if fmt == "xlsx":
        rows = [[r["id"], r["api"], r["status"], r["started_at"], r["finished_at"], r["seconds"], r["fetched"], r["inserted"],
                 r["updated"], r["unchanged"], r["rejected"], r["unmatched"], r["error_kind"], r["error"], r["triggered_by"],
                 r["target_from"], r["target_to"]] for r in runs]
        tot_cols = ["API", "Runs", "Successful", "Partial", "Failed", "Received", "Inserted", "Updated", "Rejected"]
        tot = [[t["api"], t["runs"], t["SUCCESS"], t["PARTIAL"], t["FAILED"], t["received"], t["inserted"], t["updated"], t["rejected"]]
               for t in totals.values()]
        return _download(_xlsx([("Summary", tot_cols, tot), ("Runs", SYNC_COLS, rows)]), "pocket_hrms_sync_report")
    return JSONResponse({"days": days, "source": "Pocket HRMS sync log", "totals": list(totals.values()), "runs": runs})


@router.get("/reports/data-quality")
def data_quality_report(fmt: str = Query("json", alias="format", pattern="^(json|xlsx)$"),
                        _: Principal = Depends(require(Perm.VIEW_INSIGHTS)), db: Session = Depends(get_db)) -> Response:
    """Every open data-quality item, each with its source and rule: local masters vs Pocket HRMS, the latest Bizom day's
    Pocket HRMS exceptions and the latest Module 1 day's check against Pocket HRMS. Information for HR - not misconduct."""
    from daily import reconcile

    items: list[dict] = []
    for c in workforce.conflicts(db):
        items.append({"area": "Employee masters", "source": " vs ".join(c.sources), "code": c.code, "kind": c.kind, "detail": c.detail,
                      "date": None})
    sl = db.scalar(select(SalesDayUpload).where(SalesDayUpload.is_current.is_(True)).order_by(SalesDayUpload.report_date.desc()))
    if sl is not None:
        sm = json.loads(sl.summary or "{}")
        from sales import pocket_match
        for e in pocket_match.for_upload(db, sl.upload_id).get("exceptions", []):
            items.append({"area": "Sales (Bizom) vs Pocket HRMS", "source": "Bizom + Pocket HRMS", "code": e["code"], "kind": e["reason"],
                          "detail": e["explanation"] + (f" (Bizom: {e['bizom_name']}; Pocket HRMS: {e['pocket_name']})" if e.get("pocket_name") else ""),
                          "date": sl.report_date.isoformat()})
        for rid in sm.get("missing_reports") or []:
            items.append({"area": "Sales (Bizom) completeness", "source": "Bizom uploads", "code": None, "kind": "MISSING_REPORT",
                          "detail": f"Bizom report {rid} not uploaded - the day is incomplete and prepares no emails",
                          "date": sl.report_date.isoformat()})
    up = db.scalar(select(DayUpload).where(DayUpload.is_current.is_(True)).order_by(DayUpload.report_date.desc()))
    if up is not None:
        rec = reconcile.reconcile_day(db, up)
        for section, label in (("identity", "Head Office file vs Pocket HRMS master"), ("punches", "Head Office punches vs Pocket HRMS API")):
            for i in rec[section]["items"]:
                items.append({"area": label, "source": "Attendance Summary + Pocket HRMS", "code": i["code"], "kind": i["kind"],
                              "detail": i["explanation"], "date": rec["date"]})
    from integrations.pockethrms.mastersync import lookup_gaps
    for g in lookup_gaps(db):                     # P12: values not on Pocket HRMS's official lists
        items.append({"area": "Local values vs Pocket HRMS lists", "source": g["source"], "code": None,
                      "kind": f"NOT_ON_POCKET_LIST_{g['field']}", "detail": g["detail"], "date": None})
    by_area: dict[str, int] = {}
    for i in items:
        by_area[i["area"]] = by_area.get(i["area"], 0) + 1
    if fmt == "xlsx":
        from core.safecsv import cell
        return _download(_xlsx([("Summary", ["Area", "Items"], [[a, n] for a, n in by_area.items()]),
                                ("Items", ["Area", "Source", "Date", "Employee code", "Kind", "Detail"],
                                 [[cell(i["area"]), cell(i["source"]), i["date"], cell(i["code"]), i["kind"], cell(i["detail"])]
                                  for i in items])]), "data_quality_report")
    return JSONResponse({"generated": datetime.now(timezone.utc).isoformat(), "total": len(items), "by_area": by_area, "items": items})
