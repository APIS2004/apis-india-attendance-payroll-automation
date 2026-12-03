"""Module 4 payroll: salary master, payroll policy, monthly runs (prepare -> submit -> approve -> lock), exports, payslips.

Permissions
  VIEW_PAYROLL     see the dashboard, salary master (bank / PAN masked), runs, exports, payslip previews
  RUN_PAYROLL      change the salary master, import the HO salary sheet, prepare / calculate / submit a run, month inputs
  APPROVE_PAYROLL  payroll policy (edit, record APIS approval), approve / send back / lock runs, share payslips

Every change is in the audit log; run steps are also in the run's own trail (payroll_event).
"""

from __future__ import annotations

import json
from collections import Counter

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile, status
from fastapi.responses import Response
from pydantic import BaseModel, Field, ValidationError
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from api.deps import get_db, get_settings, require
from core.config import Settings
from database.models.payroll import PayrollEmployee, PayrollEmployeeChange, PayrollLine, PayrollRun
from database.models.staff import PocketEmployee
from payroll import dispatch, master, runs
from payroll.policy import REIMBURSEMENTS, approve_policy, get_policy, save_policy
from payroll.sheet_import import SheetError
from security.audit import record_activity
from security.permissions import Perm, Principal

router = APIRouter(prefix="/payroll", tags=["payroll"])
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def _err(exc: Exception) -> HTTPException:
    if isinstance(exc, runs.RunError):
        return HTTPException(exc.status_code, str(exc))
    if isinstance(exc, ValidationError):
        e = exc.errors()[0]
        return HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, f"{'.'.join(str(x) for x in e['loc'])}: {e['msg']}")
    return HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc))


async def _read(file: UploadFile, settings: Settings) -> bytes:
    limit = settings.uploads.max_file_size_mb * 1024 * 1024
    data = await file.read(limit + 1)
    if len(data) > limit:
        raise HTTPException(status.HTTP_413_CONTENT_TOO_LARGE, f"File is larger than {settings.uploads.max_file_size_mb} MB.")
    if not (file.filename or "").lower().endswith((".xlsx", ".xlsm")):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Upload an Excel workbook (.xlsx).")
    return data


def _run(db: Session, run_id: int) -> PayrollRun:
    try:
        return runs.get_run(db, run_id)
    except runs.RunError:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such payroll run") from None


# ---------------------------------------------------------------- dashboard
@router.get("/overview")
def overview(_: Principal = Depends(require(Perm.VIEW_PAYROLL)), db: Session = Depends(get_db)) -> dict:
    policy = get_policy(db)
    emps = list(db.scalars(select(PayrollEmployee)))
    active = [e for e in emps if e.is_active]
    pocket_active = {c for (c,) in db.execute(select(PocketEmployee.code).where(PocketEmployee.is_active.is_(True),
                                                                                   PocketEmployee.missing_since.is_(None)))}
    in_master = {e.code for e in emps}
    run_rows = list(db.scalars(select(PayrollRun).order_by(PayrollRun.month.desc()).limit(24)))
    return {
        "policy": {"approved": policy.approved, "version": policy.version, "approved_by": policy.approved_by,
                   "approved_at": policy.approved_at, "approval_reference": policy.approval_reference,
                   "cutoff_day": policy.policy.cutoff_day, "payslips_enabled": policy.payslips.enabled,
                   "auto_send": policy.payslips.auto_send_on_approval,
                   "approvers": [a.model_dump() for a in policy.policy.approvers]},
        "master": {"employees": len(emps), "active": len(active), "monthly_ctc": round(sum(float(e.ctc) for e in active), 2),
                   "no_email": sum(1 for e in active if not e.email),
                   "no_bank": sum(1 for e in active if not e.bank_account or not e.ifsc),
                   "no_pan": sum(1 for e in active if not e.pan),
                   "pocket_without_master": len(pocket_active - in_master) if pocket_active else None,
                   "last_change": db.scalar(select(func.max(PayrollEmployeeChange.occurred_at)))},
        "runs": [runs.run_dict(r) | {"payslips": dispatch.status_counts(db, r)} for r in run_rows],
    }


