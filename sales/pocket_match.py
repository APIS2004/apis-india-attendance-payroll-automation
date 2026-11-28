"""Bizom employees matched against the Pocket HRMS employee master (phase P5; decision D1).

Pocket HRMS is the authoritative employee master. For every person in a Bizom day this records how their Bizom code
matches Pocket HRMS - it does NOT change Module 2's counting, statuses or emails (those still use the field-sales staff
list, which holds the routing emails Pocket HRMS does not have). Nobody is dropped: every non-match is an exception with
a reason, kept in the day's summary and listed for HR (API, CSV export, Command Centre).

Outcomes (deterministic; employee code is the only join key, upper-cased like everywhere else):
  MATCHED              in Pocket HRMS, active, category Sales
  NOT_SALES_CATEGORY   in Pocket HRMS and active, but its category is not Sales
  INACTIVE_IN_POCKET   in Pocket HRMS but not active (EmpStatus other than Live, or no longer returned)
  NOT_IN_POCKET        code not in Pocket HRMS
  NAME_DIFFERS         matched, but the Bizom name and the Pocket HRMS name differ (information only)
"""

from __future__ import annotations

import re
from collections import Counter

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from database.models.staff import PocketEmployee
import workforce

MATCHED, NOT_SALES, INACTIVE, NOT_IN_POCKET, NAME_DIFFERS = (
    "MATCHED", "NOT_SALES_CATEGORY", "INACTIVE_IN_POCKET", "NOT_IN_POCKET", "NAME_DIFFERS")
REASON = {
    NOT_SALES: "In Pocket HRMS, but not in the Sales category",
    INACTIVE: "In Pocket HRMS, but not active there",
    NOT_IN_POCKET: "Employee code not found in Pocket HRMS",
    NAME_DIFFERS: "Name in Bizom differs from Pocket HRMS",
}
SALES_CATEGORY = "sales"


def _norm_name(v: str | None) -> str:
    return re.sub(r"[^a-z]", "", (v or "").casefold())


def match_people(session: Session, people: list[tuple[str, str]]) -> dict:
    """people: (code, Bizom name). Returns {"available", "counts", "exceptions": [...]} for the day summary."""
    if not session.scalar(select(func.count()).select_from(PocketEmployee)):
        return {"available": False, "note": "Pocket HRMS is not synchronised yet - matching skipped.", "counts": {}, "exceptions": []}
    counts: Counter = Counter()
    exceptions = []
    for code, bizom_name in people:
        p = workforce.person(session, code)
        if p is None or p.source != workforce.service.POCKET:
            outcome = NOT_IN_POCKET
        elif not p.is_active:
            outcome = INACTIVE
        elif (p.category or "").strip().casefold() != SALES_CATEGORY:
            outcome = NOT_SALES
        else:
            outcome = MATCHED
        counts[outcome] += 1
        if outcome != MATCHED:
            exceptions.append({"code": workforce.norm_code(code), "reason": outcome, "explanation": REASON[outcome],
                               "bizom_name": bizom_name,
                               "pocket_name": p.name if p is not None and p.source == workforce.service.POCKET else None,
                               "pocket_status": p.status if p is not None and p.source == workforce.service.POCKET else None,
                               "pocket_category": p.category if p is not None and p.source == workforce.service.POCKET else None})
        elif _norm_name(bizom_name) and _norm_name(bizom_name) != _norm_name(p.name):
            counts[NAME_DIFFERS] += 1
            exceptions.append({"code": p.code, "reason": NAME_DIFFERS, "explanation": REASON[NAME_DIFFERS],
                               "bizom_name": bizom_name, "pocket_name": p.name, "pocket_status": p.status,
                               "pocket_category": p.category})
    return {"available": True, "counts": dict(counts), "matched": counts[MATCHED],
            "unmatched": sum(v for k, v in counts.items() if k not in (MATCHED, NAME_DIFFERS)),
            "exceptions": sorted(exceptions, key=lambda e: (e["reason"], e["code"]))}


def for_upload(session: Session, upload_id: int) -> dict:
    """The day's people matched against Pocket HRMS **as it is now** (review finding 2026-11-28: a day uploaded before
    the first sync kept saying "not synchronised" for ever). Every screen, export and the Command Centre use this, so
    they all agree with the Sync Centre; the summary stored at upload stays as the historical snapshot."""
    from database.models.sales import SalesEmployeeDay

    rows = session.execute(select(SalesEmployeeDay.code, SalesEmployeeDay.name).where(SalesEmployeeDay.upload_id == upload_id))
    return match_people(session, [(c, n) for c, n in rows])
