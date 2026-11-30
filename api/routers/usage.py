"""Roadmap step 0: which screens HR really opens, so the redesign starts from measured use, not guesses.

The shell reports each page it shows (POST /usage/page-view); the count is kept per day, page and role only - never a
user id, name, query string or anything on the page. Administrators read the totals (GET /admin/usage).
At 40 pages x 3 roles the table grows by at most ~120 small rows a day.
"""

from __future__ import annotations

import math
from datetime import timedelta

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from api.deps import current_principal, get_db, require
from api.navigation import PAGES
from core.timeutils import today_ist
from database.models.audit import PageViewDaily
from security.authorization import has_permission
from security.permissions import Perm, Principal, Role

router = APIRouter(tags=["administration"])

EXTRA_SLUGS = {"account": "My account"}          # routed screens that are not menu pages
TOP_SHARE = 0.2                                 # "the top 20% of pages" the roadmap builds first


class PageViewIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    slug: str = Field(min_length=1, max_length=64)


def role_of(principal: Principal) -> str:
    """One word per user for the counts: the strongest role held."""
    for role in (Role.ADMIN, Role.PAYROLL, Role.HR, Role.VIEWER):
        if role.value in principal.roles:
            return role.value
    return "OTHER"


def _countable(principal: Principal, slug: str) -> bool:
    if slug in EXTRA_SLUGS:
        return True
    spec = next((p for p in PAGES if p.slug == slug), None)
    return spec is not None and has_permission(principal, spec.permission)


@router.post("/usage/page-view", status_code=status.HTTP_204_NO_CONTENT)
def page_view(body: PageViewIn, principal: Principal = Depends(current_principal), db: Session = Depends(get_db)) -> Response:
    if not _countable(principal, body.slug):
        raise HTTPException(422, "Unknown page")
    key = {"day": today_ist(), "slug": body.slug, "role": role_of(principal)}
    bump = (update(PageViewDaily)
            .where(PageViewDaily.day == key["day"], PageViewDaily.slug == key["slug"], PageViewDaily.role == key["role"])
            .values(views=PageViewDaily.views + 1))
    if db.execute(bump).rowcount == 0:
        try:
            with db.begin_nested():                 # first view of the day: insert; a parallel first view wins the race
                db.add(PageViewDaily(**key, views=1))
        except IntegrityError:
            db.execute(bump)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/admin/usage")
def usage(days: int = Query(30, ge=1, le=400), _: Principal = Depends(require(Perm.ADMIN_USERS)),
          db: Session = Depends(get_db)) -> dict:
    """Page opens in the last `days` days (IST), most used first, with each page's share and the top-20% mark."""
    to = today_ist()
    start = to - timedelta(days=days - 1)
    rows = db.execute(
        select(PageViewDaily.slug, PageViewDaily.role, func.sum(PageViewDaily.views), func.max(PageViewDaily.day))
        .where(PageViewDaily.day >= start, PageViewDaily.day <= to)
        .group_by(PageViewDaily.slug, PageViewDaily.role)
    ).all()
    active_days = db.scalar(select(func.count(func.distinct(PageViewDaily.day)))
                            .where(PageViewDaily.day >= start, PageViewDaily.day <= to)) or 0

    specs = {p.slug: p for p in PAGES}
    stats: dict[str, dict] = {}
    for slug, role, views, last in rows:
        s = stats.setdefault(slug, {"views": 0, "by_role": {}, "last_day": None})
        s["views"] += int(views or 0)
        s["by_role"][role] = s["by_role"].get(role, 0) + int(views or 0)
        s["last_day"] = max(filter(None, (s["last_day"], last)))
    total = sum(s["views"] for s in stats.values())
    top_n = math.ceil(len(PAGES) * TOP_SHARE)

    def describe(slug: str) -> dict:
        spec = specs.get(slug)
        return {"slug": slug, "title": spec.title if spec else EXTRA_SLUGS.get(slug, slug),
                "section": spec.section if spec else "-"}

    ranked = sorted(stats.items(), key=lambda kv: (-kv[1]["views"], kv[0]))
    pages, running = [], 0
    for rank, (slug, s) in enumerate(ranked, start=1):
        running += s["views"]
        pages.append({**describe(slug), "rank": rank, "views": s["views"], "by_role": s["by_role"],
                      "per_active_day": round(s["views"] / active_days, 1) if active_days else 0,
                      "share": round(100 * s["views"] / total, 1) if total else 0,
                      "cumulative_share": round(100 * running / total, 1) if total else 0,
                      "top": rank <= top_n, "last_day": s["last_day"].isoformat() if s["last_day"] else None})
    never = [describe(p.slug) for p in PAGES if p.slug not in stats and not p.hidden]
    return {"from": start.isoformat(), "to": to.isoformat(), "days": days, "active_days": active_days, "total": total,
            "top_n": top_n, "page_count": len(PAGES), "pages": pages, "never_opened": never}
