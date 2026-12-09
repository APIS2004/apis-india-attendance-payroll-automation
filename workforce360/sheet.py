"""Read the plant's daily working-hours sheet ("Daily Incentive Data"): one row per person per date with department,
name, employee number, designation, shift time, shift hours, extra hours, total working hours and a remark.

Columns are found by their header text, never by position. Nothing is corrected silently: values are kept as written
and every doubt becomes a flag on the row for HR to check (docs/workforce360/README.md, "Data checks").

Flags (one row may carry several):
    NO_ID            no employee number
    DUPLICATE_DAY    the same employee number more than once on the same date
    ID_MANY_NAMES    one employee number written with different names in the file
    NAME_MANY_IDS    one name written with different employee numbers (may be two people: never merged; information
                     only, not counted as a row to check)
    TOTAL_IS_EXTRA   total working hours equal the extra hours (shift hours not added)
    TOTAL_MISMATCH   total working hours are neither shift + extra nor extra alone
    HOURS_NOT_NUMBER shift, extra or total hours is not a number
    SHIFT_UNCLEAR    the shift time text could not be read as "start to end"
"""

from __future__ import annotations

import csv
import io
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime

FLAG_TEXT = {
    "NO_ID": "No employee number",
    "DUPLICATE_DAY": "Same employee number twice on one date",
    "ID_MANY_NAMES": "One employee number with different names",
    "NAME_MANY_IDS": "One name with different employee numbers",
    "TOTAL_IS_EXTRA": "Total hours equal extra hours only",
    "TOTAL_MISMATCH": "Total hours do not add up",
    "HOURS_NOT_NUMBER": "Hours not a number",
    "SHIFT_UNCLEAR": "Shift time not readable",
}
# Shown for information only: not counted as a row to check (two people may share a name).
INFO_FLAGS = frozenset({"NAME_MANY_IDS"})


def needs_check(flags) -> bool:
    """True when a row carries a flag that is more than information."""
    items = flags.split(",") if isinstance(flags, str) else flags
    return any(f and f not in INFO_FLAGS for f in items)

# field -> header texts (normalised: lower case, letters and digits only) that may hold it
HEADERS = {
    "date": ("date", "work date", "attendance date"),
    "department": ("department", "dept"),
    "name": ("name", "employee name", "worker name"),
    "source_id": ("emp no", "employee no", "employee number", "emp code", "employee code", "emp id", "worker id"),
    "designation": ("designation",),
    "shift_text": ("shift time", "shift timing", "shift"),
    "shift_hours": ("shift hours", "shift hrs"),
    "extra_hours": ("extra hours", "extra hrs", "ot hours"),
    "total_hours": ("total working hours", "total hours", "total hrs"),
    "remark": ("remark", "remarks"),
}
REQUIRED = ("date", "name", "shift_hours", "extra_hours", "total_hours")
MAX_ROWS = 200_000


class SheetError(ValueError):
    pass


@dataclass
class Row:
    row_no: int
    work_date: date
    source_id: str | None
    name: str
    department_raw: str | None
    designation_raw: str | None
    shift_text: str | None
    shift_start: str | None
    shift_end: str | None
    shift_span: float | None
    shift_hours: float | None
    extra_hours: float | None
    total_hours: float | None
    total_raw: str | None
    remark: str | None
    flags: list[str] = field(default_factory=list)


@dataclass
class Sheet:
    rows: list[Row]
    skipped: list[dict]          # rows that could not be read at all (no date or no name): row number and reason
    columns: dict[str, str]      # field -> header found

    @property
    def period(self) -> tuple[date | None, date | None]:
        days = [r.work_date for r in self.rows]
        return (min(days), max(days)) if days else (None, None)

    def flag_counts(self) -> dict[str, int]:
        c = Counter(f for r in self.rows for f in r.flags)
        return {k: c[k] for k in FLAG_TEXT if c[k]}


def _norm_header(text) -> str:
    return re.sub(r"[^a-z0-9]+", " ", str(text or "").lower()).strip()


