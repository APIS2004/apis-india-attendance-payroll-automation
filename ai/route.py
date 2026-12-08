"""Auto mode: pick the assistant for each question.

    portal data              -> Quick Assist (Groq) with read-only access to the database and the portal
    drafting / long analysis  -> Deep Analyst (Gemini), which never receives portal data
    anything else             -> Quick Assist

Plain word rules, so HR can see why a question went where; the answer shows which assistant replied.
"""

from __future__ import annotations

import re

_DATA = re.compile(
    r"\b(today|yesterday|this (week|month)|last (week|month)|\d{1,2}[-/ ](\d{1,2}|jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)"
    r"|attendance|absent|present|late|early|leave|on duty|wfh|missing punch|punch(ed)?|who|how many|count|list|show|"
    r"employee|staff|code|hod|department|team|manager|routing|recipient|email(s)? (sent|status|waiting)|approve|"
    r"sync|synced|job|jobs|schedule|scheduled|run|start|trigger|month-?end|upload(ed)?|bizom|sales|field|selfie|warning|"
    r"case(s)?|payroll|salary|payslip|expense|timesheet|report|trend|forecast|compare|coverage|api mode|audit|status)\b",
    re.I)
_DRAFT = re.compile(
    r"\b(draft|write|compose|letter|template|policy|policies|handbook|appraisal|self[- ]review|onboarding|offboarding|"
    r"explain in detail|in detail|summari[sz]e (this|the) (document|policy|text)|job description|circular|notice|"
    r"presentation|plan for|strategy|framework)\b", re.I)
_CODE = re.compile(r"\b[A-Z]{1,4}\d{3,6}\b")
_SPECIFIC = re.compile(
    r"\b(today|yesterday|this (week|month)|last (week|month)|\d{1,2}[-/ ](\d{1,2}|jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)"
    r"|using|based on|from the portal|our data|his|her|their|late days|absent days|attendance of|for (him|her|them))\b", re.I)


def decide(question: str) -> str:
    """'quick' or 'deep' for Auto mode."""
    q = question or ""
    data = bool(_DATA.search(q) or _CODE.search(q))
    draft = bool(_DRAFT.search(q))
    if data and not draft:
        return "quick"
    if draft and not data:
        return "deep"
    if draft and data:
        # "draft a warning letter for HO0034's late days" needs the data: Quick Assist can read it and draft.
        # "draft a leave policy" only mentions an HR topic: Deep Analyst writes it.
        return "quick" if _SPECIFIC.search(q) or _CODE.search(q) else "deep"
    return "deep" if len(q) > 600 else "quick"
