"""APISIQ policy search (blueprint 10.4): HR's policy files are split into passages, indexed, and only the passages
that match a question are put in front of the model.

    index_policies(session, folder)      files -> ai.ai_document / ai.ai_chunk (unchanged files are skipped);
                                         queues an "ai.embed" outbox job when an embedding model is configured
    embed_pending(session, embedder)     the outbox worker: embeds passages without a vector for the active model
    search(session, question, k)         keyword ranking (PostgreSQL full text, else in Python), fused with vector
                                         ranking when embeddings exist (pgvector when the extension loads, else
                                         cosine in Python); reciprocal rank fusion
    PolicySearch                         a ContextSource (ai/context.py); falls back to whole files if not indexed

Only company policy text is indexed (never personal data). `python main.py ai-index` builds the index.
"""

from __future__ import annotations

import hashlib
import math
import re
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from ai.context import PolicyFiles, Snippet
from core.timeutils import now_utc
from database.models.ai import AiChunk, AiDocument, EmbeddingModel

CHUNK_CHARS = 900
OVERLAP = 120
RRF_K = 60
EMBED_TOPIC = "ai.embed"
_WORD = re.compile(r"[a-z0-9]+")
STOP = frozenset("a an and are as at be by can do does for from has have how i in is it of on or our the to was what "
                 "when where which who will with you your".split())


def sha(text_: str) -> str:
    return hashlib.sha256(text_.encode("utf-8")).hexdigest()


def chunk_text(body: str) -> list[tuple[str | None, str]]:
    """(heading, passage) pairs: split at Markdown headings, then into windows of about CHUNK_CHARS at paragraph
    boundaries (a longer paragraph is cut with a small overlap)."""
    sections: list[tuple[str | None, list[str]]] = [(None, [])]
    for line in body.splitlines():
        m = re.match(r"^\s{0,3}#{1,6}\s+(.*)$", line)
        if m:
            sections.append((m.group(1).strip()[:300], []))
        else:
            sections[-1][1].append(line)
    out: list[tuple[str | None, str]] = []
    for heading, lines in sections:
        paras = [p.strip() for p in "\n".join(lines).split("\n\n") if p.strip()]
        buf = ""
        for p in paras:
            while len(p) > CHUNK_CHARS:
                if buf:
                    out.append((heading, buf))
                    buf = ""
                out.append((heading, p[:CHUNK_CHARS]))
                p = p[CHUNK_CHARS - OVERLAP:]
            if buf and len(buf) + len(p) + 2 > CHUNK_CHARS:
                out.append((heading, buf))
                buf = ""
            buf = f"{buf}\n\n{p}" if buf else p
        if buf:
            out.append((heading, buf))
    return out


def index_policies(session: Session, folder: Path) -> dict:
    found = {}
    if folder.is_dir():
        for path in sorted(folder.iterdir()):
            if path.is_file() and path.suffix.lower() in {".md", ".txt"}:
                body = path.read_text(encoding="utf-8", errors="replace").strip()
                if body:
                    found[path.name] = (path.stem.replace("_", " "), body)
    docs = {d.ref: d for d in session.scalars(select(AiDocument).where(AiDocument.source == "POLICY"))}
    stats = {"documents": len(found), "changed": 0, "unchanged": 0, "removed": 0, "chunks": 0}
    ts = now_utc()
    for ref, (title, body) in found.items():
        h = sha(body)
        doc = docs.pop(ref, None)
        if doc is not None and doc.content_hash == h and doc.deleted_at is None:
            stats["unchanged"] += 1
            continue
        if doc is None:
            doc = AiDocument(source="POLICY", ref=ref, title=f"APIS India policy: {title}", content_hash=h)
            session.add(doc)
            session.flush()
        else:
            for c in session.scalars(select(AiChunk).where(AiChunk.document_id == doc.id)):
                session.delete(c)
            session.flush()
            doc.content_hash, doc.deleted_at, doc.updated_at = h, None, ts
        for seq, (heading, passage) in enumerate(chunk_text(body)):
            session.add(AiChunk(document_id=doc.id, seq=seq, heading=heading, text=passage, content_hash=sha(passage)))
            stats["chunks"] += 1
        stats["changed"] += 1
    for doc in docs.values():
        if doc.deleted_at is None:
            doc.deleted_at = ts
            stats["removed"] += 1
    session.flush()
    if stats["changed"]:
        from dataplatform import outbox
        outbox.publish(session, EMBED_TOPIC, {"reason": "index", "changed": stats["changed"]})
        session.flush()
    return stats


