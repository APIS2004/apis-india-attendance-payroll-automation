"""query_data: the HR Assistant answers data questions with a read-only SQL SELECT, so counts, totals and lists are
computed exactly by the database instead of being estimated by the model from pages of JSON.

Safety, in layers:
  * the connection is opened read-only by SQLite itself (URI mode=ro): no write can happen whatever the SQL says;
  * a SQLite authorizer checks EVERY table and column the statement touches against the signed-in user's permissions
    (payroll only with VIEW_PAYROLL, users / audit only with ADMIN_USERS; ai/catalog.py) and a column deny list (password
    hashes, bank account, PAN, IFSC, UAN, PF / ESI numbers, email bodies, file paths); anything else - PRAGMA, ATTACH, functions that
    write - is refused;
  * one statement, SELECT / WITH only; at most MAX_ROWS rows and a few seconds of work.
On PostgreSQL the same rules hold through different means (run_postgres): a READ ONLY transaction with a statement
timeout; the plan (EXPLAIN VERBOSE) lists every table and column the statement reads, which are checked against the same
permission map and deny list; functions that read files or run other SQL are refused. From Phase 3 the query also runs
as a read-only database role under row-level security (docs/architecture/DATABASE_BLUEPRINT.md 9.2).
"""

from __future__ import annotations

import re
import sqlite3
import time
from pathlib import Path

# What may be read is defined once, from the models, in ai/catalog.py (tables per permission, protected columns).
from ai.catalog import DENY_COLUMNS, POSTGRES_HEADER, SQLITE_HEADER, TABLES  # noqa: F401

MAX_ROWS = 200
MAX_CHARS = 4000
TIME_LIMIT_S = 4.0
READONLY_ROLE = "apis_readonly"      # PostgreSQL: created by the install script, granted in migration 0033


class QueryError(ValueError):
    """Told to the model (it can correct its SQL), never raised to the browser."""


def _authorizer(permissions: frozenset[str]):
    allowed = {t for t, perm in TABLES.items() if perm is None or perm in permissions}

    def check(action, arg1, arg2, dbname, source):
        if action == sqlite3.SQLITE_SELECT:
            return sqlite3.SQLITE_OK
        if action == sqlite3.SQLITE_READ:
            table, column = (arg1 or "").lower(), (arg2 or "").lower()
            if table not in allowed or column in DENY_COLUMNS:
                return sqlite3.SQLITE_DENY
            return sqlite3.SQLITE_OK
        if action in (sqlite3.SQLITE_FUNCTION, getattr(sqlite3, "SQLITE_RECURSIVE", 33)):
            return sqlite3.SQLITE_OK                       # functions (read-only in SQLite) and WITH RECURSIVE
        return sqlite3.SQLITE_DENY                         # PRAGMA, ATTACH, writes, temp tables, anything else

    return check


def _cell(v) -> str:
    if v is None:
        return ""
    s = str(v).replace("\t", " ").replace("\n", " ")
    return s if len(s) <= 120 else s[:120] + "..."


def run(db_path: Path, sql: str, permissions: frozenset[str]) -> str:
    """The rows as tab-separated text (header first), or a QueryError the model can act on."""
    text = (sql or "").strip().rstrip(";").strip()
    if not re.match(r"(?is)^(select|with)\b", text):
        raise QueryError("Only one SELECT (or WITH ... SELECT) statement is allowed.")
    if ";" in text:
        raise QueryError("Only one statement is allowed.")
    conn = sqlite3.connect(f"file:{Path(db_path).as_posix()}?mode=ro", uri=True, timeout=5)
    try:
        deadline = time.monotonic() + TIME_LIMIT_S
        conn.set_progress_handler(lambda: 1 if time.monotonic() > deadline else 0, 20000)
        conn.set_authorizer(_authorizer(permissions))
        try:
            cur = conn.execute(text)
            rows = cur.fetchmany(MAX_ROWS + 1)
        except sqlite3.DatabaseError as exc:
            msg = str(exc)
            if "not authorized" in msg or "prohibited" in msg:
                raise QueryError("Not allowed: the query touches a table or column this user may not read "
                                 "(or a protected column such as bank account / PAN). Leave it out.") from None
            if "interrupted" in msg:
                raise QueryError(f"The query took longer than {TIME_LIMIT_S:.0f} s: filter by date or code.") from None
            raise QueryError(f"SQL error: {msg}") from None
        cols = [d[0] for d in cur.description or []]
    finally:
        conn.close()
    more = len(rows) > MAX_ROWS
    rows = rows[:MAX_ROWS]
    lines = ["\t".join(cols)] + ["\t".join(_cell(v) for v in r) for r in rows]
    out = "\n".join(lines)
    note = ""
    if more:
        note = f"\n[more than {MAX_ROWS} rows: use COUNT / GROUP BY or a narrower filter]"
    if len(out) > MAX_CHARS:
        out = out[:MAX_CHARS]
        note += "\n[cut: select fewer columns or aggregate]"
    return f"{len(rows)} row(s)\n{out}{note}" if rows else "0 rows"


