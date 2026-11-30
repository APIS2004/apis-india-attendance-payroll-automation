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

QUICK_BUDGET = 12_000          # characters of reference material for Quick Assist (smaller, faster model)


@dataclass(frozen=True)
class Snippet:
    title: str
    text: str


class ContextSource(Protocol):
    def snippets(self, session: Session, question: str, today: date) -> list[Snippet]: ...


class HolidayCalendar:
    """This year's and next year's holidays from Pocket HRMS (dates, names, locations). No personal data."""

    def snippets(self, session: Session, question: str, today: date) -> list[Snippet]:
        from database.models.staff import PocketHoliday

        rows = session.scalars(
            select(PocketHoliday)
            .where(PocketHoliday.year.in_([today.year, today.year + 1]), PocketHoliday.missing_since.is_(None))
            .order_by(PocketHoliday.holiday_date, PocketHoliday.location)
        ).all()
        if not rows:
            return []
        lines = [f"- {r.holiday_date.strftime('%d-%b-%Y (%a)')}: {r.name or 'Holiday'} - {r.location}"
                 f"{' (optional)' if r.is_optional else ''}" for r in rows[:400]]
        return [Snippet("APIS India holiday calendar (Pocket HRMS)", "\n".join(lines))]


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
