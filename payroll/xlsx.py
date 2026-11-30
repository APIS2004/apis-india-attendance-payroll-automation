"""openpyxl helper: write text that starts with "=" as text, never as a formula (exports hold uploaded values)."""

from __future__ import annotations


def append_safe(ws, row) -> None:
    ws.append(list(row))
    for c in ws[ws.max_row]:
        if c.data_type == "f":           # openpyxl treats any string starting with "=" as a formula
            c.data_type = "s"
