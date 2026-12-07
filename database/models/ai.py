"""APISIQ tables (docs/architecture/DATABASE_BLUEPRINT.md, sections 10.5 to 10.7).

    ai.embedding_model  embedding models (Ollama tag, dimensions); one is active
    ai.ai_document      a source text (policy file, FAQ, approved Q and A), its sensitivity and content hash
    ai.ai_chunk         passages of a document with their embedding (a JSON list; pgvector search where the extension loads)
    ai.answer_cache     exact-match answers to single data questions, keyed by data version and the user's scope
    ai.ai_feedback      answers a user marked wrong: the MASKED question only, for HR review (decision D9)
    ai.eval_case        the test sets: regression (must pass 100%) and held-out (reports real accuracy)
    ai.eval_run / ai.eval_result   evaluation runs per provider and model
    ai.shadow_result    the local model answering invisibly beside the live one (switch-over gate, 10.6)
    ai.model_gate       gate decisions: which model passed, when, with which figures

Never stored here: answer text of real conversations, bank / PAN / Aadhaar values, salary figures.
"""

from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import Boolean, Date, Float, ForeignKey, Index, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from core.timeutils import now_utc
from database.models.base import Base, BigId, UtcDateTime
from database.models.platform import Json


class EmbeddingModel(Base):
    __tablename__ = "embedding_model"
    __table_args__ = ({"schema": "ai"},)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(100), unique=True, nullable=False)     # Ollama tag, pinned
    dims: Mapped[int] = mapped_column(Integer, nullable=False)
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False, default=now_utc)


class AiDocument(Base):
    __tablename__ = "ai_document"
    __table_args__ = (UniqueConstraint("source", "ref", name="uq_ai_document_source_ref"), {"schema": "ai"})

    id: Mapped[int] = mapped_column(BigId, primary_key=True, autoincrement=True)
    source: Mapped[str] = mapped_column(String(20), nullable=False)        # POLICY FAQ QA
    ref: Mapped[str] = mapped_column(String(300), nullable=False)          # file name, or qa:<id>
    title: Mapped[str] = mapped_column(String(300), nullable=False)
    sensitivity: Mapped[str] = mapped_column(String(20), nullable=False, default="COMPANY")   # COMPANY HR
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False, default=now_utc)
    deleted_at: Mapped[datetime | None] = mapped_column(UtcDateTime)


class AiChunk(Base):
    __tablename__ = "ai_chunk"
    __table_args__ = (
        UniqueConstraint("document_id", "seq", name="uq_ai_chunk_document_seq"),
        Index("ix_ai_chunk_model", "model_id"),
        {"schema": "ai"},
    )

    id: Mapped[int] = mapped_column(BigId, primary_key=True, autoincrement=True)
    document_id: Mapped[int] = mapped_column(ForeignKey("ai.ai_document.id", ondelete="CASCADE"), nullable=False)
    seq: Mapped[int] = mapped_column(Integer, nullable=False)
    heading: Mapped[str | None] = mapped_column(String(300))
    text: Mapped[str] = mapped_column(Text, nullable=False)
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    model_id: Mapped[int | None] = mapped_column(ForeignKey("ai.embedding_model.id"))
    # a JSON list of floats on every database (JSONB on PostgreSQL). With the vector extension, search casts it
    # ((embedding::text)::vector) and uses a per-model HNSW index; without it, cosine runs in Python (ai/search.py).
    embedding: Mapped[list[float] | None] = mapped_column(Json)
    embedded_at: Mapped[datetime | None] = mapped_column(UtcDateTime)


class AnswerCache(Base):
    __tablename__ = "answer_cache"
    __table_args__ = (Index("ix_ai_answer_cache_expires", "expires_at"), {"schema": "ai"})

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    route: Mapped[str] = mapped_column(String(10), nullable=False)
    payload: Mapped[dict] = mapped_column(Json, nullable=False)           # meta, text, sources (no question)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False, default=now_utc)
    expires_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False)
    hits: Mapped[int] = mapped_column(Integer, nullable=False, default=0)


class AiFeedback(Base):
    __tablename__ = "ai_feedback"
    __table_args__ = (Index("ix_ai_feedback_status", "status", "created_at"), {"schema": "ai"})

    id: Mapped[int] = mapped_column(BigId, primary_key=True, autoincrement=True)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False, default=now_utc)
    question_masked: Mapped[str] = mapped_column(Text, nullable=False)
    note: Mapped[str | None] = mapped_column(String(1000))
    route: Mapped[str | None] = mapped_column(String(10))
    provider: Mapped[str | None] = mapped_column(String(20))
    model: Mapped[str | None] = mapped_column(String(100))
    status: Mapped[str] = mapped_column(String(12), nullable=False, default="NEW")   # NEW CONFIRMED REJECTED
    reviewed_by: Mapped[str | None] = mapped_column(String(100))
    reviewed_at: Mapped[datetime | None] = mapped_column(UtcDateTime)
    eval_case_id: Mapped[int | None] = mapped_column(BigId)


