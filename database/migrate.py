"""Programmatic migration entry point (used by main.py and tests)."""

from __future__ import annotations

from alembic import command
from alembic.config import Config
from sqlalchemy import Engine

from core.paths import PROJECT_ROOT


def _alembic_config() -> Config:
    cfg = Config(str(PROJECT_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(PROJECT_ROOT / "database" / "migrations"))
    return cfg


def upgrade_to_head(engine: Engine) -> None:
    cfg = _alembic_config()
    if engine.dialect.name != "sqlite":
        with engine.begin() as connection:
            cfg.attributes["connection"] = connection
            command.upgrade(cfg, "head")
        return

    # SQLite batch migrations rebuild a table (copy, DROP the original, rename the copy). With foreign keys ON, the DROP
    # of a table that other rows reference fails ("FOREIGN KEY constraint failed") - this never shows on an empty test
    # database, only on a real one. As the SQLite manual prescribes for table rebuilds: switch foreign keys off (only
    # possible outside a transaction), migrate, verify every reference with foreign_key_check before committing, and
    # switch them back on before the connection returns to the pool.
    # Python's sqlite3 driver does not put DDL (CREATE / ALTER / DROP) inside its implicit transaction, so a failed
    # migration used to leave the earlier steps committed while alembic_version stayed behind (seen on the server:
    # 0021's table existed at revision 0020). Driver autocommit + an explicit BEGIN makes the whole upgrade one
    # transaction: on any error everything, DDL included, is rolled back.
    with engine.connect() as connection:
        dbapi = connection.connection.driver_connection
        previous_isolation = dbapi.isolation_level
        connection.exec_driver_sql("PRAGMA foreign_keys=OFF")
        connection.commit()
        dbapi.isolation_level = None
        try:
            with connection.begin():
                connection.exec_driver_sql("BEGIN")
                cfg.attributes["connection"] = connection
                command.upgrade(cfg, "head")
                broken = connection.exec_driver_sql("PRAGMA foreign_key_check").fetchall()
                if broken:
                    raise RuntimeError(
                        f"migration would leave {len(broken)} broken foreign key reference(s); nothing was changed"
                    )
        finally:
            if dbapi.in_transaction:
                dbapi.rollback()
            dbapi.isolation_level = previous_isolation
            connection.exec_driver_sql("PRAGMA foreign_keys=ON")
            connection.commit()


def head_revision() -> str | None:
    from alembic.script import ScriptDirectory

    return ScriptDirectory.from_config(_alembic_config()).get_current_head()