# ---------------------------------------------------------------- policy
@router.get("/policy")
def policy_get(_: Principal = Depends(require(Perm.VIEW_PAYROLL)), db: Session = Depends(get_db)) -> dict:
    return {"policy": get_policy(db).model_dump(mode="json"), "reimbursements": [{"key": k, "label": label}
                                                                                for k, label in REIMBURSEMENTS]}


@router.put("/policy")
def policy_put(body: dict, principal: Principal = Depends(require(Perm.APPROVE_PAYROLL)), db: Session = Depends(get_db)) -> dict:
    try:
        p = save_policy(db, body, principal.username)
    except (ValidationError, ValueError) as exc:
        raise _err(exc) from None
    record_activity(db, "PAYROLL_POLICY", "SUCCESS", username=principal.username,
                    detail={"version": p.version, "approved": p.approved})
    return {"policy": p.model_dump(mode="json")}


class PolicyApproval(BaseModel):
    reference: str | None = Field(default=None, max_length=300)    # e.g. "Board note FIN/2026/14, 28-Nov-2026"


@router.post("/policy/approve")
def policy_approve(body: PolicyApproval, principal: Principal = Depends(require(Perm.APPROVE_PAYROLL)),
                   db: Session = Depends(get_db)) -> dict:
    p = approve_policy(db, principal.username, body.reference)
    record_activity(db, "PAYROLL_POLICY_APPROVED", "SUCCESS", username=principal.username,
                    detail={"version": p.version, "reference": body.reference})
    return {"policy": p.model_dump(mode="json")}


# ---------------------------------------------------------------- salary master
@router.get("/employees")
def employees(_: Principal = Depends(require(Perm.VIEW_PAYROLL)), db: Session = Depends(get_db)) -> dict:
    rows = [master.to_dict(e) for e in db.scalars(select(PayrollEmployee).order_by(PayrollEmployee.code))]
    return {"employees": rows, "reimbursements": [{"key": k, "label": label} for k, label in REIMBURSEMENTS]}


@router.get("/employees/{code}")
def employee(code: str, reveal: bool = Query(False), principal: Principal = Depends(require(Perm.VIEW_PAYROLL)),
             db: Session = Depends(get_db)) -> dict:
    e = db.get(PayrollEmployee, code.upper())
    if e is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Not in the salary master")
    if reveal:
        record_activity(db, "PAYROLL_REVEAL", "SUCCESS", username=principal.username, detail={"code": e.code})
    history = [{"action": h.action, "changes": json.loads(h.changes), "source": h.source, "actor": h.actor,
                "at": h.occurred_at.isoformat()} for h in db.scalars(
        select(PayrollEmployeeChange).where(PayrollEmployeeChange.employee_code == e.code)
        .order_by(PayrollEmployeeChange.id.desc()).limit(50))]
    from payroll.engine import fixed_structure

    return {"employee": master.to_dict(e, reveal=reveal), "history": history,
            "structure": fixed_structure(master.engine_master(e), get_policy(db))}


@router.put("/employees/{code}")
def employee_put(code: str, body: dict, principal: Principal = Depends(require(Perm.RUN_PAYROLL)),
                 db: Session = Depends(get_db)) -> dict:
    for k in master.SENSITIVE:              # masked values sent back unchanged must not overwrite the real ones
        if isinstance(body.get(k), str) and "*" in body[k]:
            body.pop(k)
    try:
        e, changes = master.apply_changes(db, code, body, principal.username, "MANUAL")
    except ValueError as exc:
        raise _err(exc) from None
    record_activity(db, "PAYROLL_MASTER_EDIT", "SUCCESS", username=principal.username,
                    detail={"code": e.code, "fields": sorted(changes)})
    return {"employee": master.to_dict(e), "changed": sorted(changes)}


