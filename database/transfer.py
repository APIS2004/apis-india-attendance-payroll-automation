"""Moving the database between SQLite and PostgreSQL without losing a row (docs/architecture/DATABASE_BLUEPRINT.md 17.2-17.5).

* ``profile_sqlite`` reads a SQLite file (read-only) and lists every value PostgreSQL would reject: wrong types, strings
  longer than the column, NUL characters, missing required values, broken references, duplicates of a unique key.
  Findings name the table, column and SQLite rowid, never the values.
* ``copy_database`` copies every table of the models, in foreign-key order, keeping primary keys, then resets the
  PostgreSQL sequences. Rows the profile rejected can be set aside (quarantined) instead of stopping the copy.
* ``verify_copy`` compares every table: row count and a checksum over every value. The checksum does not depend on row
  order, so SQLite's and PostgreSQL's different sorting of text cannot cause a false mismatch.

Both directions use the same functions: SQLite -> PostgreSQL for the cutover, PostgreSQL -> a NEW SQLite file for the
rollback. The source is only read. The target must be at the same migration revision as the source.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Callable, Iterable

from sqlalchemy import (Boolean, Date, DateTime, Engine, Float, Integer, Numeric, String, Table, Text, bindparam,
                        create_engine, event, insert, select, text)
from sqlalchemy.engine import Connection

from database.connection import LOGICAL_SCHEMAS

BATCH = 2000
SAMPLE = 5


class TransferError(RuntimeError):
    """The copy or the check cannot go on; nothing is reported as done."""


def model_tables() -> list[Table]:
    """Every application table, parents before children (foreign-key order)."""
    from database.models import Base

    return list(Base.metadata.sorted_tables)


# ----------------------------------------------------------------------------- engines
def sqlite_engine(path: Path, *, read_only: bool) -> Engine:
    """An engine on a SQLite file with the schemas flattened. Read-only opens the file with SQLite's own ``mode=ro``."""
    path = Path(path)
    if read_only:
        if not path.is_file():
            raise TransferError(f"SQLite file not found: {path}")
        uri = f"file:{path.as_posix()}?mode=ro"
        eng = create_engine("sqlite+pysqlite://", creator=lambda: sqlite3.connect(uri, uri=True, check_same_thread=False))
    else:
        eng = create_engine(f"sqlite+pysqlite:///{path.as_posix()}")

        @event.listens_for(eng, "connect")
        def _fk(dbapi_conn, _rec):  # pragma: no cover - trivial
            dbapi_conn.execute("PRAGMA foreign_keys=ON")

    return eng.execution_options(schema_translate_map={s: None for s in LOGICAL_SCHEMAS})


def revision(conn: Connection) -> str | None:
    try:
        return conn.execute(text("SELECT version_num FROM alembic_version")).scalar()
    except Exception:
        conn.rollback()
        return None


# ----------------------------------------------------------------------------- profile
@dataclass
class Finding:
    table: str
    column: str
    kind: str            # TYPE | LENGTH | NUL | NOT_NULL | ORPHAN | DUPLICATE | CODE_FORMAT
    severity: str        # ERROR (PostgreSQL would reject the row) | WARN (copied as is, worth fixing)
    count: int = 0
    rowids: list[int] = field(default_factory=list)                  # a sample, for the report
    all_rowids: set[int] = field(default_factory=set, repr=False)    # every affected row, for a quarantine

    def as_dict(self) -> dict:
        return {"table": self.table, "column": self.column, "kind": self.kind, "severity": self.severity,
                "count": self.count, "sample_rowids": self.rowids[:SAMPLE]}


@dataclass
class ProfileReport:
    revision: str | None
    tables: dict[str, int]
    findings: list[Finding]

    @property
    def errors(self) -> list[Finding]:
        return [f for f in self.findings if f.severity == "ERROR"]

    def bad_rows(self) -> dict[str, set[int]]:
        """table -> SQLite rowids with at least one ERROR (what a quarantine would set aside)."""
        out: dict[str, set[int]] = defaultdict(set)
        for f in self.errors:
            out[f.table].update(f.all_rowids)
        return dict(out)

    def as_dict(self) -> dict:
        return {"revision": self.revision, "tables": self.tables, "errors": len(self.errors),
                "warnings": len(self.findings) - len(self.errors), "findings": [f.as_dict() for f in self.findings]}


CODE_COLUMNS = {"code", "employee_code"}


