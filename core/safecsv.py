"""CSV exports that are safe to open in Excel (SEC-07 / NEW-01).

A text cell that starts with = + - @ (or a tab / carriage return) is run as a formula by Excel and LibreOffice. Exported
values come from uploaded files and from Pocket HRMS, so such a cell is prefixed with an apostrophe, which spreadsheet
programs show as plain text. Numbers are written unchanged.
"""

from __future__ import annotations

import csv
import io
from collections.abc import Iterable

_FORMULA_START = ("=", "+", "-", "@", "\t", "\r")


def cell(value) -> object:
    if value is None:
        return ""
    if isinstance(value, str) and value.startswith(_FORMULA_START):
        return "'" + value
    return value


def to_csv(header: list[str], rows: Iterable[Iterable]) -> str:
    """UTF-8 text with a BOM so that Excel opens it with the right encoding."""
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow([cell(h) for h in header])
    for r in rows:
        w.writerow([cell(v) for v in r])
    return "﻿" + buf.getvalue()
