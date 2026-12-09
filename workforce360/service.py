"""Workforce360 service: import the daily working-hours sheet, keep the workforce master, and answer the screens.

Import is two steps: preview (nothing saved) and confirm. The same file twice is refused. Dates already loaded are
only replaced when the user asks; the older rows stay in the database with is_current = false.

Employment type is never guessed from the number's prefix: a number found in Pocket HRMS is ON_ROLL, anything else is
NOT_IN_POCKET until HR's contract worker register confirms it (decision D01).
"""

from __future__ import annotations

import hashlib
import json
import re
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import date

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from core.timeutils import now_utc
from database.models.staff import PocketEmployee
from database.models.workforce360 import WfHoursEntry, WfImportBatch, WfLabelMap, WfWorker
from workforce360 import decisions
from workforce360.sheet import FLAG_TEXT, INFO_FLAGS, Sheet, clean_text, label_key, needs_check, read_sheet

ON_ROLL, NOT_IN_POCKET, NO_ID = "ON_ROLL", "NOT_IN_POCKET", "NO_ID"
EMPLOYMENT_TEXT = {ON_ROLL: "On-roll (in Pocket HRMS)", NOT_IN_POCKET: "Not in Pocket HRMS", NO_ID: "No employee number"}
DEPARTMENT, DESIGNATION = "DEPARTMENT", "DESIGNATION"
KINDS = (DEPARTMENT, DESIGNATION)
REGISTER_LIMIT = 5000
EXTRA_BANDS = ((1, "Up to 1 h"), (2, "1 to 2 h"), (3, "2 to 3 h"), (4, "3 to 4 h"), (None, "Over 4 h"))


class Workforce360Error(ValueError):
    def __init__(self, message: str, status_code: int = 422):
        super().__init__(message)
        self.status_code = status_code


# ---------------------------------------------------------------- Pocket HRMS matching

_CODE = re.compile(r"^([A-Z]+)0*(\d+)$")


def _pocket_index(s: Session) -> tuple[dict[str, PocketEmployee], dict[tuple[str, int], list[PocketEmployee]]]:
    exact: dict[str, PocketEmployee] = {}
    loose: dict[tuple[str, int], list[PocketEmployee]] = defaultdict(list)
    for p in s.scalars(select(PocketEmployee)):
        code = (p.code or "").strip().upper()
        exact[code] = p
        m = _CODE.match(code)
        if m:
            loose[(m.group(1), int(m.group(2)))].append(p)
    return exact, loose


def match_pocket(source_id: str, index) -> PocketEmployee | None:
    """Exact code, or the same letters and number with other leading zeros ('RK191' = 'RK00191') when only one Pocket
    HRMS code fits. Plain numbers only match exactly (Pocket HRMS codes carry a letter prefix)."""
    exact, loose = index
    if source_id in exact:
        return exact[source_id]
    m = _CODE.match(source_id)
    if m:
        hits = loose.get((m.group(1), int(m.group(2)))) or []
        if len(hits) == 1:
            return hits[0]
    return None


# ---------------------------------------------------------------- import