def _active_model(session: Session) -> EmbeddingModel | None:
    return session.scalar(select(EmbeddingModel).where(EmbeddingModel.active.is_(True)).order_by(EmbeddingModel.id.desc()))


def embed_pending(session: Session, embedder, *, batch: int = 32) -> dict:
    """Embed every live passage that has no vector from the configured model. Registers the model on first use."""
    model = session.scalar(select(EmbeddingModel).where(EmbeddingModel.name == embedder.model))
    todo = list(session.scalars(
        select(AiChunk).join(AiDocument, AiDocument.id == AiChunk.document_id)
        .where(AiDocument.deleted_at.is_(None),
               (AiChunk.model_id.is_(None)) if model is None else
               ((AiChunk.model_id.is_(None)) | (AiChunk.model_id != model.id) | AiChunk.embedding.is_(None)))
        .order_by(AiChunk.id)))
    done = 0
    for i in range(0, len(todo), batch):
        part = todo[i:i + batch]
        vectors = embedder.embed([(c.heading + "\n" if c.heading else "") + c.text for c in part])
        if model is None:
            for m in session.scalars(select(EmbeddingModel).where(EmbeddingModel.active.is_(True))):
                m.active = False
            model = EmbeddingModel(name=embedder.model, dims=len(vectors[0]), active=True)
            session.add(model)
            session.flush()
        ts = now_utc()
        for c, v in zip(part, vectors):
            c.embedding, c.model_id, c.embedded_at = [float(x) for x in v], model.id, ts
        done += len(part)
        session.flush()
    if model is not None and not model.active:
        model.active = True
    _ensure_vector_index(session, model)
    return {"embedded": done, "model": model.name if model else None}


def _has_vector(session: Session) -> bool:
    if session.get_bind().dialect.name != "postgresql":
        return False
    return session.execute(text("SELECT 1 FROM pg_extension WHERE extname = 'vector'")).first() is not None


def _ensure_vector_index(session: Session, model: EmbeddingModel | None) -> None:
    """PostgreSQL with pgvector: an HNSW index per embedding model over the cast JSON vector. Best effort."""
    if model is None or not _has_vector(session):
        return
    try:
        with session.begin_nested():
            session.execute(text(
                f"CREATE INDEX IF NOT EXISTS ix_ai_chunk_hnsw_{int(model.id)} ON ai.ai_chunk USING hnsw "
                f"(((embedding::text)::vector({int(model.dims)})) vector_cosine_ops) WHERE model_id = {int(model.id)}"))
    except Exception:                       # noqa: BLE001 - search still works with an exact scan
        pass


def _terms(s: str) -> list[str]:
    return [w for w in _WORD.findall(s.lower()) if w not in STOP and len(w) > 1]


def _keyword_ranked(session: Session, question: str, limit: int) -> list[int]:
    if session.get_bind().dialect.name == "postgresql":
        rows = session.execute(text(
            "SELECT c.id FROM ai.ai_chunk c JOIN ai.ai_document d ON d.id = c.document_id "
            "WHERE d.deleted_at IS NULL AND c.tsv @@ websearch_to_tsquery('simple', :q) "
            "ORDER BY ts_rank(c.tsv, websearch_to_tsquery('simple', :q)) DESC, c.id LIMIT :n"),
            {"q": " OR ".join(_terms(question)) or question, "n": limit}).all()
        return [r[0] for r in rows]
    terms = _terms(question)
    if not terms:
        return []
    rows = session.execute(select(AiChunk.id, AiChunk.heading, AiChunk.text)
                           .join(AiDocument, AiDocument.id == AiChunk.document_id)
                           .where(AiDocument.deleted_at.is_(None))).all()
    docs = [(cid, _terms(f"{h or ''} {h or ''} {t}")) for cid, h, t in rows]
    n = len(docs) or 1
    df = {w: sum(1 for _, ws in docs if w in ws) for w in set(terms)}
    scored = []
    for cid, ws in docs:
        if not ws:
            continue
        score = sum((ws.count(w) / (ws.count(w) + 1.2)) * math.log(1 + n / (df[w] or 1)) for w in terms if w in ws)
        if score > 0:
            scored.append((score, cid))
    return [cid for _, cid in sorted(scored, key=lambda x: (-x[0], x[1]))[:limit]]


