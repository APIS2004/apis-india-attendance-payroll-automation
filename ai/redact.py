"""Mask personal identifiers in what a user types before it is sent to an outside AI service.

A safety net, not a guarantee: the assistant's screen also tells people not to paste personal details. Names cannot be
detected reliably and are not masked. Each kind is replaced by a placeholder the model can still talk about.
"""

from __future__ import annotations

import re

# Order matters: the longer / more specific patterns first, so a 12-digit Aadhaar is not taken for a phone number.
_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("EMAIL", re.compile(r"\b[\w.+-]+@[\w-]+(?:\.[\w-]+)+\b")),
    ("PAN", re.compile(r"\b[A-Z]{5}\d{4}[A-Z]\b", re.I)),
    ("AADHAAR", re.compile(r"\b\d{4}[ -]?\d{4}[ -]?\d{4}\b")),
    ("IFSC", re.compile(r"\b[A-Z]{4}0[A-Z0-9]{6}\b")),
    ("PHONE", re.compile(r"(?<![\w+])(?:\+?91[ -]?)?[6-9]\d{4}[ -]?\d{5}\b")),
    ("ACCOUNT_NO", re.compile(r"\b\d{9,18}\b")),
    ("EMPLOYEE_CODE", re.compile(r"\b[A-Z]{1,4}\d{4,6}\b", re.I)),
)


def mask(text: str, keep: frozenset[str] = frozenset()) -> tuple[str, dict[str, int]]:
    """Return the text with identifiers replaced by [PAN], [PHONE] ... and how many of each were masked.
    `keep`: kinds left as typed (with portal data access the employee code / email IS the question: "HO0034's days")."""
    found: dict[str, int] = {}
    for kind, pattern in _PATTERNS:
        if kind in keep:
            continue
        text, n = pattern.subn(f"[{kind}]", text)
        if n:
            found[kind] = found.get(kind, 0) + n
    return text, found