def _value_problem(col, value) -> str | None:
    """Why PostgreSQL would reject this stored SQLite value for the column, or None."""
    t = col.type
    if value is None:
        return None if col.nullable or col.primary_key and isinstance(t, Integer) else "NOT_NULL"
    if isinstance(t, Boolean):
        return None if value in (0, 1) else "TYPE"
    if isinstance(t, (Integer,)):
        return None if isinstance(value, int) else "TYPE"
    if isinstance(t, (Float, Numeric)):
        if isinstance(value, (int, float)):
            return None
        try:
            Decimal(str(value))
            return None
        except InvalidOperation:
            return "TYPE"
    if isinstance(t, DateTime):
        if not isinstance(value, str):
            return "TYPE"
        try:
            datetime.fromisoformat(value)
            return None
        except ValueError:
            return "TYPE"
    if isinstance(t, Date):
        if not isinstance(value, str) or len(value) != 10:
            return "TYPE"
        try:
            date.fromisoformat(value)
            return None
        except ValueError:
            return "TYPE"
    if isinstance(t, String):          # Text is a String
        if not isinstance(value, str):
            return "TYPE"
        if "\x00" in value:
            return "NUL"
        length = getattr(t, "length", None)
        if length and not isinstance(t, Text) and len(value) > length:
            return "LENGTH"
    return None


def profile_sqlite(path: Path) -> ProfileReport:
    """Read a SQLite file (read-only) and list what would stop or change a copy into PostgreSQL."""
    path = Path(path)
    if not path.is_file():
        raise TransferError(f"SQLite file not found: {path}")
    raw = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True)
    try:
        rev = None
        try:
            rev = raw.execute("SELECT version_num FROM alembic_version").fetchone()[0]
        except sqlite3.DatabaseError:
            pass
        present = {r[0] for r in raw.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        findings: dict[tuple[str, str, str], Finding] = {}

        def add(table: str, column: str, kind: str, rowid: int, severity: str = "ERROR") -> None:
            f = findings.get((table, column, kind))
            if f is None:
                f = findings[(table, column, kind)] = Finding(table, column, kind, severity)
            f.count += 1
            f.all_rowids.add(rowid)
            if len(f.rowids) < SAMPLE:
                f.rowids.append(rowid)

        counts: dict[str, int] = {}
        for table in model_tables():
            name = table.name
            if name not in present:
                raise TransferError(f"table {name} is missing from the SQLite file (run its migrations first)")
            cols = list(table.columns)
            counts[name] = raw.execute(f'SELECT COUNT(*) FROM "{name}"').fetchone()[0]  # nosec B608 - names from model metadata, ids are ints
            sql = f'SELECT rowid, {", ".join(chr(34) + c.name + chr(34) for c in cols)} FROM "{name}"'  # nosec B608 - names from model metadata, ids are ints
            for row in raw.execute(sql):
                rowid = row[0]
                for col, value in zip(cols, row[1:]):
                    problem = _value_problem(col, value)
                    if problem:
                        add(name, col.name, problem, rowid)
                    elif col.name in CODE_COLUMNS and isinstance(value, str) and value != value.strip().upper():
                        add(name, col.name, "CODE_FORMAT", rowid, "WARN")
            # references PostgreSQL will enforce
            for fk in table.foreign_keys:
                parent, pcol, ccol = fk.column.table.name, fk.column.name, fk.parent.name
                q = (f'SELECT c.rowid FROM "{name}" c WHERE c."{ccol}" IS NOT NULL AND NOT EXISTS '  # nosec B608 - names from model metadata, ids are ints
                     f'(SELECT 1 FROM "{parent}" p WHERE p."{pcol}" = c."{ccol}")')
                for (rowid,) in raw.execute(q):
                    add(name, ccol, "ORPHAN", rowid)
            # unique keys PostgreSQL will enforce (primary key, unique constraints, unique columns)
            keys: list[tuple[str, ...]] = [tuple(c.name for c in table.primary_key.columns)]
            for cons in table.constraints:
                if cons.__class__.__name__ == "UniqueConstraint":
                    keys.append(tuple(c.name for c in cons.columns))
            keys += [(c.name,) for c in cols if c.unique]
            for key in {k for k in keys if k}:
                cols_sql = ", ".join(f'"{k}"' for k in key)
                q = (f'SELECT t.rowid FROM "{name}" t JOIN (SELECT {cols_sql} FROM "{name}" GROUP BY {cols_sql} '  # nosec B608 - names from model metadata, ids are ints
                     f'HAVING COUNT(*) > 1) d ON ' + " AND ".join(f't."{k}" IS d."{k}"' for k in key))
                for (rowid,) in raw.execute(q):
                    add(name, "+".join(key), "DUPLICATE", rowid)
    finally:
        raw.close()
    order = {"ERROR": 0, "WARN": 1}
    return ProfileReport(rev, counts, sorted(findings.values(), key=lambda f: (order[f.severity], f.table, f.column)))


# ----------------------------------------------------------------------------- values
def _to_target(value, column, target_dialect: str):
    if isinstance(value, datetime):
        aware = value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)
        # SQLite stores date-times without a zone; this application always writes UTC there.
        return aware if target_dialect == "postgresql" else aware.replace(tzinfo=None)
    return value


