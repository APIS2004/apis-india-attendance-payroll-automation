"""audit.* tables (PRD 10.3). The activity log is append-only by convention; page_view_daily only counts up."""

from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import Date, Index, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from core.timeutils import now_utc
from database.models.base import Base, BigId, UtcDateTime

SCHEMA = "audit"


class UserActivityLog(Base):
    __tablename__ = "user_activity_log"
    __table_args__ = (
        Index("ix_user_activity_log_occurred_at", "occurred_at"),
        Index("ix_user_activity_log_user_id", "user_id"),
        {"schema": SCHEMA},
    )

    activity_id: Mapped[int] = mapped_column(BigId, primary_key=True, autoincrement=True)
    occurred_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False, default=now_utc)
    user_id: Mapped[int | None] = mapped_column(Integer)          # no FK: audit must survive user changes
    username: Mapped[str | None] = mapped_column(String(100))
    action: Mapped[str] = mapped_column(String(50), nullable=False)
    outcome: Mapped[str] = mapped_column(String(20), nullable=False)
    detail: Mapped[str | None] = mapped_column(Text)               # JSON, redacted


class PageViewDaily(Base):
    """How often each screen is opened per day, by role (roadmap step 0). Deliberately no user id or name: this
    measures which pages matter, not who works how. One row per (day, page, role); `views` is a counter."""
    __tablename__ = "page_view_daily"
    __table_args__ = ({"schema": SCHEMA},)

    day: Mapped[date] = mapped_column(Date, primary_key=True)
    slug: Mapped[str] = mapped_column(String(64), primary_key=True)
    role: Mapped[str] = mapped_column(String(20), primary_key=True)
    views: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
