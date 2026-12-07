"""Data platform tables: company, ingestion landing and data quality, row history, outbox, caches, APISIQ.

docs/architecture/DATABASE_BLUEPRINT.md Phases 2 to 5. Additive only: new schemas (PostgreSQL) and new tables; no
existing table or row is changed. The rows of the source registry, the data-quality rules and the company are synced
from code at `init-db` (ingestion/registry.py), like the access roles.

Table names are unique across all schemas (SQLite flattens the schemas into one namespace).

PostgreSQL extras (full-text column and index, read-only grants and row-level security) are in 0033.

Revision ID: 0031
Revises: 0030
Create Date: 2026-12-07
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0031"
down_revision = "0030"
branch_labels = None
depends_on = None

BigId = sa.BigInteger().with_variant(sa.Integer(), "sqlite")
TS = sa.DateTime(timezone=True)
Json = sa.JSON().with_variant(JSONB(), "postgresql")
NEW_SCHEMAS = ("ingest", "ai")


def _pg() -> bool:
    return op.get_bind().dialect.name == "postgresql"


def _s(name: str) -> str | None:
    return name if _pg() else None


def _id() -> sa.Column:
    return sa.Column("id", BigId, primary_key=True, autoincrement=True)


def upgrade() -> None:
    if _pg():
        for s in NEW_SCHEMAS:
            op.execute(f'CREATE SCHEMA IF NOT EXISTS "{s}"')

    op.create_table(
        "company",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("code", sa.String(20), nullable=False, unique=True),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("created_at", TS, nullable=False),
        schema=_s("ref"),
    )

    # ------------------------------------------------------------------ ingestion
    op.create_table(
        "ingest_source",
        sa.Column("name", sa.String(60), primary_key=True),
        sa.Column("kind", sa.String(20), nullable=False),
        sa.Column("title", sa.String(200), nullable=False),
        sa.Column("owner", sa.String(60), nullable=False),
        sa.Column("schedule", sa.String(120)),
        sa.Column("target", sa.String(300)),
        sa.Column("personal_data", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("retention_days", sa.Integer()),
        sa.Column("parser_version", sa.String(20), nullable=False, server_default="1"),
        sa.Column("stale_after_hours", sa.Integer()),
        sa.Column("active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("created_at", TS, nullable=False),
        schema=_s("ingest"),
    )
    op.create_table(
        "ingest_batch",
        _id(),
        sa.Column("source", sa.String(60), sa.ForeignKey(f"{'ingest.' if _pg() else ''}ingest_source.name"), nullable=False),
        sa.Column("status", sa.String(12), nullable=False, server_default="RUNNING"),
        sa.Column("started_at", TS, nullable=False),
        sa.Column("finished_at", TS),
        sa.Column("actor", sa.String(100)),
        sa.Column("file_name", sa.String(300)),
        sa.Column("file_sha256", sa.String(64)),
        sa.Column("file_size", sa.Integer()),
        sa.Column("duplicate_of", BigId),
        sa.Column("target_ref", sa.String(100)),
        sa.Column("rows_seen", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("rows_new", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("rows_unchanged", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("detail", Json),
        schema=_s("ingest"),
    )
    op.create_index("ix_ingest_batch_source_started", "ingest_batch", ["source", "started_at"], schema=_s("ingest"))
    op.create_index("ix_ingest_batch_file_sha256", "ingest_batch", ["file_sha256"], schema=_s("ingest"))
    op.create_table(
        "raw_record",
        _id(),
        sa.Column("source", sa.String(60), nullable=False),
        sa.Column("natural_key", sa.String(300), nullable=False),
        sa.Column("payload", Json, nullable=False),
        sa.Column("payload_hash", sa.String(64), nullable=False),
        sa.Column("first_batch_id", BigId, nullable=False),
        sa.Column("last_batch_id", BigId, nullable=False),
        sa.Column("first_seen_at", TS, nullable=False),
        sa.Column("last_seen_at", TS, nullable=False),
        sa.Column("seen_count", sa.Integer(), nullable=False, server_default="1"),
        sa.UniqueConstraint("source", "natural_key", "payload_hash", name="uq_raw_record_version"),
        schema=_s("ingest"),
    )
    op.create_index("ix_raw_record_key", "raw_record", ["source", "natural_key"], schema=_s("ingest"))
    op.create_index("ix_raw_record_last_seen", "raw_record", ["last_seen_at"], schema=_s("ingest"))
    op.create_table(
        "dq_rule",
        sa.Column("code", sa.String(40), primary_key=True),
        sa.Column("title", sa.String(200), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("severity", sa.String(10), nullable=False),
        sa.Column("entity", sa.String(40), nullable=False),
        sa.Column("active", sa.Boolean(), nullable=False, server_default=sa.true()),
        schema=_s("ingest"),
    )
    op.create_table(
        "dq_issue",
        _id(),
        sa.Column("rule", sa.String(40), sa.ForeignKey(f"{'ingest.' if _pg() else ''}dq_rule.code"), nullable=False),
        sa.Column("entity_key", sa.String(200), nullable=False),
        sa.Column("detail", Json),
        sa.Column("status", sa.String(12), nullable=False, server_default="OPEN"),
        sa.Column("first_seen_at", TS, nullable=False),
        sa.Column("last_seen_at", TS, nullable=False),
        sa.Column("seen_count", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("resolved_at", TS),
        sa.Column("resolved_by", sa.String(100)),
        sa.Column("note", sa.String(500)),
        sa.UniqueConstraint("rule", "entity_key", name="uq_dq_issue_rule_key"),
        schema=_s("ingest"),
    )
    op.create_index("ix_dq_issue_status", "dq_issue", ["status", "rule"], schema=_s("ingest"))

    # ------------------------------------------------------------------ audit + ops
    op.create_table(
        "row_change",
        _id(),
        sa.Column("occurred_at", TS, nullable=False),
        sa.Column("table_name", sa.String(80), nullable=False),
        sa.Column("row_key", sa.String(200), nullable=False),
        sa.Column("action", sa.String(10), nullable=False),
        sa.Column("old", Json),
        sa.Column("new", Json),
        sa.Column("actor", sa.String(100)),
        sa.Column("batch_id", BigId),
        schema=_s("audit"),
    )
    op.create_index("ix_row_change_row", "row_change", ["table_name", "row_key"], schema=_s("audit"))
    op.create_index("ix_row_change_occurred_at", "row_change", ["occurred_at"], schema=_s("audit"))
    op.create_table(
        "outbox",
        _id(),
        sa.Column("topic", sa.String(40), nullable=False),
        sa.Column("payload", Json),
        sa.Column("created_at", TS, nullable=False),
        sa.Column("available_at", TS, nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("done_at", TS),
        sa.Column("error", sa.String(500)),
        schema=_s("ops"),
    )
    op.create_index("ix_outbox_pending", "outbox", ["topic", "done_at", "available_at"], schema=_s("ops"))
    op.create_table(
        "data_version",
        sa.Column("domain", sa.String(30), primary_key=True),
        sa.Column("version", BigId, nullable=False, server_default="0"),
        sa.Column("changed_at", TS, nullable=False),
        schema=_s("ops"),
    )
    op.create_table(
        "agg_cache",
        sa.Column("key", sa.String(200), primary_key=True),
        sa.Column("versions", sa.String(300), nullable=False),
        sa.Column("payload", Json, nullable=False),
        sa.Column("computed_at", TS, nullable=False),
        sa.Column("compute_ms", sa.Integer()),
        schema=_s("ops"),
    )
    op.create_table(
        "latency_daily",
        sa.Column("day", sa.Date(), primary_key=True),
        sa.Column("route", sa.String(160), primary_key=True),
        sa.Column("count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("p50_ms", sa.Float(), nullable=False, server_default="0"),
        sa.Column("p95_ms", sa.Float(), nullable=False, server_default="0"),
        sa.Column("p99_ms", sa.Float(), nullable=False, server_default="0"),
        sa.Column("max_ms", sa.Float(), nullable=False, server_default="0"),
        sa.Column("over_budget", sa.Integer(), nullable=False, server_default="0"),
        schema=_s("ops"),
    )

    # ------------------------------------------------------------------ APISIQ
    ai = _s("ai")
    pre = "ai." if _pg() else ""
    op.create_table(
        "embedding_model",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("name", sa.String(100), nullable=False, unique=True),
        sa.Column("dims", sa.Integer(), nullable=False),
        sa.Column("active", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("created_at", TS, nullable=False),
        schema=ai,
    )
    op.create_table(
        "ai_document",
        _id(),
        sa.Column("source", sa.String(20), nullable=False),
        sa.Column("ref", sa.String(300), nullable=False),
        sa.Column("title", sa.String(300), nullable=False),
        sa.Column("sensitivity", sa.String(20), nullable=False, server_default="COMPANY"),
        sa.Column("content_hash", sa.String(64), nullable=False),
        sa.Column("updated_at", TS, nullable=False),
        sa.Column("deleted_at", TS),
        sa.UniqueConstraint("source", "ref", name="uq_ai_document_source_ref"),
        schema=ai,
    )
    op.create_table(
        "ai_chunk",
        _id(),
        sa.Column("document_id", BigId, sa.ForeignKey(f"{pre}ai_document.id", ondelete="CASCADE"), nullable=False),
        sa.Column("seq", sa.Integer(), nullable=False),
        sa.Column("heading", sa.String(300)),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("content_hash", sa.String(64), nullable=False),
        sa.Column("model_id", sa.Integer(), sa.ForeignKey(f"{pre}embedding_model.id")),
        sa.Column("embedding", Json),                   # JSON list; pgvector search casts it (0033, ai/search.py)
        sa.Column("embedded_at", TS),
        sa.UniqueConstraint("document_id", "seq", name="uq_ai_chunk_document_seq"),
        schema=ai,
    )
    op.create_index("ix_ai_chunk_model", "ai_chunk", ["model_id"], schema=ai)
    op.create_table(
        "answer_cache",
        sa.Column("key", sa.String(64), primary_key=True),
        sa.Column("route", sa.String(10), nullable=False),
        sa.Column("payload", Json, nullable=False),
        sa.Column("created_at", TS, nullable=False),
        sa.Column("expires_at", TS, nullable=False),
        sa.Column("hits", sa.Integer(), nullable=False, server_default="0"),
        schema=ai,
    )
    op.create_index("ix_ai_answer_cache_expires", "answer_cache", ["expires_at"], schema=ai)
    op.create_table(
        "ai_feedback",
        _id(),
        sa.Column("created_at", TS, nullable=False),
        sa.Column("question_masked", sa.Text(), nullable=False),
        sa.Column("note", sa.String(1000)),
        sa.Column("route", sa.String(10)),
        sa.Column("provider", sa.String(20)),
        sa.Column("model", sa.String(100)),
        sa.Column("status", sa.String(12), nullable=False, server_default="NEW"),
        sa.Column("reviewed_by", sa.String(100)),
        sa.Column("reviewed_at", TS),
        sa.Column("eval_case_id", BigId),
        schema=ai,
    )
    op.create_index("ix_ai_feedback_status", "ai_feedback", ["status", "created_at"], schema=ai)
    op.create_table(
        "eval_case",
        _id(),
        sa.Column("code", sa.String(40), nullable=False, unique=True),
        sa.Column("split", sa.String(12), nullable=False),
        sa.Column("kind", sa.String(12), nullable=False),
        sa.Column("question", sa.Text(), nullable=False),
        sa.Column("expected", Json, nullable=False),
        sa.Column("permissions", sa.String(300), nullable=False, server_default="USE_AI,VIEW_INSIGHTS"),
        sa.Column("origin", sa.String(12), nullable=False, server_default="SEED"),
        sa.Column("active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("created_at", TS, nullable=False),
        schema=ai,
    )
    op.create_table(
        "eval_run",
        _id(),
        sa.Column("started_at", TS, nullable=False),
        sa.Column("finished_at", TS),
        sa.Column("provider", sa.String(20), nullable=False),
        sa.Column("model", sa.String(100), nullable=False),
        sa.Column("split", sa.String(12), nullable=False),
        sa.Column("cases", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("passed", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("score", sa.Float(), nullable=False, server_default="0"),
        sa.Column("p95_first_ms", sa.Float()),
        sa.Column("p95_total_ms", sa.Float()),
        sa.Column("detail", Json),
        schema=ai,
    )
    op.create_table(
        "eval_result",
        _id(),
        sa.Column("run_id", BigId, sa.ForeignKey(f"{pre}eval_run.id", ondelete="CASCADE"), nullable=False),
        sa.Column("case_code", sa.String(40), nullable=False),
        sa.Column("passed", sa.Boolean(), nullable=False),
        sa.Column("reason", sa.String(500)),
        sa.Column("first_ms", sa.Float()),
        sa.Column("total_ms", sa.Float()),
        sa.Column("tools", Json),
        schema=ai,
    )
    op.create_table(
        "shadow_result",
        _id(),
        sa.Column("at", TS, nullable=False),
        sa.Column("question_hash", sa.String(64), nullable=False),
        sa.Column("route", sa.String(10), nullable=False),
        sa.Column("primary_model", sa.String(120), nullable=False),
        sa.Column("local_model", sa.String(120), nullable=False),
        sa.Column("numbers_primary", Json),
        sa.Column("numbers_local", Json),
        sa.Column("numbers_agree", sa.Boolean()),
        sa.Column("tools_agree", sa.Boolean()),
        sa.Column("primary_ms", sa.Float()),
        sa.Column("local_ms", sa.Float()),
        sa.Column("local_first_ms", sa.Float()),
        sa.Column("error", sa.String(300)),
        sa.Column("review", sa.String(20)),
        sa.Column("reviewed_by", sa.String(100)),
        schema=ai,
    )
    op.create_index("ix_ai_shadow_result_at", "shadow_result", ["at"], schema=ai)
    op.create_table(
        "model_gate",
        _id(),
        sa.Column("at", TS, nullable=False),
        sa.Column("model", sa.String(120), nullable=False),
        sa.Column("passed", sa.Boolean(), nullable=False),
        sa.Column("detail", Json, nullable=False),
        sa.Column("checked_by", sa.String(100), nullable=False),
        sa.Column("window_start", sa.Date()),
        sa.Column("window_end", sa.Date()),
        schema=ai,
    )


def downgrade() -> None:
    ai = _s("ai")
    for t in ("model_gate", "shadow_result", "eval_result", "eval_run", "eval_case", "ai_feedback", "answer_cache",
              "ai_chunk", "ai_document", "embedding_model"):
        op.drop_table(t, schema=ai)
    for t in ("latency_daily", "agg_cache", "data_version", "outbox"):
        op.drop_table(t, schema=_s("ops"))
    op.drop_table("row_change", schema=_s("audit"))
    for t in ("dq_issue", "dq_rule", "raw_record", "ingest_batch", "ingest_source"):
        op.drop_table(t, schema=_s("ingest"))
    op.drop_table("company", schema=_s("ref"))
    if _pg():
        for s in NEW_SCHEMAS:
            op.execute(f'DROP SCHEMA IF EXISTS "{s}"')
