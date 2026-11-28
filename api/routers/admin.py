"""Administration (brief §3 item 8): the audit log, read-only. Who did what, when, with which outcome."""

from __future__ import annotations

import json

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from api.deps import get_db, require
from database.models.audit import UserActivityLog
from security.permissions import Perm, Principal

router = APIRouter(tags=["administration"])


@router.get("/admin/audit")
def audit_log(action: str = "", username: str = "", outcome: str = Query("", pattern="^(|SUCCESS|FAILED|DENIED)$"),
              before_id: int | None = None, limit: int = Query(100, ge=1, le=500),
              _: Principal = Depends(require(Perm.ADMIN_USERS)), db: Session = Depends(get_db)) -> dict:
    """Newest first. Details were redacted when written (security/audit.py): no passwords, tokens or file contents."""
    q = select(UserActivityLog)
    if action:
        q = q.where(UserActivityLog.action == action)
    if username:
        q = q.where(func.lower(UserActivityLog.username) == username.strip().lower())
    if outcome:
        q = q.where(UserActivityLog.outcome == outcome)
    if before_id:
        q = q.where(UserActivityLog.activity_id < before_id)
    rows = list(db.scalars(q.order_by(UserActivityLog.activity_id.desc()).limit(limit + 1)))
    more = len(rows) > limit
    rows = rows[:limit]
    actions = [a for (a,) in db.execute(select(UserActivityLog.action).distinct().order_by(UserActivityLog.action))]

    def detail(v: str | None):
        try:
            return json.loads(v) if v else None
        except ValueError:
            return v
    return {"actions": actions, "more": more, "next_before_id": rows[-1].activity_id if more and rows else None,
            "entries": [{"id": r.activity_id, "at": r.occurred_at.isoformat(), "username": r.username, "action": r.action,
                         "outcome": r.outcome, "detail": detail(r.detail)} for r in rows]}
