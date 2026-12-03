"""Reference material put in front of the model. Only NON-PERSONAL company material ever goes here.

Each source returns titled text blocks. Today they are read in full (Gemini's long context takes whole policy files);
to move to retrieval later, add a source that picks the passages matching `question` (for example from a vector
store) and register it in `SOURCES` - the gateway and the API do not change.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Protocol

from sqlalchemy import select
from sqlalchemy.orm import Session

QUICK_BUDGET = 5_000           # characters of reference material for Quick Assist (Groq per-minute token limits)


@dataclass(frozen=True)
class Snippet:
    title: str
    text: str


class ContextSource(Protocol):
    def snippets(self, session: Session, question: str, today: date) -> list[Snippet]: ...


class HolidayCalendar:
    """Upcoming holidays from Pocket HRMS (next 120 days), one line per holiday with its locations summarised.
    No personal data. Kept small: the full calendar repeats each holiday for ~400 locations and overran the Groq
    per-minute token limit on its own."""

    DAYS_AHEAD = 120
    MAX_LINES = 40

    def snippets(self, session: Session, question: str, today: date) -> list[Snippet]:
        from datetime import timedelta

        from database.models.staff import PocketHoliday

        rows = session.execute(
            select(PocketHoliday.holiday_date, PocketHoliday.name, PocketHoliday.location, PocketHoliday.is_optional)
            .where(PocketHoliday.holiday_date >= today, PocketHoliday.holiday_date <= today + timedelta(days=self.DAYS_AHEAD),
                   PocketHoliday.missing_since.is_(None))
            .order_by(PocketHoliday.holiday_date)
        ).all()
        if not rows:
            return []
        grouped: dict[tuple, list[str]] = {}
        optional: dict[tuple, bool] = {}
        for d, name, loc, opt in rows:
            key = (d, name or "Holiday")
            grouped.setdefault(key, []).append(loc)
            optional[key] = optional.get(key, True) and bool(opt)
        lines = []
        for (d, name), locs in list(grouped.items())[: self.MAX_LINES]:
            where = ", ".join(sorted(set(locs))) if len(set(locs)) <= 4 else f"{len(set(locs))} locations"
            lines.append(f"- {d.strftime('%d-%b-%Y (%a)')}: {name} - {where}{' (optional)' if optional[(d, name)] else ''}")
        return [Snippet(f"APIS India holidays, next {self.DAYS_AHEAD} days (Pocket HRMS)", "\n".join(lines))]


class PortalGuide:
    """What each part of the HR Command Centre is for, so the assistant can explain the portal and where to find things.
    Page names only - no data."""

    ABOUT = {
        "command-centre": "today's overview: workforce numbers, Head Office attendance, HR attention items, data health",
        "att-overview": "daily attendance overview, HO/Plant or Sales",
        "att-upload": "bring in a day's data: Pocket HRMS (Attendance Summary, On Duty, permissions typed in) or the three Bizom reports",
        "att-insights": "one day's attendance in detail: statuses, late / early, by HOD and team",
        "att-mail": "check and approve the daily emails to HODs, team leads, the Director and HR",
        "att-automation": "scheduled jobs: the 09:30 daily emails, month-end reports, backups",
        "att-routing": "who receives which daily email (HOD, team lead, managers)",
        "api-mode": "what Pocket HRMS delivers live and what is still manual; API mode settings",
        "att-review": "Field Sales warning signs to check: needs checking, calibration, selfie checks",
        "att-staff": "staff lists (Pocket HRMS directory; Sales staff and managers) and routing suggestions from Pocket HRMS",
        "rep-attendance": "attendance report for any date range, Excel download",
        "rep-employee": "one person's attendance day by day",
        "rep-emails": "every email sent, with delivery status",
        "analytics": "trends, comparisons and short forecasts",
        "sync-centre": "Pocket HRMS synchronisation status and manual sync",
        "settings": "counting rules, recipients and email sending settings",
    }

    def snippets(self, session: Session, question: str, today: date) -> list[Snippet]:
        from api.navigation import PAGES

        lines, seen = [], set()
        for p in PAGES:
            key = p.entry or p.slug
            if p.hidden or key in seen:
                continue
            seen.add(key)
            about = self.ABOUT.get(key)
            lines.append(f"- {p.section} > {p.entry_title or p.title}" + (f": {about}" if about else ""))
        return [Snippet("HR Command Centre: menu and what each page is for", "\n".join(lines))]


class PolicyFiles:
    """HR policy documents HR places as Markdown or text files in the policy folder (settings: ai.policy_dir)."""

    def __init__(self, folder: Path) -> None:
        self.folder = folder

    def snippets(self, session: Session, question: str, today: date) -> list[Snippet]:
        if not self.folder.is_dir():
            return []
        out = []
        for path in sorted(self.folder.iterdir()):
            if path.suffix.lower() in {".md", ".txt"} and path.is_file():
                text = path.read_text(encoding="utf-8", errors="replace").strip()
                if text:
                    out.append(Snippet(f"APIS India policy: {path.stem.replace('_', ' ')}", text))
        return out


def reference_text(sources: list[ContextSource], session: Session, question: str, today: date, budget: int) -> tuple[str, list[str]]:
    """The reference block for the system instruction (cut at `budget` characters) and the titles it contains."""
    parts, titles, used = [], [], 0
    for source in sources:
        for snip in source.snippets(session, question, today):
            block = f"### {snip.title}\n{snip.text}"
            if used + len(block) > budget:
                room = budget - used
                if room > 500:
                    parts.append(block[:room] + "\n[...cut for length]")
                    titles.append(snip.title)
                return "\n\n".join(parts), titles
            parts.append(block)
            titles.append(snip.title)
            used += len(block) + 2
    return "\n\n".join(parts), titles
