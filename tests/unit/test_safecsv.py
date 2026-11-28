"""Exports never hand Excel a formula (SEC-07 / NEW-01)."""

from core.safecsv import cell, to_csv


def test_formula_like_text_is_neutralised_numbers_are_not():
    assert [cell(v) for v in ("=HYPERLINK(\"x\")", "+1", "-cmd", "@SUM(A1)", "\tx", "Asha", "", None, -5, 3.5)] == \
        ["'=HYPERLINK(\"x\")", "'+1", "'-cmd", "'@SUM(A1)", "'\tx", "Asha", "", "", -5, 3.5]


def test_to_csv_has_bom_header_and_escapes_every_cell():
    out = to_csv(["Name", "=Head"], [["=1+1", 4], ["Bina", None]])
    assert out.startswith("﻿") and out.lstrip("﻿").splitlines() == ["Name,'=Head", "'=1+1,4", "Bina,"]