def clean_text(value) -> str | None:
    """Trimmed text with single spaces, or None when empty."""
    if value is None:
        return None
    text = re.sub(r"\s+", " ", str(value).replace(" ", " ")).strip()
    return text or None


def label_key(value) -> str | None:
    """The key a department / designation spelling is grouped by: upper case, single spaces."""
    text = clean_text(value)
    return text.upper() if text else None


def norm_id(value) -> str | None:
    """Employee number as text: 1234.0 -> '1234', ' rk00191 ' -> 'RK00191'."""
    if value is None:
        return None
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    text = clean_text(value)
    return text.upper().replace(" ", "") if text else None


def name_key(value) -> str:
    return (clean_text(value) or "").casefold()


def _number(value) -> float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    text = clean_text(value)
    if text is None:
        return None
    try:
        return float(text)
    except ValueError:
        return None


def _date(value) -> date | None:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = clean_text(value)
    if not text:
        return None
    for fmt in ("%Y-%m-%d", "%d-%m-%Y", "%d/%m/%Y", "%d.%m.%Y", "%d-%b-%Y", "%d-%b-%y", "%d/%m/%y"):
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    return None


_TIME = r"(\d{1,2})\s*(?:[:.]\s*(\d{1,2}))?\s*(AM|PM)?"
_SHIFT = re.compile(rf"^{_TIME}\s*(?:TO|-)\s*{_TIME}$")
_HHMM = re.compile(r"\b(\d{2})(\d{2})\b")


def parse_shift(text: str | None) -> tuple[str | None, str | None, float | None]:
    """'08:30 AM to 07:00 PM' -> ('08:30', '19:00', 10.5). Times without AM / PM are read on a 12-hour clock: an end
    at or before the start is taken as the same time in the afternoon ('08:00 to 06:00' = 08:00 to 18:00, 10 hours).
    Anything else (two shifts in one cell, a single time) -> (None, None, None)."""
    if not text:
        return None, None, None
    t = text.upper().replace("–", "-")
    t = _HHMM.sub(lambda m: f"{m.group(1)}:{m.group(2)}", t)          # 0630 -> 06:30
    t = re.sub(r"\s+", " ", t).strip()
    m = _SHIFT.match(t)
    if not m:
        return None, None, None
    h1, m1, a1, h2, m2, a2 = m.groups()

    def minutes(h: str, mm: str | None, ap: str | None) -> int | None:
        hour, minute = int(h), int(mm or 0)
        if hour > 23 or minute > 59 or (ap and not 1 <= hour <= 12):
            return None
        if ap == "PM" and hour < 12:
            hour += 12
        if ap == "AM" and hour == 12:
            hour = 0
        return hour * 60 + minute

    start, end = minutes(h1, m1, a1), minutes(h2, m2, a2)
    if start is None or end is None:
        return None, None, None
    span_end = end
    if a2:
        if span_end <= start:
            span_end += 24 * 60                                         # PM to AM: next morning
    else:
        while span_end <= start:
            span_end += 12 * 60
    fmt = lambda x: f"{(x // 60) % 24:02d}:{x % 60:02d}"                # noqa: E731
    return fmt(start), fmt(span_end), round((span_end - start) / 60, 2)


def _rows_from_xlsx(content: bytes) -> list[tuple]:
    import openpyxl

    try:
        wb = openpyxl.load_workbook(io.BytesIO(content), read_only=True, data_only=True)
    except Exception:
        raise SheetError("This file is not an Excel workbook (.xlsx).") from None
    try:
        for ws in wb.worksheets:
            rows = []
            for row in ws.iter_rows(values_only=True):
                rows.append(row)
                if len(rows) > MAX_ROWS:
                    raise SheetError(f"The sheet has more than {MAX_ROWS} rows.")
            if _header_index(rows) is not None:
                return rows
    finally:
        wb.close()
    raise SheetError("No sheet has the expected header row (Date, Name, Shift Hours, Extra Hours, Total Working Hours).")


def _rows_from_csv(content: bytes) -> list[tuple]:
    for enc in ("utf-8-sig", "cp1252"):
        try:
            text = content.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    else:
        raise SheetError("The CSV file is not readable text.")
    rows = [tuple(r) for r in csv.reader(io.StringIO(text))]
    if len(rows) > MAX_ROWS:
        raise SheetError(f"The file has more than {MAX_ROWS} rows.")
    return rows


