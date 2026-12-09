"""Workforce360 first cut: daily working-hours sheet uploads, hours entries, workforce master, department / designation
label map (docs/workforce360/README.md).

Additive only: four new tables in the `hr` schema. No existing table or row is changed. On PostgreSQL the read-only
APISIQ role already gets SELECT on new `hr` tables (default privileges from 0035).

Revision ID: 0036
Revises: 0035
Create Date: 2026-12-09
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0036"
down_revision = "0035"
branch_labels = None
depends_on = None

BigId = sa.BigInteger().with_variant(sa.Integer(), "sqlite")
TS = sa.DateTime(timezone=True)


def _pg() -> bool:
    return op.get_bind().dialect.name == "postgresql"


def _hours() -> sa.Numeric:
    return sa.Numeric(6, 2)


def upgrade() -> None:
    schema = "hr" if _pg() else None
    pre = "hr." if _pg() else ""
    op.create_table(
        "wf_import_batch",
        sa.Column("id", BigId, primary_key=True, autoincrement=True),
        sa.Column("kind", sa.String(30), nullable=False),
        sa.Column("file_name", sa.String(255), nullable=False),
        sa.Column("file_sha256", sa.String(64), nullable=False),
        sa.Column("period_from", sa.Date()),
        sa.Column("period_to", sa.Date()),
        sa.Column("rows_total", sa.Integer(), nullable=False),
        sa.Column("rows_flagged", sa.Integer(), nullable=False),
        sa.Column("rows_replaced", sa.Integer(), nullable=False),
        sa.Column("workers", sa.Integer(), nullable=False),
        sa.Column("summary", sa.Text(), nullable=False),
        sa.Column("imported_by", sa.String(100), nullable=False),
        sa.Column("imported_at", TS, nullable=False),
        schema=schema,
    )
    op.create_index("ix_wf_import_batch_sha", "wf_import_batch", ["file_sha256"], schema=schema)
    op.create_table(
        "wf_worker",
        sa.Column("id", BigId, primary_key=True, autoincrement=True),
        sa.Column("workforce_id", sa.String(20), nullable=False, unique=True),
        sa.Column("source_id", sa.String(50), nullable=False, unique=True),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("employment_type", sa.String(20), nullable=False),
        sa.Column("pocket_code", sa.String(50)),
        sa.Column("department_raw", sa.String(150)),
        sa.Column("designation_raw", sa.String(150)),
        sa.Column("first_seen", sa.Date()),
        sa.Column("last_seen", sa.Date()),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("source_system", sa.String(40), nullable=False),
        sa.Column("created_at", TS, nullable=False),
        sa.Column("updated_at", TS, nullable=False),
        schema=schema,
    )
    op.create_index("ix_wf_worker_type", "wf_worker", ["employment_type"], schema=schema)
    op.create_table(
        "wf_hours_entry",
        sa.Column("id", BigId, primary_key=True, autoincrement=True),
        sa.Column("batch_id", BigId, sa.ForeignKey(f"{pre}wf_import_batch.id"), nullable=False),
        sa.Column("row_no", sa.Integer(), nullable=False),
        sa.Column("work_date", sa.Date(), nullable=False),
        sa.Column("worker_id", BigId, sa.ForeignKey(f"{pre}wf_worker.id")),
        sa.Column("source_id", sa.String(50)),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("department_raw", sa.String(150)),
        sa.Column("designation_raw", sa.String(150)),
        sa.Column("shift_text", sa.String(120)),
        sa.Column("shift_start", sa.String(5)),
        sa.Column("shift_end", sa.String(5)),
        sa.Column("shift_span", _hours()),
        sa.Column("shift_hours", _hours()),
        sa.Column("extra_hours", _hours()),
        sa.Column("total_hours", _hours()),
        sa.Column("total_raw", sa.String(40)),
        sa.Column("remark", sa.String(200)),
        sa.Column("flags", sa.String(200), nullable=False),
        sa.Column("is_current", sa.Boolean(), nullable=False),
        schema=schema,
    )
    op.create_index("ix_wf_hours_entry_date", "wf_hours_entry", ["work_date", "is_current"], schema=schema)
    op.create_index("ix_wf_hours_entry_source", "wf_hours_entry", ["source_id"], schema=schema)
    op.create_table(
        "wf_label_map",
        sa.Column("kind", sa.String(20), primary_key=True),
        sa.Column("raw", sa.String(150), primary_key=True),
        sa.Column("label", sa.String(150), nullable=False),
        sa.Column("confirmed", sa.Boolean(), nullable=False),
        sa.Column("updated_by", sa.String(100)),
        sa.Column("updated_at", TS, nullable=False),
        schema=schema,
    )


def downgrade() -> None:
    schema = "hr" if _pg() else None
    op.drop_table("wf_label_map", schema=schema)
    op.drop_table("wf_hours_entry", schema=schema)
    op.drop_table("wf_worker", schema=schema)
    op.drop_table("wf_import_batch", schema=schema)
