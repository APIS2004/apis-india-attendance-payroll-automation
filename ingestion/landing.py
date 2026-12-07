"""Landing: every sync run and uploaded file is an ingest batch; every row it brought is stored once per distinct version.

    with landing.batch(session, "POCKET_EMPLOYEES", actor) as b:        # opens ingest_batch, closes it OK / FAILED
        b.land((rec.code, rec_dict) for rec in records)                   # (natural key, payload) pairs
        b.file(name, data)                                                # optional: the uploaded file's hash

A row that comes back unchanged only moves `last_seen_at` / `seen_count`; a changed row adds a version; nothing is
ever rewritten (blueprint 5: raw is never edited). Landing runs in a SAVEPOINT inside the caller's transaction: if it
fails, the business change still goes ahead, the batch is marked FAILED and the error is logged - landing never stops a
sync or an upload. Re-running the same batch twice gives the same raw rows (tests/integration/test_platform.py).
"""

from __future__ import annotations

import dataclasses
import hashlib
import json
import logging
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from datetime import date, datetime, time
from decimal import Decimal

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from core.timeutils import now_utc
from database.models.platform import DqIssue, IngestBatch, IngestSource, RawRecord

log = logging.getLogger("ingest")

CHUNK = 400
DOMAIN = {
    "POCKET_EMPLOYEES": "hr", "POCKET_REPORTING_LINES": "hr", "M1_ROUTING": "hr",
    "POCKET_ATTENDANCE": "attendance", "POCKET_DAY_STATUS": "attendance", "M1_FILES": "attendance",
    "M1_PERMISSION_ENTRY": "attendance",
    "POCKET_HOLIDAYS": "ref", "POCKET_LOOKUPS": "ref", "HR_HOLIDAY_PDF": "ref", "SETTINGS": "ref",
    "POCKET_SALARY": "payroll", "PAYROLL_SHEETS": "payroll",
    "BIZOM_FILES": "sales", "BIZOM_HISTORY": "sales",
}


def jsonable(value):
    """A payload safe for JSON: dataclasses become dicts, dates ISO text, Decimals text."""
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        value = dataclasses.asdict(value)
    if isinstance(value, dict):
        return {str(k): jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [jsonable(v) for v in value]
    if isinstance(value, (datetime, date, time)):
        return value.isoformat()
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, (bytes, bytearray)):
        return f"<{len(value)} bytes>"
    return value


def payload_hash(payload) -> str:
    text = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


class Batch:
    def __init__(self, session: Session, row: IngestBatch) -> None:
        self.session, self.row = session, row
        self.seen = self.new = self.unchanged = 0
        self.failed: str | None = None

    @property
    def id(self) -> int:
        return self.row.id

    def file(self, name: str, data: bytes) -> str:
        """Record an uploaded file on the batch; flags an earlier batch with the same file hash."""
        sha = hashlib.sha256(data).hexdigest()
        self.row.file_name, self.row.file_sha256, self.row.file_size = name[:300], sha, len(data)
        earlier = self.session.scalar(
            select(IngestBatch.id).where(IngestBatch.source == self.row.source, IngestBatch.file_sha256 == sha,
                                         IngestBatch.id != self.row.id, IngestBatch.status != "FAILED")
            .order_by(IngestBatch.id).limit(1))
        if earlier is not None and self.row.duplicate_of is None:
            self.row.duplicate_of = earlier
            _issue(self.session, "DUPLICATE_FILE", f"{self.row.source}:{sha[:16]}",
                   {"file": name[:200], "first_batch": earlier, "batch": self.row.id})
        return sha

    def land(self, rows: Iterable[tuple[str, object]]) -> None:
        """Store each (natural key, payload) as a raw version. Never raises: a failure marks the batch FAILED."""
        if self.failed:
            return
        try:
            with self.session.begin_nested():
                self._land(rows)
        except Exception as exc:          # noqa: BLE001 - landing must never stop the business change
            self.failed = f"{type(exc).__name__}: {str(exc)[:300]}"
            log.exception("landing failed", extra={"source": self.row.source, "batch": self.row.id})

    def _land(self, rows: Iterable[tuple[str, object]]) -> None:
        source, ts, bid = self.row.source, now_utc(), self.row.id
        items: dict[tuple[str, str], dict] = {}
        for key, payload in rows:
            body = jsonable(payload)
            k = str(key)[:300]
            items.setdefault((k, payload_hash(body)), body)
            self.seen += 1
        pairs = list(items)
        t = RawRecord.__table__
        for i in range(0, len(pairs), CHUNK):
            part = pairs[i:i + CHUNK]
            existing = self._existing(source, part)
            seen_ids = [existing[p] for p in part if p in existing]
            new_rows = [{"source": source, "natural_key": k, "payload": items[(k, h)], "payload_hash": h,
                         "first_batch_id": bid, "last_batch_id": bid, "first_seen_at": ts, "last_seen_at": ts,
                         "seen_count": 1} for (k, h) in part if (k, h) not in existing]
            if seen_ids:
                self.session.execute(update(t).where(t.c.id.in_(seen_ids))
                                     .values(last_seen_at=ts, last_batch_id=bid, seen_count=t.c.seen_count + 1))
            if new_rows:
                self.session.execute(t.insert(), new_rows)
            self.unchanged += len(seen_ids)
            self.new += len(new_rows)

    def _existing(self, source: str, part: list[tuple[str, str]]) -> dict:
        t = RawRecord.__table__
        rows = self.session.execute(select(t.c.natural_key, t.c.payload_hash, t.c.id)
                                    .where(t.c.source == source, t.c.natural_key.in_({k for k, _ in part}))).all()
        return {(k, h): i for k, h, i in rows}


