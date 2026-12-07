"""Data platform screens: data-quality issues (open / resolve / dismiss), the ingest batch log and request timings."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from api.deps import get_db, require
from database.models.platform import DqIssue, DqRule, IngestBatch, IngestSource, LatencyDaily
from ingestion import dq
from security.audit import record_activity
from security.permissions import Perm, Principal

router = APIRouter(tags=["data-platform"])


def _issue(i: DqIssue) -> dict:
    return {"id": i.id, "rule": i.rule, "entity_key": i.entity_key, "detail": i.detail, "status": i.status,
            "first_seen_at": i.first_seen_at, "last_seen_at": i.last_seen_at, "seen_count": i.seen_count,
            "resolved_at": i.resolved_at, "resolved_by": i.resolved_by, "note": i.note}


@router.get("/data-issues")
def list_issues(status_: str = Query("OPEN", alias="status", pattern="^(OPEN|RESOLVED|DISMISSED|ALL)$"),
                rule: str = "", limit: int = Query(200, ge=1, le=1000),
                _: Principal = Depends(require(Perm.VIEW_INSIGHTS)), db: Session = Depends(get_db)) -> dict:
    q = select(DqIssue).order_by(DqIssue.last_seen_at.desc(), DqIssue.id.desc()).limit(limit)
    if status_ != "ALL":
        q = q.where(DqIssue.status == status_)
    if rule:
        q = q.where(DqIssue.rule == rule)
    counts = dict(db.execute(select(DqIssue.rule, func.count()).where(DqIssue.status == "OPEN")
                             .group_by(DqIssue.rule)).all())
    rules = [{"code": r.code, "title": r.title, "severity": r.severity, "description": r.description,
              "open": counts.get(r.code, 0)} for r in db.scalars(select(DqRule).where(DqRule.active.is_(True))
                                                                   .order_by(DqRule.code))]
    return {"issues": [_issue(i) for i in db.scalars(q)], "rules": rules}


@router.post("/data-issues/run")
def run_checks(principal: Principal = Depends(require(Perm.MANAGE_SETTINGS)), db: Session = Depends(get_db)) -> dict:
    out = dq.run_checks(db)
    record_activity(db, "DQ_RUN", "SUCCESS", username=principal.username, detail=out)
    return out


class IssueStatusIn(BaseModel):
    status: str = Field(pattern="^(OPEN|RESOLVED|DISMISSED)$")
    note: str | None = Field(None, max_length=500)


@router.patch("/data-issues/{issue_id}")
def set_issue_status(issue_id: int, body: IssueStatusIn, principal: Principal = Depends(require(Perm.MANAGE_EMPLOYEES)),
                     db: Session = Depends(get_db)) -> dict:
    issue = dq.set_status(db, issue_id, body.status, principal.username, body.note)
    if issue is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such issue.")
    return _issue(issue)


@router.get("/ingest/sources")
def sources(_: Principal = Depends(require(Perm.MANAGE_SETTINGS)), db: Session = Depends(get_db)) -> dict:
    last = {s: (st, at) for s, st, at in db.execute(
        select(IngestBatch.source, IngestBatch.status, IngestBatch.started_at)
        .where(IngestBatch.id.in_(select(func.max(IngestBatch.id)).group_by(IngestBatch.source))))}
    return {"sources": [{"name": s.name, "kind": s.kind, "title": s.title, "owner": s.owner, "schedule": s.schedule,
                         "target": s.target, "personal_data": s.personal_data, "retention_days": s.retention_days,
                         "active": s.active, "last_status": last.get(s.name, (None, None))[0],
                         "last_started_at": last.get(s.name, (None, None))[1]}
                        for s in db.scalars(select(IngestSource).order_by(IngestSource.name))]}


@router.get("/ingest/batches")
def batches(source: str = "", before: int | None = Query(None, ge=1), limit: int = Query(50, ge=1, le=500),
            _: Principal = Depends(require(Perm.MANAGE_SETTINGS)), db: Session = Depends(get_db)) -> dict:
    q = select(IngestBatch).order_by(IngestBatch.id.desc()).limit(limit)
    if source:
        q = q.where(IngestBatch.source == source)
    if before:
        q = q.where(IngestBatch.id < before)
    rows = list(db.scalars(q))
    return {"batches": [{"id": b.id, "source": b.source, "status": b.status, "started_at": b.started_at,
                         "finished_at": b.finished_at, "actor": b.actor, "file_name": b.file_name,
                         "duplicate_of": b.duplicate_of, "target_ref": b.target_ref, "rows_seen": b.rows_seen,
                         "rows_new": b.rows_new, "rows_unchanged": b.rows_unchanged, "detail": b.detail}
                        for b in rows],
            "next_before": rows[-1].id if len(rows) == limit else None}


@router.get("/ops/latency")
def latency(days: int = Query(7, ge=1, le=90), _: Principal = Depends(require(Perm.MANAGE_SETTINGS)),
            db: Session = Depends(get_db)) -> dict:
    from datetime import timedelta

    from core.timeutils import today_ist
    from dataplatform import latency as lat

    since = today_ist() - timedelta(days=days - 1)
    stored = [{"day": r.day, "route": r.route, "count": r.count, "p50_ms": r.p50_ms, "p95_ms": r.p95_ms,
               "p99_ms": r.p99_ms, "max_ms": r.max_ms, "over_budget": r.over_budget}
              for r in db.scalars(select(LatencyDaily).where(LatencyDaily.day >= since)
                                  .order_by(LatencyDaily.day.desc(), LatencyDaily.route))]
    return {"days": stored, "live": lat.snapshot(), "budgets": [{"prefix": p, "ms": ms} for p, ms in lat.BUDGETS]}