class EvalCase(Base):
    __tablename__ = "eval_case"
    __table_args__ = ({"schema": "ai"},)

    id: Mapped[int] = mapped_column(BigId, primary_key=True, autoincrement=True)
    code: Mapped[str] = mapped_column(String(40), unique=True, nullable=False)
    split: Mapped[str] = mapped_column(String(12), nullable=False)        # REGRESSION HELD_OUT
    kind: Mapped[str] = mapped_column(String(12), nullable=False)         # DATA POLICY DRAFT REFUSAL PERMISSION
    question: Mapped[str] = mapped_column(Text, nullable=False)
    expected: Mapped[dict] = mapped_column(Json, nullable=False)
    permissions: Mapped[str] = mapped_column(String(300), nullable=False, default="USE_AI,VIEW_INSIGHTS")
    origin: Mapped[str] = mapped_column(String(12), nullable=False, default="SEED")   # SEED HR FEEDBACK
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False, default=now_utc)


class EvalRun(Base):
    __tablename__ = "eval_run"
    __table_args__ = ({"schema": "ai"},)

    id: Mapped[int] = mapped_column(BigId, primary_key=True, autoincrement=True)
    started_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False, default=now_utc)
    finished_at: Mapped[datetime | None] = mapped_column(UtcDateTime)
    provider: Mapped[str] = mapped_column(String(20), nullable=False)
    model: Mapped[str] = mapped_column(String(100), nullable=False)
    split: Mapped[str] = mapped_column(String(12), nullable=False)
    cases: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    passed: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    score: Mapped[float] = mapped_column(Float, nullable=False, default=0)
    p95_first_ms: Mapped[float | None] = mapped_column(Float)
    p95_total_ms: Mapped[float | None] = mapped_column(Float)
    detail: Mapped[dict | None] = mapped_column(Json)


class EvalResult(Base):
    __tablename__ = "eval_result"
    __table_args__ = ({"schema": "ai"},)

    id: Mapped[int] = mapped_column(BigId, primary_key=True, autoincrement=True)
    run_id: Mapped[int] = mapped_column(ForeignKey("ai.eval_run.id", ondelete="CASCADE"), nullable=False)
    case_code: Mapped[str] = mapped_column(String(40), nullable=False)
    passed: Mapped[bool] = mapped_column(Boolean, nullable=False)
    reason: Mapped[str | None] = mapped_column(String(500))
    first_ms: Mapped[float | None] = mapped_column(Float)
    total_ms: Mapped[float | None] = mapped_column(Float)
    tools: Mapped[list | None] = mapped_column(Json)


class ShadowResult(Base):
    __tablename__ = "shadow_result"
    __table_args__ = (Index("ix_ai_shadow_result_at", "at"), {"schema": "ai"})

    id: Mapped[int] = mapped_column(BigId, primary_key=True, autoincrement=True)
    at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False, default=now_utc)
    question_hash: Mapped[str] = mapped_column(String(64), nullable=False)   # never the question itself
    route: Mapped[str] = mapped_column(String(10), nullable=False)
    primary_model: Mapped[str] = mapped_column(String(120), nullable=False)
    local_model: Mapped[str] = mapped_column(String(120), nullable=False)
    numbers_primary: Mapped[list | None] = mapped_column(Json)
    numbers_local: Mapped[list | None] = mapped_column(Json)
    numbers_agree: Mapped[bool | None] = mapped_column(Boolean)
    tools_agree: Mapped[bool | None] = mapped_column(Boolean)
    primary_ms: Mapped[float | None] = mapped_column(Float)
    local_ms: Mapped[float | None] = mapped_column(Float)
    local_first_ms: Mapped[float | None] = mapped_column(Float)
    error: Mapped[str | None] = mapped_column(String(300))
    review: Mapped[str | None] = mapped_column(String(20))      # LOCAL_RIGHT EQUAL PRIMARY_RIGHT (HR judgement)
    reviewed_by: Mapped[str | None] = mapped_column(String(100))


class ModelGate(Base):
    __tablename__ = "model_gate"
    __table_args__ = ({"schema": "ai"},)

    id: Mapped[int] = mapped_column(BigId, primary_key=True, autoincrement=True)
    at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False, default=now_utc)
    model: Mapped[str] = mapped_column(String(120), nullable=False)
    passed: Mapped[bool] = mapped_column(Boolean, nullable=False)
    detail: Mapped[dict] = mapped_column(Json, nullable=False)
    checked_by: Mapped[str] = mapped_column(String(100), nullable=False)
    window_start: Mapped[date | None] = mapped_column(Date)
    window_end: Mapped[date | None] = mapped_column(Date)