def _vector_ranked(session: Session, qvec: list[float], model: EmbeddingModel, limit: int) -> list[int]:
    if _has_vector(session):
        literal = "[" + ",".join(f"{x:.7g}" for x in qvec) + "]"
        dims = int(model.dims)               # an integer from our own table: the only text put into the SQL
        rows = session.execute(text(
            f"SELECT c.id FROM ai.ai_chunk c JOIN ai.ai_document d ON d.id = c.document_id "  # nosec B608 - int dims only
            f"WHERE d.deleted_at IS NULL AND c.model_id = :m "
            f"ORDER BY ((c.embedding::text)::vector({dims})) <=> CAST(:v AS vector({dims})) "
            f"LIMIT :n"), {"m": model.id, "v": literal, "n": limit}).all()
        return [r[0] for r in rows]
    qn = math.sqrt(sum(x * x for x in qvec)) or 1.0
    scored = []
    for cid, emb in session.execute(select(AiChunk.id, AiChunk.embedding)
                                    .join(AiDocument, AiDocument.id == AiChunk.document_id)
                                    .where(AiDocument.deleted_at.is_(None), AiChunk.model_id == model.id)):
        if not emb:
            continue
        en = math.sqrt(sum(x * x for x in emb)) or 1.0
        scored.append((sum(a * b for a, b in zip(qvec, emb)) / (qn * en), cid))
    return [cid for _, cid in sorted(scored, key=lambda x: (-x[0], x[1]))[:limit]]


@dataclass(frozen=True)
class Hit:
    chunk_id: int
    title: str
    heading: str | None
    text: str
    score: float


def search(session: Session, question: str, k: int = 6, embedder=None) -> list[Hit]:
    lists = [_keyword_ranked(session, question, 50)]
    model = _active_model(session)
    if embedder is not None and model is not None and model.name == embedder.model:
        try:
            lists.append(_vector_ranked(session, embedder.embed([question])[0], model, 50))
        except Exception:                   # noqa: BLE001 - the local model is down: keyword ranking alone
            pass
    fused: dict[int, float] = {}
    for ranked in lists:
        for rank, cid in enumerate(ranked):
            fused[cid] = fused.get(cid, 0.0) + 1.0 / (RRF_K + rank + 1)
    top = sorted(fused.items(), key=lambda x: (-x[1], x[0]))[:k]
    if not top:
        return []
    rows = {c.id: (c, d) for c, d in session.execute(
        select(AiChunk, AiDocument).join(AiDocument, AiDocument.id == AiChunk.document_id)
        .where(AiChunk.id.in_([cid for cid, _ in top])))}
    return [Hit(cid, rows[cid][1].title, rows[cid][0].heading, rows[cid][0].text, round(score, 5))
            for cid, score in top if cid in rows]


class PolicySearch:
    """The passages that match the question; whole files when the index is empty (not built yet)."""

    def __init__(self, folder: Path, k: int = 6, embedder=None) -> None:
        self.folder, self.k, self.embedder = folder, k, embedder

    def snippets(self, session: Session, question: str, today: date) -> list[Snippet]:
        indexed = session.scalar(select(AiChunk.id).limit(1)) is not None
        if not indexed:
            return PolicyFiles(self.folder).snippets(session, question, today)
        return [Snippet(h.title + (f" > {h.heading}" if h.heading else ""), h.text)
                for h in search(session, question, self.k, self.embedder)]
