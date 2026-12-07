"""Data platform tables (docs/architecture/DATABASE_BLUEPRINT.md, Phase 2 and 3).

    ref.company        companies (APIS India is the first; a second company is data, not code)
    ingest.ingest_sourceregistry of every data source (section 8.1)
    ingest.ingest_batch one row per sync run or uploaded file
    ingest.raw_record  one row per DISTINCT version of a source row (unchanged rows only move last_seen / seen_count)
    ingest.dq_rule     data-quality rules; ingest.dq_issue: issues with a life cycle (open -> resolved / dismissed)
    audit.row_change   old / new values of every change to master and hand-typed data (sensitive values masked)
    ops.outbox         events written in the same transaction as the change (embedding queue, cache refresh, mails)
    ops.data_version   a counter per data domain, bumped on every change; cache keys include it
    ops.agg_cache      precomputed answers (dashboards), ready to send
    ops.latency_daily  p50 / p95 / p99 per route per day (section 13)

JSON columns are JSONB on PostgreSQL and JSON text on SQLite.
"""

from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import JSON, Boolean, Date, Float, ForeignKey, Index, Integer, String, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from core.timeutils import now_utc
from database.models.base import Base, BigId, UtcDateTime

Json = JSON().with_variant(JSONB(), "postgresql")


class Company(Base):
    __tablename__ = "company"
    __table_args__ = ({"schema": "ref"},)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    code: Mapped[str] = mapped_column(String(20), unique=True, nullable=False)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False, default=now_utc)


class IngestSource(Base):
    __tablename__ = "ingest_source"
    __table_args__ = ({"schema": "ingest"},)

    name: Mapped[str] = mapped_column(String(60), primary_key=True)
    kind: Mapped[str] = mapped_column(String(20), nullable=False)          # API_POLL FILE_UPLOAD INBOX MANUAL_ENTRY ...
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    owner: Mapped[str] = mapped_column(String(60), nullable=False)
    schedule: Mapped[str | None] = mapped_column(String(120))
    target: Mapped[str | None] = mapped_column(String(300))               # curated tables it feeds
    personal_data: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    retention_days: Mapped[int | None] = mapped_column(Integer)           # raw versions kept after last_seen_at
    parser_version: Mapped[str] = mapped_column(String(20), nullable=False, default="1")
    stale_after_hours: Mapped[int | None] = mapped_column(Integer)        # monitor alert when no batch for this long
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False, default=now_utc)


class IngestBatch(Base):
    __tablename__ = "ingest_batch"
    __table_args__ = (
        Index("ix_ingest_batch_source_started", "source", "started_at"),
        Index("ix_ingest_batch_file_sha256", "file_sha256"),
        {"schema": "ingest"},
    )

    id: Mapped[int] = mapped_column(BigId, primary_key=True, autoincrement=True)
    source: Mapped[str] = mapped_column(ForeignKey("ingest.ingest_source.name"), nullable=False)
    status: Mapped[str] = mapped_column(String(12), nullable=False, default="RUNNING")   # RUNNING OK PARTIAL FAILED
    started_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False, default=now_utc)
    finished_at: Mapped[datetime | None] = mapped_column(UtcDateTime)
    actor: Mapped[str | None] = mapped_column(String(100))
    file_name: Mapped[str | None] = mapped_column(String(300))
    file_sha256: Mapped[str | None] = mapped_column(String(64))
    file_size: Mapped[int | None] = mapped_column(Integer)
    duplicate_of: Mapped[int | None] = mapped_column(BigId)              # an earlier batch with the same file hash
    target_ref: Mapped[str | None] = mapped_column(String(100))          # lineage: e.g. "day_upload:123"
    rows_seen: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    rows_new: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    rows_unchanged: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    detail: Mapped[dict | None] = mapped_column(Json)


class RawRecord(Base):
    __tablename__ = "raw_record"
    __table_args__ = (
        UniqueConstraint("source", "natural_key", "payload_hash", name="uq_raw_record_version"),
        Index("ix_raw_record_key", "source", "natural_key"),
        Index("ix_raw_record_last_seen", "last_seen_at"),
        {"schema": "ingest"},
    )

    id: Mapped[int] = mapped_column(BigId, primary_key=True, autoincrement=True)
    source: Mapped[str] = mapped_column(String(60), nullable=False)
    natural_key: Mapped[str] = mapped_column(String(300), nullable=False)
    payload: Mapped[dict] = mapped_column(Json, nullable=False)
    payload_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    first_batch_id: Mapped[int] = mapped_column(BigId, nullable=False)
    last_batch_id: Mapped[int] = mapped_column(BigId, nullable=False)
    first_seen_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False)
    last_seen_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False)
    seen_count: Mapped[int] = mapped_column(Integer, nullable=False, default=1)


