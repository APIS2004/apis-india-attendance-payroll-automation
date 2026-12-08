"""Grounding: is every figure in a data answer backed by something APISIQ looked up in this answer?

After the model writes its answer, each number in it is compared with the numbers in the tool results (query rows,
tool tables, portal pages, calculate results). A figure that appears in none of them is "untraced": the answer still
goes out, but the browser shows how many figures could not be traced to a lookup, and the audit counts them.

Not counted as figures: list numbering ("1." at the start of a line), years and dates, clock times, employee codes,
and the small numbers 0-10 (they read as words: "two HODs", "1 person").
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

_NUM = re.compile(r"(?<![\w.])-?\d[\d,]*(?:\.\d+)?%?(?![\w])")
_MON = r"(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*"
_DATE_LIKE = re.compile(r"(?i)\b\d{4}-\d{2}(?:-\d{2})?\b"
                        r"|\b\d{1,2}[-/ ](?:\d{1,2}|" + _MON + r")[-/ ]\d{2,4}\b"
                        r"|\b\d{1,2}[-/ ]" + _MON + r"\b"
                        r"|\b" + _MON + r" \d{1,2}(?:, \d{4})?\b"
                        r"|\b\d{1,2}:\d{2}(?::\d{2})?\b")
_CODE = re.compile(r"\b[A-Z]{1,5}\d{2,}\b")
_LIST_MARK = re.compile(r"(?m)^\s*\d+[.)]\s")


def _value(token: str) -> float | None:
    t = token.replace(",", "").rstrip("%")
    try:
        return float(t)
    except ValueError:
        return None


def numbers(text: str) -> list[tuple[str, float]]:
    """The figures in a text, after removing dates, times, codes and list numbering."""
    clean = _CODE.sub(" ", _DATE_LIKE.sub(" ", _LIST_MARK.sub(" ", text or "")))
    out = []
    for m in _NUM.finditer(clean):
        v = _value(m.group(0))
        if v is not None:
            out.append((m.group(0), v))
    return out


def _close(a: float, b: float) -> bool:
    if a == b:
        return True
    # the model may round: 92.31 -> 92.3 or 92; 1,234.56 -> 1,235
    return abs(a - b) <= max(0.051, abs(b) * 0.0005) or round(b) == a or round(b, 1) == a


@dataclass
class Check:
    figures: int = 0
    untraced: list[str] = field(default_factory=list)

    def as_dict(self) -> dict:
        return {"figures": self.figures, "untraced": len(self.untraced), "examples": self.untraced[:5]}


def check(answer: str, evidence: list[str]) -> Check:
    """Compare the answer's figures with every number in the evidence (the tool results of this answer)."""
    seen: list[float] = []
    for e in evidence:
        seen.extend(v for _, v in numbers(e))
        seen.extend(_value(m.group(0)) or 0 for m in _NUM.finditer(e or ""))   # raw too (dates in results stay)
    pool = set(seen)
    result = Check()
    for token, v in numbers(answer):
        if abs(v) <= 10 and float(v).is_integer():
            continue
        result.figures += 1
        if v in pool or any(_close(v, s) for s in pool):
            continue
        result.untraced.append(token)
    return result