@router.post("/employees/import-sheet")
async def import_sheet(file: UploadFile = File(...), password: str | None = Form(None), month: str | None = Form(None),
                       deactivate_missing: bool = Form(False), principal: Principal = Depends(require(Perm.RUN_PAYROLL)),
                       settings: Settings = Depends(get_settings), db: Session = Depends(get_db)) -> dict:
    """The HO salary sheet: updates the salary master; with `month`, also that DRAFT run's month inputs."""
    data = await _read(file, settings)
    try:
        out = master.import_salary_sheet(db, data, password or None, get_policy(db), principal.username, deactivate_missing)
    except SheetError as exc:
        raise _err(exc) from None
    month_inputs = out.pop("month_inputs")
    if month:
        run = db.scalar(select(PayrollRun).where(PayrollRun.month == month))
        try:
            if run is None:
                run = runs.create_run(db, month, principal.username)
            out["inputs"] = runs.import_inputs(db, run, runs.sheet_month_inputs(month_inputs), principal.username,
                                               f"salary sheet {file.filename}")
        except runs.RunError as exc:
            raise _err(exc) from None
        out["run_id"] = run.id
    record_activity(db, "PAYROLL_SHEET_IMPORT", "SUCCESS", username=principal.username,
                    detail={k: out[k] for k in ("rows", "added", "updated", "unchanged", "deactivated")} | {"month": month})
    return out


@router.get("/employees-details/template")
def details_template(principal: Principal = Depends(require(Perm.RUN_PAYROLL)), db: Session = Depends(get_db)) -> Response:
    record_activity(db, "PAYROLL_DETAILS_EXPORT", "SUCCESS", username=principal.username)
    return Response(master.details_template(db), media_type=XLSX,
                    headers={"Content-Disposition": 'attachment; filename="APIS_Payroll_Employee_Details.xlsx"'})


@router.post("/employees-details/import")
async def details_import(file: UploadFile = File(...), password: str | None = Form(None),
                         principal: Principal = Depends(require(Perm.RUN_PAYROLL)), settings: Settings = Depends(get_settings),
                         db: Session = Depends(get_db)) -> dict:
    data = await _read(file, settings)
    try:
        out = master.import_details(db, data, password or None, principal.username)
    except SheetError as exc:
        raise _err(exc) from None
    record_activity(db, "PAYROLL_DETAILS_IMPORT", "SUCCESS", username=principal.username,
                    detail={"updated": out["updated"], "errors": len(out["errors"])})
    return out


# ---------------------------------------------------------------- runs
class RunIn(BaseModel):
    month: str = Field(pattern=r"^\d{4}-\d{2}$")


class Comment(BaseModel):
    comment: str | None = Field(default=None, max_length=1000)


@router.get("/runs")
def run_list(_: Principal = Depends(require(Perm.VIEW_PAYROLL)), db: Session = Depends(get_db)) -> dict:
    return {"runs": [runs.run_dict(r) for r in db.scalars(select(PayrollRun).order_by(PayrollRun.month.desc()))]}


@router.post("/runs")
def run_create(body: RunIn, principal: Principal = Depends(require(Perm.RUN_PAYROLL)), db: Session = Depends(get_db)) -> dict:
    try:
        run = runs.create_run(db, body.month, principal.username)
    except runs.RunError as exc:
        raise _err(exc) from None
    record_activity(db, "PAYROLL_RUN_CREATE", "SUCCESS", username=principal.username, detail={"month": run.month})
    return runs.run_dict(run)


@router.get("/runs/{run_id}")
def run_get(run_id: int, _: Principal = Depends(require(Perm.VIEW_PAYROLL)), db: Session = Depends(get_db)) -> dict:
    run = _run(db, run_id)
    lines = [runs.line_dict(ln) for ln in db.scalars(select(PayrollLine).where(PayrollLine.run_id == run.id)
                                                       .order_by(PayrollLine.employee_code))]
    checks = Counter(c["code"] for ln in lines for c in ln["checks"])
    return {"run": runs.run_dict(run), "lines": lines, "events": runs.events(db, run.id),
            "check_labels": runs.CHECK_LABELS, "check_counts": dict(checks),
            "payslip_blockers": dispatch.blockers(db, run), "payslips": dispatch.status_counts(db, run)}