def _canonical(value) -> object:
    if value is None or isinstance(value, (bool, int, str)):
        return value
    if isinstance(value, float):
        return repr(value)
    if isinstance(value, Decimal):
        return format(value.normalize(), "f") if value == value else "NaN"
    if isinstance(value, datetime):
        aware = value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)
        return aware.isoformat()
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, (bytes, bytearray)):
        return bytes(value).hex()
    if isinstance(value, (dict, list)):          # JSON columns: PostgreSQL jsonb reorders keys
        return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"), default=str)
    return str(value)


def _row_digest(row: Iterable) -> bytes:
    line = json.dumps([_canonical(v) for v in row], ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(line.encode("utf-8")).digest()


def _without(stmt, rowids: set[int] | None):
    """Leave SQLite rows out by rowid, in SQL, so their (possibly invalid) values are never parsed."""
    if not rowids:
        return stmt
    return stmt.where(text(f"rowid NOT IN ({', '.join(str(int(i)) for i in sorted(rowids))})"))


def _stream(conn: Connection, stmt):
    """Rows in batches (a server-side cursor on PostgreSQL), so a big table never sits in memory at once."""
    if conn.dialect.name == "postgresql":
        return conn.execution_options(stream_results=True, yield_per=BATCH).execute(stmt)
    return conn.execute(stmt)


# ----------------------------------------------------------------------------- checksums
@dataclass
class TableCheck:
    table: str
    rows: int
    checksum: str


def table_checksums(conn: Connection, skip: dict[str, set[int]] | None = None) -> dict[str, TableCheck]:
    """Row count and an order-independent checksum of every model table. ``skip`` leaves out SQLite rowids (quarantine)."""
    out: dict[str, TableCheck] = {}
    for table in model_tables():
        stmt = _without(select(*table.columns), (skip or {}).get(table.name))
        digests = [_row_digest(tuple(row)) for row in _stream(conn, stmt)]
        digests.sort()
        h = hashlib.sha256()
        for dgt in digests:
            h.update(dgt)
        out[table.name] = TableCheck(table.name, len(digests), h.hexdigest())
    return out


@dataclass
class VerifyReport:
    tables: dict[str, tuple[TableCheck, TableCheck]]

    @property
    def mismatches(self) -> list[str]:
        return [name for name, (a, b) in self.tables.items() if a.rows != b.rows or a.checksum != b.checksum]

    @property
    def ok(self) -> bool:
        return not self.mismatches

    def as_dict(self) -> dict:
        return {"ok": self.ok, "mismatches": self.mismatches,
                "tables": {n: {"source_rows": a.rows, "target_rows": b.rows, "same": a.rows == b.rows and a.checksum == b.checksum}
                           for n, (a, b) in self.tables.items()}}


def verify_copy(source: Engine, target: Engine, skip: dict[str, set[int]] | None = None) -> VerifyReport:
    with source.connect() as s, target.connect() as t:
        a = table_checksums(s, skip)
        b = table_checksums(t)
    return VerifyReport({n: (a[n], b[n]) for n in a})


# ----------------------------------------------------------------------------- copy
def _identity_always(conn: Connection, table: Table) -> set[str]:
    rows = conn.execute(text(
        "SELECT column_name FROM information_schema.columns WHERE table_schema = :s AND table_name = :t "
        "AND is_identity = 'YES' AND identity_generation = 'ALWAYS'"), {"s": table.schema, "t": table.name})
    return {r[0] for r in rows}


def _insert_stmt(conn: Connection, table: Table):
    if conn.dialect.name == "postgresql" and _identity_always(conn, table):
        cols = [c.name for c in table.columns]
        sql = (f'INSERT INTO "{table.schema}"."{table.name}" ({", ".join(chr(34) + c + chr(34) for c in cols)}) '  # nosec B608 - names from model metadata, ids are ints
               f'OVERRIDING SYSTEM VALUE VALUES ({", ".join(":" + c for c in cols)})')
        return text(sql).bindparams(*[bindparam(c.name, type_=c.type) for c in table.columns])
    return insert(table)


def _reset_sequences(conn: Connection) -> None:
    for table in model_tables():
        for col in table.primary_key.columns:
            seq = conn.execute(text("SELECT pg_get_serial_sequence(:t, :c)"),
                               {"t": f'"{table.schema}"."{table.name}"', "c": col.name}).scalar()
            if seq:
                conn.execute(text(f'SELECT setval(:seq, COALESCE((SELECT MAX("{col.name}") FROM '  # nosec B608 - names from model metadata, ids are ints
                                  f'"{table.schema}"."{table.name}"), 0) + 1, false)'), {"seq": seq})


def _clear_target(conn: Connection) -> None:
    tables = model_tables()
    if conn.dialect.name == "postgresql":
        names = ", ".join(f'"{t.schema}"."{t.name}"' for t in tables)
        conn.execute(text(f"TRUNCATE {names} RESTART IDENTITY CASCADE"))
    else:
        for t in reversed(tables):
            conn.execute(t.delete())


@dataclass
class CopyReport:
    revision: str
    copied: dict[str, int]
    quarantined: dict[str, int]
    verify: VerifyReport

    def as_dict(self) -> dict:
        return {"revision": self.revision, "copied": self.copied, "quarantined": self.quarantined,
                "verify": self.verify.as_dict()}


def copy_database(source: Engine, target: Engine, *, quarantine: dict[str, set[int]] | None = None,
                  quarantine_sink: Callable[[str, int, dict], None] | None = None,
                  progress: Callable[[str, int], None] | None = None) -> CopyReport:
    """Copy every model table from ``source`` into ``target`` (emptied first), then verify. Raises on any mismatch.

    ``quarantine`` (SQLite source only): table -> rowids to set aside; each set-aside row goes to ``quarantine_sink``.
    """
    if quarantine and source.dialect.name != "sqlite":
        raise TransferError("quarantine applies to a SQLite source only")
    with source.connect() as s:
        src_rev = revision(s)
    with target.connect() as t:
        tgt_rev = revision(t)
    if not src_rev or src_rev != tgt_rev:
        raise TransferError(f"source is at revision {src_rev}, target at {tgt_rev}: migrate both to the same revision first")

    copied: dict[str, int] = {}
    set_aside: dict[str, int] = {}
    target_dialect = target.dialect.name
    with source.connect() as s, target.begin() as t:
        if source.dialect.name == "sqlite":
            s.exec_driver_sql("BEGIN")          # one read snapshot for every table
        _clear_target(t)
        for table in model_tables():
            skip_ids = (quarantine or {}).get(table.name) or set()
            names = [c.name for c in table.columns]
            q = 0
            if skip_ids:                       # set aside: read raw (unparsed) so the sink gets exactly what is stored
                cols = ", ".join(f'"{c}"' for c in names)
                ids = ", ".join(str(int(i)) for i in sorted(skip_ids))
                for row in s.exec_driver_sql(f'SELECT rowid, {cols} FROM "{table.name}" WHERE rowid IN ({ids})'):  # nosec B608 - names from model metadata, ids are ints
                    q += 1
                    if quarantine_sink:
                        quarantine_sink(table.name, row[0], {k: _canonical(v) for k, v in zip(names, row[1:])})
            stmt = _without(select(*table.columns), skip_ids)
            ins = _insert_stmt(t, table)
            n = 0
            batch: list[dict] = []
            for row in _stream(s, stmt):
                values = tuple(row)
                batch.append({k: _to_target(v, c, target_dialect) for k, v, c in zip(names, values, table.columns)})
                if len(batch) >= BATCH:
                    t.execute(ins, batch)
                    n += len(batch)
                    batch = []
            if batch:
                t.execute(ins, batch)
                n += len(batch)
            copied[table.name] = n
            if q:
                set_aside[table.name] = q
            if progress:
                progress(table.name, n)
        if target_dialect == "postgresql":
            _reset_sequences(t)
    report = verify_copy(source, target, quarantine)
    if not report.ok:
        raise TransferError(f"copy finished but {len(report.mismatches)} table(s) differ: {', '.join(report.mismatches)}")
    return CopyReport(src_rev, copied, set_aside, report)


def quarantine_writer(path: Path) -> Callable[[str, int, dict], None]:
    """Append set-aside rows to a JSON-lines file (kept on the server only: it holds personal data)."""
    path.parent.mkdir(parents=True, exist_ok=True)

    def sink(table: str, rowid: int, values: dict) -> None:
        with path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps({"table": table, "rowid": rowid, "values": values}, ensure_ascii=False) + "\n")

    return sink


__all__ = ["TransferError", "ProfileReport", "Finding", "CopyReport", "VerifyReport", "profile_sqlite", "copy_database",
           "verify_copy", "table_checksums", "sqlite_engine", "quarantine_writer", "model_tables"]