class DqRule(Base):
    __tablename__ = "dq_rule"
    __table_args__ = ({"schema": "ingest"},)

    code: Mapped[str] = mapped_column(String(40), primary_key=True)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    severity: Mapped[str] = mapped_column(String(10), nullable=False)     # INFO WARN ERROR
    entity: Mapped[str] = mapped_column(String(40), nullable=False)       # employee, punch, sales_day, ...
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)


class DqIssue(Base):
    __tablename__ = "dq_issue"
    __table_args__ = (
        UniqueConstraint("rule", "entity_key", name="uq_dq_issue_rule_key"),
        Index("ix_dq_issue_status", "status", "rule"),
        {"schema": "ingest"},
    )

    id: Mapped[int] = mapped_column(BigId, primary_key=True, autoincrement=True)
    rule: Mapped[str] = mapped_column(ForeignKey("ingest.dq_rule.code"), nullable=False)
    entity_key: Mapped[str] = mapped_column(String(200), nullable=False)
    detail: Mapped[dict | None] = mapped_column(Json)
    status: Mapped[str] = mapped_column(String(12), nullable=False, default="OPEN")      # OPEN RESOLVED DISMISSED
    first_seen_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False, default=now_utc)
    last_seen_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False, default=now_utc)
    seen_count: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    resolved_at: Mapped[datetime | None] = mapped_column(UtcDateTime)
    resolved_by: Mapped[str | None] = mapped_column(String(100))          # "auto" when the cause went away
    note: Mapped[str | None] = mapped_column(String(500))


class RowChange(Base):
    __tablename__ = "row_change"
    __table_args__ = (
        Index("ix_row_change_row", "table_name", "row_key"),
        Index("ix_row_change_occurred_at", "occurred_at"),
        {"schema": "audit"},
    )

    id: Mapped[int] = mapped_column(BigId, primary_key=True, autoincrement=True)
    occurred_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False, default=now_utc)
    table_name: Mapped[str] = mapped_column(String(80), nullable=False)
    row_key: Mapped[str] = mapped_column(String(200), nullable=False)
    action: Mapped[str] = mapped_column(String(10), nullable=False)       # INSERT UPDATE DELETE
    old: Mapped[dict | None] = mapped_column(Json)
    new: Mapped[dict | None] = mapped_column(Json)
    actor: Mapped[str | None] = mapped_column(String(100))
    batch_id: Mapped[int | None] = mapped_column(BigId)


class Outbox(Base):
    __tablename__ = "outbox"
    __table_args__ = (Index("ix_outbox_pending", "topic", "done_at", "available_at"), {"schema": "ops"})

    id: Mapped[int] = mapped_column(BigId, primary_key=True, autoincrement=True)
    topic: Mapped[str] = mapped_column(String(40), nullable=False)
    payload: Mapped[dict | None] = mapped_column(Json)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False, default=now_utc)
    available_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False, default=now_utc)
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    done_at: Mapped[datetime | None] = mapped_column(UtcDateTime)
    error: Mapped[str | None] = mapped_column(String(500))


class DataVersion(Base):
    __tablename__ = "data_version"
    __table_args__ = ({"schema": "ops"},)

    domain: Mapped[str] = mapped_column(String(30), primary_key=True)
    version: Mapped[int] = mapped_column(BigId, nullable=False, default=0)
    changed_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False, default=now_utc)


class AggCache(Base):
    __tablename__ = "agg_cache"
    __table_args__ = ({"schema": "ops"},)

    key: Mapped[str] = mapped_column(String(200), primary_key=True)
    versions: Mapped[str] = mapped_column(String(300), nullable=False)    # the data versions it was computed at
    payload: Mapped[dict | list] = mapped_column(Json, nullable=False)
    computed_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False, default=now_utc)
    compute_ms: Mapped[int | None] = mapped_column(Integer)


class LatencyDaily(Base):
    __tablename__ = "latency_daily"
    __table_args__ = ({"schema": "ops"},)

    day: Mapped[date] = mapped_column(Date, primary_key=True)
    route: Mapped[str] = mapped_column(String(160), primary_key=True)
    count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    p50_ms: Mapped[float] = mapped_column(Float, nullable=False, default=0)
    p95_ms: Mapped[float] = mapped_column(Float, nullable=False, default=0)
    p99_ms: Mapped[float] = mapped_column(Float, nullable=False, default=0)
    max_ms: Mapped[float] = mapped_column(Float, nullable=False, default=0)
    over_budget: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