@router.get("/runs/{run_id}/lines/{code}")
def line_get(run_id: int, code: str, _: Principal = Depends(require(Perm.VIEW_PAYROLL)), db: Session = Depends(get_db)) -> dict:
    ln = db.scalar(select(PayrollLine).where(PayrollLine.run_id == run_id, PayrollLine.employee_code == code.upper()))
    if ln is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Not in this run")
    return runs.line_dict(ln, detail=True)


@router.post("/runs/{run_id}/calculate")
def run_calculate(run_id: int, principal: Principal = Depends(require(Perm.RUN_PAYROLL)), db: Session = Depends(get_db)) -> dict:
    run = _run(db, run_id)
    try:
        runs.calculate_run(db, run, principal.username)
    except runs.RunError as exc:
        raise _err(exc) from None
    return runs.run_dict(run)


@router.put("/runs/{run_id}/lines/{code}/inputs")
def line_inputs(run_id: int, code: str, body: dict, principal: Principal = Depends(require(Perm.RUN_PAYROLL)),
                db: Session = Depends(get_db)) -> dict:
    run = _run(db, run_id)
    try:
        ln = runs.update_inputs(db, run, code, body, principal.username)
    except (runs.RunError, ValueError) as exc:
        raise _err(exc) from None
    record_activity(db, "PAYROLL_INPUTS", "SUCCESS", username=principal.username,
                    detail={"month": run.month, "code": ln.employee_code, "fields": sorted(body)})
    return runs.line_dict(ln, detail=True)


@router.post("/runs/{run_id}/inputs/import")
async def inputs_import(run_id: int, file: UploadFile = File(...), password: str | None = Form(None),
                        principal: Principal = Depends(require(Perm.RUN_PAYROLL)), settings: Settings = Depends(get_settings),
                        db: Session = Depends(get_db)) -> dict:
    run = _run(db, run_id)
    data = await _read(file, settings)
    try:
        rows = runs.read_inputs_workbook(data, password or None)
        out = runs.import_inputs(db, run, rows, principal.username, f"inputs workbook {file.filename}")
    except (runs.RunError, SheetError) as exc:
        raise _err(exc) from None
    record_activity(db, "PAYROLL_INPUTS_IMPORT", "SUCCESS", username=principal.username,
                    detail={"month": run.month, "applied": out["applied"]})
    return out


def _step(action: str, run_id: int, principal: Principal, db: Session, fn) -> dict:
    run = _run(db, run_id)
    try:
        fn(run)
    except runs.RunError as exc:
        db.rollback()                         # a refused step changes nothing ...
        record_activity(db, f"PAYROLL_{action}", "DENIED" if isinstance(exc, runs.ApprovalError) else "FAILED",
                        username=principal.username, detail={"month": run.month, "reason": str(exc)})
        db.commit()                           # ... but the refusal stays in the audit log
        raise _err(exc) from None
    record_activity(db, f"PAYROLL_{action}", "SUCCESS", username=principal.username, detail={"month": run.month})
    return runs.run_dict(run)


@router.post("/runs/{run_id}/submit")
def run_submit(run_id: int, body: Comment, principal: Principal = Depends(require(Perm.RUN_PAYROLL)),
               db: Session = Depends(get_db)) -> dict:
    return _step("SUBMIT", run_id, principal, db, lambda r: runs.submit(db, r, principal.username, body.comment))


@router.post("/runs/{run_id}/approve")
def run_approve(run_id: int, body: Comment, principal: Principal = Depends(require(Perm.APPROVE_PAYROLL)),
                settings: Settings = Depends(get_settings), db: Session = Depends(get_db)) -> dict:
    return _step("APPROVE", run_id, principal, db,
                 lambda r: runs.approve(db, r, principal.username, body.comment, settings.auth.mode == "local"))


@router.post("/runs/{run_id}/reject")
def run_reject(run_id: int, body: Comment, principal: Principal = Depends(require(Perm.APPROVE_PAYROLL)),
               db: Session = Depends(get_db)) -> dict:
    return _step("REJECT", run_id, principal, db, lambda r: runs.reject(db, r, principal.username, body.comment))