QUERY_TOOL = {"type": "function", "function": {
    "name": "query_data",
    "description": "Run ONE read-only SQL SELECT on the HR database and get exact rows back. Best for counts, "
                   "totals, lists and comparisons. Use the schema in the instructions; aggregate with COUNT/SUM/GROUP BY "
                   "instead of fetching many rows.",
    "parameters": {"type": "object", "properties": {
        "sql": {"type": "string", "description": "a single SELECT statement"}},
        "required": ["sql"]}}}


# ----------------------------------------------------------------------------- PostgreSQL
# Functions that read server files, run other SQL or change settings: refused whatever the plan says.
_BLOCKED = re.compile(r"(?i)\b(pg_\w+|lo_\w+|dblink\w*|current_setting|set_config|query_to_xml\w*|table_to_xml\w*|"
                      r"cursor_to_xml\w*|schema_to_xml\w*|database_to_xml\w*|ts_stat|copy|pg_catalog|"
                      r"information_schema)\b")


def schema_text(backend: str, permissions: frozenset[str] = frozenset()) -> str:
    """The table index the model sees (generated from the models; columns on demand via describe_tables)."""
    from ai import catalog
    return catalog.index_text(backend, permissions)


def _plan_relations(node: dict, out: set[tuple[str, str]]) -> None:
    if "Relation Name" in node:
        out.add((node.get("Schema", ""), node["Relation Name"]))
    for child in node.get("Plans", []) or []:
        _plan_relations(child, out)


# Plan fields that hold names, not expressions (a denied word in an index name must not count).
_PLAN_NAME_KEYS = {"Node Type", "Relation Name", "Schema", "Alias", "Index Name", "CTE Name", "Subplan Name",
                   "Parent Relationship", "Join Type", "Strategy", "Partial Mode", "Scan Direction", "Operation"}


def _plan_expressions(node, out: list[str]) -> None:
    """Every expression string in the plan (Output, Filter, Sort Key, conditions ...)."""
    if isinstance(node, dict):
        for k, v in node.items():
            if k not in _PLAN_NAME_KEYS:
                _plan_expressions(v, out)
    elif isinstance(node, list):
        for v in node:
            _plan_expressions(v, out)
    elif isinstance(node, str):
        out.append(node)


def _denied_column(plan) -> bool:
    # VERBOSE writes "t.col" when the query has several tables but a bare "col" when it has one: match the word.
    exprs: list[str] = []
    _plan_expressions(plan, exprs)
    return any(re.search(rf"(?<![\w$]){re.escape(c)}(?![\w$])", e) for e in exprs for c in DENY_COLUMNS)