def _match(header: tuple) -> dict[str, int]:
    found: dict[str, int] = {}
    names = [_norm_header(h) for h in header]
    for fld, options in HEADERS.items():
        for i, n in enumerate(names):
            if n in options and fld not in found and i not in found.values():
                found[fld] = i
    return found


def _header_index(rows: list[tuple]) -> int | None:
    for i, row in enumerate(rows[:30]):
        if row and all(f in _match(row) for f in REQUIRED):
            return i
    return None


def read_sheet(content: bytes, filename: str) -> Sheet:
    """Parse the file and flag every row. Raises SheetError when the file or its header row cannot be used."""
    rows = _rows_from_csv(content) if filename.lower().endswith(".csv") else _rows_from_xlsx(content)
    hi = _header_index(rows)
    if hi is None:
        raise SheetError("The header row was not found. Expected columns: Date, Name, Shift Hours, Extra Hours, "
                         "Total Working Hours (and Department, Emp. No., Designation, Shift time, REMARK).")
    col = _match(rows[hi])
    get = lambda r, f: (r[col[f]] if f in col and col[f] < len(r) else None)   # noqa: E731

    out: list[Row] = []
    skipped: list[dict] = []
    for offset, r in enumerate(rows[hi + 1:], start=hi + 2):
        if not r or all(v is None or str(v).strip() == "" for v in r):
            continue
        d = _date(get(r, "date"))
        name = clean_text(get(r, "name"))
        if d is None or name is None:
            skipped.append({"row": offset, "reason": "no date" if d is None else "no name"})
            continue
        shift_text = clean_text(get(r, "shift_text"))
        start, end, span = parse_shift(shift_text)
        shift_h, extra_h, total_v = get(r, "shift_hours"), get(r, "extra_hours"), get(r, "total_hours")
        total_h = _number(total_v)
        row = Row(row_no=offset, work_date=d, source_id=norm_id(get(r, "source_id")), name=name,
                  department_raw=clean_text(get(r, "department")), designation_raw=clean_text(get(r, "designation")),
                  shift_text=shift_text, shift_start=start, shift_end=end, shift_span=span,
                  shift_hours=_number(shift_h), extra_hours=_number(extra_h), total_hours=total_h,
                  total_raw=None if total_h is not None or total_v is None else str(total_v)[:40],
                  remark=clean_text(get(r, "remark")))
        _flag_row(row)
        out.append(row)
    _flag_across(out)
    return Sheet(rows=out, skipped=skipped, columns={f: str(rows[hi][i]) for f, i in col.items()})


def _flag_row(row: Row) -> None:
    if row.source_id is None:
        row.flags.append("NO_ID")
    if row.shift_text and row.shift_span is None:
        row.flags.append("SHIFT_UNCLEAR")
    s, e, t = row.shift_hours, row.extra_hours, row.total_hours
    if s is None or e is None or t is None:
        row.flags.append("HOURS_NOT_NUMBER")
    elif abs(s + e - t) > 0.01:
        row.flags.append("TOTAL_IS_EXTRA" if abs(e - t) <= 0.01 else "TOTAL_MISMATCH")


def _flag_across(rows: list[Row]) -> None:
    per_day = Counter((r.source_id, r.work_date) for r in rows if r.source_id)
    names_of: dict[str, set[str]] = defaultdict(set)
    ids_of: dict[str, set[str]] = defaultdict(set)
    for r in rows:
        if r.source_id:
            names_of[r.source_id].add(name_key(r.name))
            ids_of[name_key(r.name)].add(r.source_id)
    for r in rows:
        if r.source_id and per_day[(r.source_id, r.work_date)] > 1:
            r.flags.append("DUPLICATE_DAY")
        if r.source_id and len(names_of[r.source_id]) > 1:
            r.flags.append("ID_MANY_NAMES")
        if len(ids_of[name_key(r.name)]) > 1:
            r.flags.append("NAME_MANY_IDS")