@router.post("/runs/{run_id}/lock")
def run_lock(run_id: int, principal: Principal = Depends(require(Perm.APPROVE_PAYROLL)),
             settings: Settings = Depends(get_settings), db: Session = Depends(get_db)) -> dict:
    out = _step("LOCK", run_id, principal, db, lambda r: runs.lock(db, r, principal.username))
    run = _run(db, run_id)
    out["payslips"] = dispatch.prepare(db, run)
    if get_policy(db).payslips.auto_send_on_approval and not dispatch.blockers(db, run):
        out["auto_send"] = dispatch.send_payslips(db, settings, run, principal.username)
    return out


@router.delete("/runs/{run_id}")
def run_delete(run_id: int, principal: Principal = Depends(require(Perm.RUN_PAYROLL)), db: Session = Depends(get_db)) -> dict:
    run = _run(db, run_id)
    month = run.month
    try:
        runs.delete_run(db, run, principal.username)
    except runs.RunError as exc:
        raise _err(exc) from None
    record_activity(db, "PAYROLL_RUN_DELETE", "SUCCESS", username=principal.username, detail={"month": month})
    return {"deleted": month}


@router.get("/runs/{run_id}/export")
def run_export(run_id: int, principal: Principal = Depends(require(Perm.VIEW_PAYROLL)), db: Session = Depends(get_db)) -> Response:
    run = _run(db, run_id)
    record_activity(db, "PAYROLL_EXPORT", "SUCCESS", username=principal.username, detail={"month": run.month})
    suffix = "" if run.status == "LOCKED" else f"_{run.status}"
    return Response(runs.export_workbook(db, run), media_type=XLSX,
                    headers={"Content-Disposition": f'attachment; filename="APIS_Payroll_{run.month}{suffix}.xlsx"'})


# ---------------------------------------------------------------- payslips
@router.get("/runs/{run_id}/payslips/{code}.pdf")
def payslip(run_id: int, code: str, principal: Principal = Depends(require(Perm.VIEW_PAYROLL)),
            db: Session = Depends(get_db)) -> Response:
    """Preview / download one payslip (no password: the viewer is already signed in with payroll access)."""
    run = _run(db, run_id)
    ln = db.scalar(select(PayrollLine).where(PayrollLine.run_id == run.id, PayrollLine.employee_code == code.upper()))
    if ln is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Not in this run")
    pdf, _ = dispatch.payslip_pdf(run, ln, with_password=False)
    record_activity(db, "PAYSLIP_VIEW", "SUCCESS", username=principal.username, detail={"month": run.month, "code": ln.employee_code})
    return Response(pdf, media_type="application/pdf",
                    headers={"Content-Disposition": f'inline; filename="Payslip_{ln.employee_code}_{run.month}.pdf"'})


@router.get("/runs/{run_id}/payslips")
def payslips(run_id: int, _: Principal = Depends(require(Perm.VIEW_PAYROLL)), db: Session = Depends(get_db)) -> dict:
    run = _run(db, run_id)
    if run.status == "LOCKED":
        dispatch.prepare(db, run)
    return {"run": runs.run_dict(run), "rows": dispatch.dispatch_rows(db, run), "status": dispatch.status_counts(db, run),
            "blockers": dispatch.blockers(db, run)}


class SendIn(BaseModel):
    codes: list[str] | None = Field(default=None, max_length=5000)
    resend: bool = False


@router.post("/runs/{run_id}/payslips/send")
def payslips_send(run_id: int, body: SendIn, principal: Principal = Depends(require(Perm.APPROVE_PAYROLL)),
                  settings: Settings = Depends(get_settings), db: Session = Depends(get_db)) -> dict:
    run = _run(db, run_id)
    if body.resend and not body.codes:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Choose the employees to send their payslip again.")
    try:
        return dispatch.send_payslips(db, settings, run, principal.username, body.codes, body.resend)
    except runs.RunError as exc:
        raise _err(exc) from None