def run_postgres(engine, sql: str, permissions: frozenset[str]) -> str:
    """Same contract as run(), on the PostgreSQL profile."""
    import json as _json

    from sqlalchemy import text as _text

    from database.connection import DOMAIN_SCHEMAS

    q = (sql or "").strip().rstrip(";").strip()
    if not re.match(r"(?is)^(select|with)\b", q):
        raise QueryError("Only one SELECT (or WITH ... SELECT) statement is allowed.")
    if ";" in q:
        raise QueryError("Only one statement is allowed.")
    if _BLOCKED.search(q):
        raise QueryError("Not allowed: system functions and catalogues cannot be used. Query the HR tables only.")
    allowed = {t for t, perm in TABLES.items() if perm is None or perm in permissions}
    with engine.connect() as conn:
        with conn.begin():
            conn.exec_driver_sql("SET TRANSACTION READ ONLY")
            conn.exec_driver_sql(f"SET LOCAL statement_timeout = {int(TIME_LIMIT_S * 1000)}")
            conn.exec_driver_sql("SET LOCAL search_path TO " + ", ".join(f'"{s}"' for s in DOMAIN_SCHEMAS))
            try:
                plan = conn.execute(_text("EXPLAIN (VERBOSE, FORMAT JSON) " + q)).scalar()
            except Exception as exc:                            # syntax error, unknown table or column
                raise QueryError(f"SQL error: {str(getattr(exc, 'orig', exc)).splitlines()[0]}") from None
            plan = plan if isinstance(plan, list) else _json.loads(plan)
            rels: set[tuple[str, str]] = set()
            _plan_relations(plan[0]["Plan"], rels)
            bad_table = any(schema not in DOMAIN_SCHEMAS or name not in allowed for schema, name in rels)
            bad_column = _denied_column(plan)
            if bad_table or bad_column:
                raise QueryError("Not allowed: the query touches a table or column this user may not read "
                                 "(or a protected column such as bank account / PAN). Leave it out.")
            if conn.execute(_text("SELECT pg_has_role(current_user, oid, 'MEMBER') FROM pg_roles WHERE rolname = :r"),
                            {"r": READONLY_ROLE}).scalar():
                # second wall (migration 0033): column grants without the protected columns, and row-level security
                # on payroll / access tables keyed on this user's permissions
                conn.execute(_text("SELECT set_config('app.permissions', :p, true)"), {"p": ",".join(sorted(permissions))})
                conn.exec_driver_sql(f"SET LOCAL ROLE {READONLY_ROLE}")
            try:
                result = conn.execute(_text(q))
                rows = result.fetchmany(MAX_ROWS + 1)
                cols = list(result.keys())
            except Exception as exc:
                msg = str(getattr(exc, "orig", exc)).splitlines()[0]
                if "statement timeout" in msg:
                    raise QueryError(f"The query took longer than {TIME_LIMIT_S:.0f} s: filter by date or code.") from None
                raise QueryError(f"SQL error: {msg}") from None
    more = len(rows) > MAX_ROWS
    rows = rows[:MAX_ROWS]
    out = "\n".join(["\t".join(cols)] + ["\t".join(_cell(v) for v in r) for r in rows])
    note = f"\n[more than {MAX_ROWS} rows: use COUNT / GROUP BY or a narrower filter]" if more else ""
    if len(out) > MAX_CHARS:
        out = out[:MAX_CHARS]
        note += "\n[cut: select fewer columns or aggregate]"
    return f"{len(rows)} row(s)\n{out}{note}" if rows else "0 rows"


def runner(settings, engine, permissions: frozenset[str]):
    """The query_data function for the active database, or None when it cannot be offered."""
    if settings.database.backend == "sqlite" and settings.database.path:
        path = settings.database.path
        return lambda sql: run(path, sql, permissions)
    if settings.database.backend == "postgresql" and engine is not None:
        return lambda sql: run_postgres(engine, sql, permissions)
    return None


def describer(settings, engine, permissions: frozenset[str]):
    """describe_tables for the active database: columns from the models, allowed values of status-like columns read
    live through the same guarded query path as query_data."""
    from ai import catalog
    run_sql = runner(settings, engine, permissions)

    def distinct(table: str, column: str) -> list[str]:
        if run_sql is None:
            return []
        # table and column come from the SQLAlchemy models (ai/catalog.describe), never from the model's text; the
        # statement still goes through every query_data guard (read-only, permission and column checks)
        sql = f'SELECT DISTINCT "{column}" FROM "{table}" WHERE "{column}" IS NOT NULL ORDER BY 1 LIMIT 16'  # nosec B608
        try:
            out = run_sql(sql)
        except QueryError:
            return []
        lines = out.splitlines()[2:]                     # "N row(s)", header, values
        return lines if 0 < len(lines) <= 15 else []

    return lambda names: catalog.describe(names, permissions, distinct)