def _issue(session: Session, rule: str, key: str, detail: dict) -> None:
    """Open (or touch) a data-quality issue; a closed one with the same key opens again."""
    row = session.scalar(select(DqIssue).where(DqIssue.rule == rule, DqIssue.entity_key == key))
    ts = now_utc()
    if row is None:
        session.add(DqIssue(rule=rule, entity_key=key, detail=detail, first_seen_at=ts, last_seen_at=ts))
    else:
        row.last_seen_at, row.seen_count, row.detail = ts, row.seen_count + 1, detail
        if row.status == "RESOLVED":
            row.status, row.resolved_at, row.resolved_by = "OPEN", None, None


def open_batch(session: Session, source: str, actor: str | None, *, target_ref: str | None = None) -> Batch:
    if session.get(IngestSource, source) is None:      # first batch on a fresh database: write the registry
        from ingestion import registry
        registry.sync(session)
    row = IngestBatch(source=source, status="RUNNING", started_at=now_utc(), actor=(actor or "system")[:100],
                      target_ref=target_ref)
    session.add(row)
    session.flush()
    session.info["ingest_batch_id"] = row.id
    return Batch(session, row)


def close_batch(b: Batch, status: str = "OK", detail: dict | None = None, target_ref: str | None = None) -> IngestBatch:
    row = b.row
    if b.failed:
        status = "FAILED"
        detail = {**(detail or {}), "landing_error": b.failed}
    row.status, row.finished_at = status, now_utc()
    row.rows_seen, row.rows_new, row.rows_unchanged = b.seen, b.new, b.unchanged
    row.detail = jsonable(detail) if detail else None
    if target_ref:
        row.target_ref = target_ref[:100]
    if status == "OK" and b.seen:
        prev = b.session.scalar(select(IngestBatch.rows_seen).where(
            IngestBatch.source == row.source, IngestBatch.status == "OK", IngestBatch.id < row.id,
            IngestBatch.rows_seen > 0).order_by(IngestBatch.id.desc()).limit(1))
        if prev and b.seen < prev * 0.5 and row.source.startswith("POCKET_") and not (detail or {}).get("filtered"):
            _issue(b.session, "PARTIAL_ANSWER", f"{row.source}:{row.id}",
                   {"rows": b.seen, "previous": prev, "batch": row.id})
    b.session.info.pop("ingest_batch_id", None)
    b.session.flush()
    return row


@contextmanager
def batch(session: Session, source: str, actor: str | None, *, target_ref: str | None = None) -> Iterator[Batch]:
    """Open a batch, yield it, close it OK (or FAILED if the block raised; the exception still propagates)."""
    b = open_batch(session, source, actor, target_ref=target_ref)
    try:
        yield b
    except BaseException as exc:
        b.failed = b.failed or f"{type(exc).__name__}: {str(exc)[:300]}"
        try:
            close_batch(b, "FAILED")
        except Exception:                 # noqa: BLE001 - the transaction may be unusable; keep the first error
            log.warning("could not close a failed ingest batch", extra={"source": source})
        raise
    close_batch(b, "OK")


SYNC_SOURCE = {"EMPLOYEES": "POCKET_EMPLOYEES", "ATTENDANCE": "POCKET_ATTENDANCE", "DAY_STATUS": "POCKET_DAY_STATUS",
               "HOLIDAYS": "POCKET_HOLIDAYS", "LOOKUPS": "POCKET_LOOKUPS", "REPORTING_LINES": "POCKET_REPORTING_LINES",
               "SALARY": "POCKET_SALARY"}


def land_sync(session: Session, sync_type: str, actor: str | None, rows: Iterable[tuple[str, object]] | None,
              run_id: int | None, *, status: str = "OK", detail: dict | None = None) -> None:
    """Land one Pocket HRMS sync run (rows None: the call failed, only the batch is recorded). Never raises."""
    source = SYNC_SOURCE.get(sync_type)
    if source is None:
        return
    try:
        with session.begin_nested():
            b = open_batch(session, source, actor, target_ref=f"pocket_sync_run:{run_id}" if run_id else None)
            if rows is not None:
                b.land(rows)
            close_batch(b, status, detail)
    except Exception:                     # noqa: BLE001 - landing never stops a sync
        session.info.pop("ingest_batch_id", None)
        log.exception("could not record the ingest batch", extra={"source": source})


def land_files(session: Session, source: str, actor: str | None, files: list[tuple[str, str, bytes]],
               rows: Iterable[tuple[str, object]] | None, *, target_ref: str | None = None) -> None:
    """Land an upload: one batch per file (kind, name, bytes) with its hash; the parsed rows go with the first file.
    Never raises."""
    try:
        with session.begin_nested():
            for i, (kind, name, data) in enumerate(files):
                b = open_batch(session, source, actor, target_ref=target_ref)
                b.file(name, data)
                if i == 0 and rows is not None:
                    b.land(rows)
                close_batch(b, "OK", {"kind": kind})
    except Exception:                     # noqa: BLE001 - landing never stops an upload
        session.info.pop("ingest_batch_id", None)
        log.exception("could not land the uploaded files", extra={"source": source})


def prune(session: Session) -> dict[str, int]:
    """Delete raw versions not seen for longer than their source's retention_days (decision D5). Sources without a
    retention keep everything. Returns rows deleted per source."""
    from datetime import timedelta

    from sqlalchemy import delete

    out: dict[str, int] = {}
    ts = now_utc()
    for name, days in session.execute(select(IngestSource.name, IngestSource.retention_days)
                                      .where(IngestSource.retention_days.is_not(None))):
        r = session.execute(delete(RawRecord).where(RawRecord.source == name,
                                                    RawRecord.last_seen_at < ts - timedelta(days=days)))
        if r.rowcount:
            out[name] = r.rowcount
    return out