def _sha(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


def _loaded_rows(s: Session, days: set[date]) -> int:
    if not days:
        return 0
    return s.scalar(select(func.count()).select_from(WfHoursEntry)
                    .where(WfHoursEntry.is_current.is_(True), WfHoursEntry.work_date.in_(sorted(days)))) or 0


def _people(sheet: Sheet) -> dict[str, list]:
    by_id: dict[str, list] = defaultdict(list)
    for r in sheet.rows:
        if r.source_id:
            by_id[r.source_id].append(r)
    return by_id


def preview(s: Session, content: bytes, filename: str) -> dict:
    """What an import would do. Nothing is saved."""
    sheet = read_sheet(content, filename)
    if not sheet.rows:
        raise Workforce360Error("The file has a header row but no rows with a date and a name.")
    index = _pocket_index(s)
    people = _people(sheet)
    known = set(s.scalars(select(WfWorker.source_id).where(WfWorker.source_id.in_(list(people)))))
    on_roll = sum(1 for sid in people if match_pocket(sid, index))
    days = {r.work_date for r in sheet.rows}
    period = sheet.period
    duplicate = s.scalar(select(WfImportBatch.id).where(WfImportBatch.file_sha256 == _sha(content)))
    flagged = [r for r in sheet.rows if needs_check(r.flags)]
    return {
        "file_name": filename,
        "rows": len(sheet.rows),
        "skipped": sheet.skipped[:50],
        "skipped_count": len(sheet.skipped),
        "period_from": period[0].isoformat() if period[0] else None,
        "period_to": period[1].isoformat() if period[1] else None,
        "days": len(days),
        "people": len(people),
        "on_roll": on_roll,
        "not_in_pocket": len(people) - on_roll,
        "new_workers": len(set(people) - known),
        "no_id_rows": sum(1 for r in sheet.rows if not r.source_id),
        "flagged_rows": len(flagged),
        "flags": [{"flag": f, "text": FLAG_TEXT[f], "rows": n, "info": f in INFO_FLAGS}
                  for f, n in sheet.flag_counts().items()],
        "columns": sheet.columns,
        "already_imported": duplicate is not None,
        "loaded_rows_on_these_dates": _loaded_rows(s, days),
        "sample": [{"row": r.row_no, "date": r.work_date.isoformat(), "source_id": r.source_id, "name": r.name,
                    "flags": r.flags} for r in flagged[:25]],
    }


def _title(text: str) -> str:
    """'RM STORE' -> 'RM Store', 'HOUSE KEEPING' -> 'House Keeping' (short words stay as initials)."""
    return " ".join(w if len(w) <= 2 else w.capitalize() for w in text.split(" "))


def _ensure_labels(s: Session, sheet: Sheet, actor: str) -> None:
    for kind, attr in ((DEPARTMENT, "department_raw"), (DESIGNATION, "designation_raw")):
        keys = {label_key(getattr(r, attr)) for r in sheet.rows} - {None}
        have = set(s.scalars(select(WfLabelMap.raw).where(WfLabelMap.kind == kind)))
        for key in sorted(keys - have):
            first = next(clean_text(getattr(r, attr)) for r in sheet.rows if label_key(getattr(r, attr)) == key)
            proposed = first if first and first[0].isupper() and not first.isupper() else _title(first or key)
            s.add(WfLabelMap(kind=kind, raw=key, label=proposed, confirmed=False, updated_by=actor))


def _next_workforce_numbers(s: Session):
    last = 0
    for wid in s.scalars(select(WfWorker.workforce_id)):
        m = re.match(r"WF-(\d+)$", wid or "")
        if m:
            last = max(last, int(m.group(1)))
    while True:
        last += 1
        yield f"WF-{last:06d}"


def _upsert_workers(s: Session, sheet: Sheet, index) -> dict[str, WfWorker]:
    people = _people(sheet)
    existing = {w.source_id: w for w in s.scalars(select(WfWorker).where(WfWorker.source_id.in_(list(people))))}
    numbers = _next_workforce_numbers(s)
    for sid, rows in people.items():
        latest = max(rows, key=lambda r: (r.work_date, r.row_no))
        name = Counter(clean_text(r.name) for r in rows).most_common(1)[0][0]
        first, last = min(r.work_date for r in rows), max(r.work_date for r in rows)
        pocket = match_pocket(sid, index)
        w = existing.get(sid)
        if w is None:
            w = WfWorker(workforce_id=next(numbers), source_id=sid, name=name, first_seen=first, last_seen=last,
                         department_raw=latest.department_raw, designation_raw=latest.designation_raw,
                         employment_type=ON_ROLL if pocket else NOT_IN_POCKET, pocket_code=pocket.code if pocket else None)
            s.add(w)
            existing[sid] = w
        else:
            if w.last_seen is None or last >= w.last_seen:
                w.last_seen, w.department_raw, w.designation_raw = last, latest.department_raw, latest.designation_raw
            w.first_seen = min(w.first_seen or first, first)
            if pocket and w.employment_type == NOT_IN_POCKET:
                w.employment_type, w.pocket_code = ON_ROLL, pocket.code
    s.flush()
    return existing


def confirm(s: Session, content: bytes, filename: str, actor: str, replace: bool = False) -> dict:
    """Save the sheet. Dates already loaded need replace=True; their older rows are kept but no longer current."""
    sha = _sha(content)
    if s.scalar(select(WfImportBatch.id).where(WfImportBatch.file_sha256 == sha)) is not None:
        raise Workforce360Error("This exact file was imported before.", 409)
    sheet = read_sheet(content, filename)
    if not sheet.rows:
        raise Workforce360Error("The file has a header row but no rows with a date and a name.")
    days = {r.work_date for r in sheet.rows}
    loaded = _loaded_rows(s, days)
    if loaded and not replace:
        raise Workforce360Error(f"{loaded} rows are already loaded for these dates. Choose 'Replace these dates' to "
                                "use this file for them (the older rows are kept in history).", 409)
    replaced = 0
    if loaded:
        replaced = s.execute(update(WfHoursEntry).where(WfHoursEntry.is_current.is_(True),
                                                        WfHoursEntry.work_date.in_(sorted(days)))
                             .values(is_current=False)).rowcount or 0
    index = _pocket_index(s)
    _ensure_labels(s, sheet, actor)
    workers = _upsert_workers(s, sheet, index)
    period = sheet.period
    summary = {"flags": sheet.flag_counts(), "skipped": len(sheet.skipped), "columns": sheet.columns}
    batch = WfImportBatch(kind="DAILY_HOURS", file_name=filename[:255], file_sha256=sha, period_from=period[0],
                          period_to=period[1], rows_total=len(sheet.rows),
                          rows_flagged=sum(1 for r in sheet.rows if needs_check(r.flags)), rows_replaced=replaced,
                          workers=len(_people(sheet)), summary=json.dumps(summary), imported_by=actor)
    s.add(batch)
    s.flush()
    for r in sheet.rows:
        w = workers.get(r.source_id) if r.source_id else None
        s.add(WfHoursEntry(batch_id=batch.id, row_no=r.row_no, work_date=r.work_date, worker_id=w.id if w else None,
                           source_id=r.source_id, name=r.name[:200], department_raw=r.department_raw,
                           designation_raw=r.designation_raw, shift_text=(r.shift_text or "")[:120] or None,
                           shift_start=r.shift_start, shift_end=r.shift_end, shift_span=r.shift_span,
                           shift_hours=r.shift_hours, extra_hours=r.extra_hours, total_hours=r.total_hours,
                           total_raw=r.total_raw, remark=(r.remark or "")[:200] or None,
                           flags=",".join(r.flags)[:200], is_current=True))
    s.flush()
    return {"batch_id": batch.id, "rows": len(sheet.rows), "replaced": replaced, "workers": batch.workers,
            "flagged_rows": batch.rows_flagged, "skipped": len(sheet.skipped),
            "period_from": period[0].isoformat() if period[0] else None,
            "period_to": period[1].isoformat() if period[1] else None}


def imports(s: Session) -> list[dict]:
    current = dict(s.execute(select(WfHoursEntry.batch_id, func.count()).where(WfHoursEntry.is_current.is_(True))
                             .group_by(WfHoursEntry.batch_id)).all())
    out = []
    for b in s.scalars(select(WfImportBatch).order_by(WfImportBatch.id.desc())):
        out.append({"id": b.id, "file_name": b.file_name, "imported_by": b.imported_by,
                    "imported_at": b.imported_at.isoformat() if b.imported_at else None,
                    "period_from": b.period_from.isoformat() if b.period_from else None,
                    "period_to": b.period_to.isoformat() if b.period_to else None,
                    "rows": b.rows_total, "rows_current": current.get(b.id, 0), "flagged_rows": b.rows_flagged,
                    "replaced": b.rows_replaced, "workers": b.workers,
                    "status": "CURRENT" if current.get(b.id, 0) == b.rows_total else
                              ("REPLACED" if not current.get(b.id) else "PARTLY_REPLACED")})
    return out


# ---------------------------------------------------------------- labels

def _label_maps(s: Session) -> dict[str, dict[str, WfLabelMap]]:
    out: dict[str, dict[str, WfLabelMap]] = {k: {} for k in KINDS}
    for m in s.scalars(select(WfLabelMap)):
        out.setdefault(m.kind, {})[m.raw] = m
    return out


def labels(s: Session, kind: str | None = None) -> list[dict]:
    counts: dict[tuple[str, str], int] = Counter()
    for dep, des in s.execute(select(WfHoursEntry.department_raw, WfHoursEntry.designation_raw)
                              .where(WfHoursEntry.is_current.is_(True))):
        counts[(DEPARTMENT, label_key(dep))] += 1
        counts[(DESIGNATION, label_key(des))] += 1
    q = select(WfLabelMap).order_by(WfLabelMap.kind, WfLabelMap.label, WfLabelMap.raw)
    if kind:
        q = q.where(WfLabelMap.kind == kind)
    return [{"kind": m.kind, "raw": m.raw, "label": m.label, "confirmed": m.confirmed, "rows": counts.get((m.kind, m.raw), 0),
             "updated_by": m.updated_by, "updated_at": m.updated_at.isoformat() if m.updated_at else None}
            for m in s.scalars(q)]


def set_label(s: Session, kind: str, raw: str, label: str, confirmed: bool, actor: str) -> dict:
    if kind not in KINDS:
        raise Workforce360Error("kind must be DEPARTMENT or DESIGNATION")
    m = s.get(WfLabelMap, (kind, raw))
    if m is None:
        raise Workforce360Error("No such label", 404)
    text = clean_text(label)
    if not text:
        raise Workforce360Error("The standard name cannot be empty.")
    m.label, m.confirmed, m.updated_by, m.updated_at = text[:150], bool(confirmed), actor, now_utc()
    s.flush()
    return {"kind": m.kind, "raw": m.raw, "label": m.label, "confirmed": m.confirmed}


# ---------------------------------------------------------------- reading entries

@dataclass
class Entry:
    e: WfHoursEntry
    department: str
    department_confirmed: bool
    designation: str
    employment: str
    workforce_id: str | None

    def as_row(self) -> dict:
        e = self.e
        return {"id": e.id, "date": e.work_date.isoformat(), "workforce_id": self.workforce_id, "source_id": e.source_id,
                "name": e.name, "employment": self.employment, "department": self.department,
                "department_raw": e.department_raw, "designation": self.designation, "shift_text": e.shift_text,
                "shift_start": e.shift_start, "shift_end": e.shift_end, "shift_span": _f(e.shift_span),
                "shift_hours": _f(e.shift_hours), "extra_hours": _f(e.extra_hours), "total_hours": _f(e.total_hours),
                "total_raw": e.total_raw, "remark": e.remark, "flags": [f for f in e.flags.split(",") if f]}


def _f(v) -> float | None:
    return None if v is None else round(float(v), 2)


def months(s: Session) -> list[dict]:
    rows = s.execute(select(WfHoursEntry.work_date, func.count()).where(WfHoursEntry.is_current.is_(True))
                     .group_by(WfHoursEntry.work_date)).all()
    by: dict[str, dict] = {}
    for d, n in rows:
        m = by.setdefault(d.strftime("%Y-%m"), {"month": d.strftime("%Y-%m"), "rows": 0, "days": 0,
                                                 "from": d.isoformat(), "to": d.isoformat()})
        m["rows"] += n
        m["days"] += 1
        m["from"], m["to"] = min(m["from"], d.isoformat()), max(m["to"], d.isoformat())
    return sorted(by.values(), key=lambda m: m["month"], reverse=True)


def _month_range(month: str) -> tuple[date, date]:
    try:
        y, m = (int(x) for x in month.split("-"))
        start = date(y, m, 1)
    except (ValueError, TypeError):
        raise Workforce360Error("month must be YYYY-MM") from None
    end = date(y + (m == 12), m % 12 + 1, 1)
    return start, end


def _entries(s: Session, month: str | None = None, worker_id: int | None = None) -> list[Entry]:
    q = select(WfHoursEntry).where(WfHoursEntry.is_current.is_(True))
    if month:
        start, end = _month_range(month)
        q = q.where(WfHoursEntry.work_date >= start, WfHoursEntry.work_date < end)
    if worker_id is not None:
        q = q.where(WfHoursEntry.worker_id == worker_id)
    maps = _label_maps(s)
    workers = {w.id: w for w in s.scalars(select(WfWorker))}
    out = []
    for e in s.scalars(q.order_by(WfHoursEntry.work_date, WfHoursEntry.row_no)):
        dk, gk = label_key(e.department_raw), label_key(e.designation_raw)
        dm, gm = maps[DEPARTMENT].get(dk) if dk else None, maps[DESIGNATION].get(gk) if gk else None
        w = workers.get(e.worker_id) if e.worker_id else None
        out.append(Entry(e=e, department=dm.label if dm else (e.department_raw or "(none)"),
                         department_confirmed=bool(dm and dm.confirmed),
                         designation=gm.label if gm else (e.designation_raw or "(none)"),
                         employment=w.employment_type if w else NO_ID, workforce_id=w.workforce_id if w else None))
    return out


def _filter(rows: list[Entry], department: str | None, employment: str | None) -> list[Entry]:
    return [r for r in rows if (not department or r.department == department)
            and (not employment or r.employment == employment)]


def _sum(rows: list[Entry], attr: str) -> float:
    return round(sum(float(getattr(r.e, attr) or 0) for r in rows), 2)


def _latest_month(s: Session) -> str | None:
    ms = months(s)
    return ms[0]["month"] if ms else None


# ---------------------------------------------------------------- overview

def overview(s: Session, month: str | None = None, department: str | None = None,
             employment: str | None = None) -> dict:
    month = month or _latest_month(s)
    all_rows = _entries(s, month) if month else []
    rows = _filter(all_rows, department, employment)
    ids = {r.e.source_id for r in rows if r.e.source_id}
    by_type = Counter()
    seen: dict[str, str] = {}
    for r in rows:
        if r.e.source_id and r.e.source_id not in seen:
            seen[r.e.source_id] = r.employment
    by_type.update(seen.values())
    days = sorted({r.e.work_date for r in rows})

    dept: dict[str, dict] = {}
    for r in rows:
        d = dept.setdefault(r.department, {"department": r.department, "confirmed": r.department_confirmed,
                                           "people": set(), "on_roll": set(), "not_in_pocket": set(),
                                           "worker_days": 0, "extra_hours": 0.0, "shift_hours": 0.0})
        d["worker_days"] += 1
        d["extra_hours"] += float(r.e.extra_hours or 0)
        d["shift_hours"] += float(r.e.shift_hours or 0)
        if r.e.source_id:
            d["people"].add(r.e.source_id)
            if r.employment == ON_ROLL:
                d["on_roll"].add(r.e.source_id)
            elif r.employment == NOT_IN_POCKET:
                d["not_in_pocket"].add(r.e.source_id)
    by_department = sorted(({**d, "people": len(d["people"]), "on_roll": len(d["on_roll"]),
                             "not_in_pocket": len(d["not_in_pocket"]), "extra_hours": round(d["extra_hours"], 2),
                             "shift_hours": round(d["shift_hours"], 2)} for d in dept.values()),
                           key=lambda d: -d["worker_days"])

    per_day: dict[date, dict] = {}
    for r in rows:
        p = per_day.setdefault(r.e.work_date, {"people": set(), "worker_days": 0, "extra_hours": 0.0})
        p["worker_days"] += 1
        p["extra_hours"] += float(r.e.extra_hours or 0)
        if r.e.source_id:
            p["people"].add(r.e.source_id)
    by_day = [{"date": d.isoformat(), "people": len(p["people"]), "worker_days": p["worker_days"],
               "extra_hours": round(p["extra_hours"], 2)} for d, p in sorted(per_day.items())]

    bands = Counter()
    for r in rows:
        x = float(r.e.extra_hours or 0)
        bands[next(label for limit, label in EXTRA_BANDS if limit is None or x <= limit)] += 1
    per_worker: dict[str, dict] = {}
    for r in rows:
        if not r.e.source_id:
            continue
        w = per_worker.setdefault(r.e.source_id, {"workforce_id": r.workforce_id, "source_id": r.e.source_id,
                                                  "name": r.e.name, "department": r.department,
                                                  "employment": r.employment, "days": set(), "extra_hours": 0.0})
        w["days"].add(r.e.work_date)
        w["extra_hours"] += float(r.e.extra_hours or 0)
    top = sorted(per_worker.values(), key=lambda w: -w["extra_hours"])[:10]

    shifts = Counter(f"{r.e.shift_start} to {r.e.shift_end}" if r.e.shift_start else "Not readable" for r in rows)
    remarks = Counter((r.e.remark or "").strip().title() for r in rows if r.e.remark)
    flagged = sum(1 for r in rows if needs_check(r.e.flags))
    unconfirmed = sum(1 for m in s.scalars(select(WfLabelMap).where(WfLabelMap.confirmed.is_(False))))
    last = s.scalars(select(WfImportBatch).order_by(WfImportBatch.id.desc()).limit(1)).first()

    alerts = []
    if flagged:
        alerts.append({"kind": "warn", "text": f"{flagged} rows have data checks to review", "to": "/workforce360/checks"})
    if by_type.get(NOT_IN_POCKET):
        alerts.append({"kind": "info", "text": f"{by_type[NOT_IN_POCKET]} people are not in Pocket HRMS: their employment "
                       "type waits for the contract worker register", "to": "/workforce360/workers"})
    if unconfirmed:
        alerts.append({"kind": "warn", "text": f"{unconfirmed} department / designation names are not confirmed yet",
                       "to": "/workforce360/checks"})
    no_id = sum(1 for r in rows if not r.e.source_id)
    if no_id:
        alerts.append({"kind": "warn", "text": f"{no_id} rows have no employee number", "to": "/workforce360/checks"})

    worker_days = len(rows)
    return {
        "month": month,
        "months": months(s),
        "filters": {"department": department, "employment": employment,
                    "departments": sorted({r.department for r in all_rows}),
                    "employment_types": [{"value": k, "text": v} for k, v in EMPLOYMENT_TEXT.items()]},
        "kpis": {
            "people": len(ids), "on_roll": by_type.get(ON_ROLL, 0), "not_in_pocket": by_type.get(NOT_IN_POCKET, 0),
            "no_id_rows": no_id, "worker_days": worker_days, "days": len(days),
            "avg_people_per_day": round(sum(d["people"] for d in by_day) / len(by_day), 1) if by_day else None,
            "shift_hours": _sum(rows, "shift_hours"), "extra_hours": _sum(rows, "extra_hours"),
            "total_hours": _sum(rows, "total_hours"),
            "avg_extra_per_day": round(_sum(rows, "extra_hours") / worker_days, 2) if worker_days else None,
            "flagged_rows": flagged, "departments": len(by_department),
        },
        "by_department": by_department,
        "by_day": by_day,
        "by_designation": [{"designation": k, "worker_days": v}
                           for k, v in Counter(r.designation for r in rows).most_common(12)],
        "extra_bands": [{"band": label, "worker_days": bands.get(label, 0)} for _, label in EXTRA_BANDS],
        "top_extra": [{**w, "days": len(w["days"]), "extra_hours": round(w["extra_hours"], 2)} for w in top],
        "shift_patterns": [{"shift": k, "worker_days": v} for k, v in shifts.most_common(8)],
        "remarks": [{"remark": k, "rows": v} for k, v in remarks.most_common()],
        "freshness": {"imported_at": last.imported_at.isoformat() if last and last.imported_at else None,
                      "imported_by": last.imported_by if last else None, "file_name": last.file_name if last else None,
                      "period_from": last.period_from.isoformat() if last and last.period_from else None,
                      "period_to": last.period_to.isoformat() if last and last.period_to else None},
        "alerts": alerts,
        "decisions_open": len(decisions.decisions()),
    }


# ---------------------------------------------------------------- register, workers, checks

def register(s: Session, month: str | None = None, department: str | None = None, employment: str | None = None,
             flag: str | None = None, q: str | None = None, day: str | None = None) -> dict:
    month = month or _latest_month(s)
    rows = _filter(_entries(s, month) if month else [], department, employment)
    if flag:
        rows = [r for r in rows if flag in r.e.flags.split(",")]
    if day:
        rows = [r for r in rows if r.e.work_date.isoformat() == day]
    if q:
        needle = q.strip().casefold()
        rows = [r for r in rows if needle in (r.e.name or "").casefold() or needle in (r.e.source_id or "").casefold()
                or needle in (r.workforce_id or "").casefold()]
    return {"month": month, "total": len(rows), "limit": REGISTER_LIMIT,
            "rows": [r.as_row() for r in rows[:REGISTER_LIMIT]],
            "flags": [{"flag": k, "text": v, "info": k in INFO_FLAGS} for k, v in FLAG_TEXT.items()]}


def workers(s: Session, q: str | None = None, employment: str | None = None, department: str | None = None) -> list[dict]:
    rows = _entries(s)
    stats: dict[int, dict] = defaultdict(lambda: {"days": set(), "extra_hours": 0.0, "department": None, "last": None})
    for r in rows:
        if r.e.worker_id is None:
            continue
        st = stats[r.e.worker_id]
        st["days"].add(r.e.work_date)
        st["extra_hours"] += float(r.e.extra_hours or 0)
        if st["last"] is None or r.e.work_date >= st["last"]:
            st["last"], st["department"], st["designation"] = r.e.work_date, r.department, r.designation
    pocket = {p.code: p for p in s.scalars(select(PocketEmployee).where(
        PocketEmployee.code.in_(list(s.scalars(select(WfWorker.pocket_code).where(WfWorker.pocket_code.is_not(None)))))))}
    out = []
    for w in s.scalars(select(WfWorker).order_by(WfWorker.workforce_id)):
        st = stats.get(w.id) or {"days": set(), "extra_hours": 0.0, "department": None, "last": None}
        p = pocket.get(w.pocket_code) if w.pocket_code else None
        row = {"workforce_id": w.workforce_id, "source_id": w.source_id, "name": w.name, "employment": w.employment_type,
               "pocket_code": w.pocket_code, "pocket_status": p.emp_status if p else None,
               "department": st.get("department") or w.department_raw, "designation": st.get("designation") or w.designation_raw,
               "first_seen": w.first_seen.isoformat() if w.first_seen else None,
               "last_seen": w.last_seen.isoformat() if w.last_seen else None, "status": w.status,
               "days": len(st["days"]), "extra_hours": round(st["extra_hours"], 2)}
        out.append(row)
    if employment:
        out = [r for r in out if r["employment"] == employment]
    if department:
        out = [r for r in out if r["department"] == department]
    if q:
        needle = q.strip().casefold()
        out = [r for r in out if needle in r["name"].casefold() or needle in r["source_id"].casefold()
               or needle in r["workforce_id"].casefold()]
    return out


def worker(s: Session, workforce_id: str) -> dict:
    w = s.scalar(select(WfWorker).where(WfWorker.workforce_id == workforce_id.strip().upper()))
    if w is None:
        raise Workforce360Error("No such worker", 404)
    rows = _entries(s, worker_id=w.id)
    p = s.scalar(select(PocketEmployee).where(PocketEmployee.code == w.pocket_code)) if w.pocket_code else None
    per_month: dict[str, dict] = {}
    for r in rows:
        m = per_month.setdefault(r.e.work_date.strftime("%Y-%m"), {"month": r.e.work_date.strftime("%Y-%m"), "days": set(),
                                                                    "shift_hours": 0.0, "extra_hours": 0.0, "flagged": 0})
        m["days"].add(r.e.work_date)
        m["shift_hours"] += float(r.e.shift_hours or 0)
        m["extra_hours"] += float(r.e.extra_hours or 0)
        m["flagged"] += needs_check(r.e.flags)
    history = Counter((r.department, r.designation) for r in rows)
    return {
        "worker": {"workforce_id": w.workforce_id, "source_id": w.source_id, "name": w.name,
                   "employment": w.employment_type, "employment_text": EMPLOYMENT_TEXT[w.employment_type],
                   "status": w.status, "source_system": w.source_system,
                   "first_seen": w.first_seen.isoformat() if w.first_seen else None,
                   "last_seen": w.last_seen.isoformat() if w.last_seen else None,
                   "names_in_sheet": sorted({r.e.name for r in rows})},
        "pocket": None if p is None else {"code": p.code, "name": p.name, "department": p.department,
                                          "designation": p.designation, "category": p.category, "status": p.emp_status,
                                          "date_of_joining": p.date_of_joining.isoformat() if p.date_of_joining else None},
        "months": [{**m, "days": len(m["days"]), "shift_hours": round(m["shift_hours"], 2),
                    "extra_hours": round(m["extra_hours"], 2)} for m in sorted(per_month.values(), key=lambda m: m["month"], reverse=True)],
        "assignments": [{"department": d, "designation": g, "rows": n} for (d, g), n in history.most_common()],
        "entries": [r.as_row() for r in reversed(rows)][:400],
    }


def checks(s: Session, month: str | None = None) -> dict:
    month = month or _latest_month(s)
    rows = _entries(s, month) if month else []
    counts = Counter(f for r in rows for f in r.e.flags.split(",") if f)
    people = defaultdict(set)
    for r in rows:
        for f in r.e.flags.split(","):
            if f:
                people[f].add(r.e.source_id or f"row {r.e.row_no}")
    lab = labels(s)
    return {
        "month": month,
        "months": months(s),
        "rows": len(rows),
        "flags": [{"flag": f, "text": t, "rows": counts.get(f, 0), "people": len(people.get(f, ())), "info": f in INFO_FLAGS}
                  for f, t in FLAG_TEXT.items()],
        "labels_unconfirmed": sum(1 for x in lab if not x["confirmed"]),
        "labels_total": len(lab),
        "workers_not_in_pocket": s.scalar(select(func.count()).select_from(WfWorker)
                                          .where(WfWorker.employment_type == NOT_IN_POCKET)) or 0,
    }
