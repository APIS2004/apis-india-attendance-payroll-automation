"""Shared fixtures. Tests never touch the real storage/, logs/ or development database,
and never use real employee data."""

from __future__ import annotations

import os
import shutil
import uuid
from pathlib import Path

import pytest

from core.config import Settings, get_settings, load_settings
from core.paths import CONFIG_DIR

TEST_PASSWORD = "Test-Passw0rd-Only!"

# PostgreSQL mode: set APIS_TEST_PG_URL to a throwaway server's admin URL, for example
#   postgresql+psycopg://postgres:<pw>@127.0.0.1:55432/postgres
# Every test then gets its own database, cloned from a template that is migrated once. Without it, tests use SQLite.
PG_URL = os.environ.get("APIS_TEST_PG_URL", "").strip()
PG_TEMPLATE = "apis_test_template"


def pytest_configure(config):
    config.addinivalue_line("markers", "sqlite_only: needs the SQLite backend (file copies, PRAGMA, SQLite backup)")
    config.addinivalue_line("markers", "postgres_only: needs a PostgreSQL server (APIS_TEST_PG_URL)")


def pytest_collection_modifyitems(config, items):
    skip_sqlite = pytest.mark.skip(reason="SQLite-only test; the suite runs on PostgreSQL (APIS_TEST_PG_URL)")
    skip_pg = pytest.mark.skip(reason="needs PostgreSQL: set APIS_TEST_PG_URL")
    for item in items:
        if PG_URL and "sqlite_only" in item.keywords:
            item.add_marker(skip_sqlite)
        if not PG_URL and "postgres_only" in item.keywords:
            item.add_marker(skip_pg)


def _pg_admin():
    from sqlalchemy import create_engine
    from sqlalchemy.pool import NullPool

    return create_engine(PG_URL, isolation_level="AUTOCOMMIT", poolclass=NullPool)


@pytest.fixture(scope="session")
def pg_template():
    """Migrate one template database per test run; each test clones it (CREATE DATABASE ... TEMPLATE is fast)."""
    if not PG_URL:
        yield None
        return
    from sqlalchemy import text
    from sqlalchemy.engine import make_url

    from database.migrate import upgrade_to_head

    admin = _pg_admin()
    with admin.connect() as c:
        c.execute(text(f'DROP DATABASE IF EXISTS "{PG_TEMPLATE}" WITH (FORCE)'))
        c.execute(text(f'CREATE DATABASE "{PG_TEMPLATE}"'))
    from sqlalchemy import create_engine
    from sqlalchemy.pool import NullPool

    tpl = create_engine(make_url(PG_URL).set(database=PG_TEMPLATE), poolclass=NullPool,
                        connect_args={"options": "-c timezone=UTC"})
    upgrade_to_head(tpl)
    tpl.dispose()
    yield PG_TEMPLATE
    with admin.connect() as c:
        c.execute(text(f'DROP DATABASE IF EXISTS "{PG_TEMPLATE}" WITH (FORCE)'))
    admin.dispose()


@pytest.fixture
def pg_database(pg_template):
    """A fresh PostgreSQL database for one test (None in SQLite mode)."""
    if not pg_template:
        yield None
        return
    from sqlalchemy import text

    name = f"apis_t_{uuid.uuid4().hex[:12]}"
    admin = _pg_admin()
    with admin.connect() as c:
        c.execute(text(f'CREATE DATABASE "{name}" TEMPLATE "{pg_template}"'))
    yield name
    with admin.connect() as c:
        c.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
    admin.dispose()


@pytest.fixture(autouse=True)
def _detach_app_log_handlers():
    """configure_logging() attaches root handlers once per process; remove them after
    each test so tests stay independent and temp log files can be deleted."""
    import logging

    from core.logging_setup import _HANDLER_TAG

    yield
    root = logging.getLogger()
    for handler in [h for h in root.handlers if getattr(h, _HANDLER_TAG, False)]:
        root.removeHandler(handler)
        handler.close()


@pytest.fixture
def isolated_env(tmp_path, monkeypatch, pg_database) -> dict[str, str]:
    env = {
        "APP_ENV": "testing",
        "APP_STORAGE_DIR": str(tmp_path / "storage"),
        "APP_LOG_DIR": str(tmp_path / "logs"),
        "DB_PROFILE": "dev_sqlite",
        "DB_SQLITE_PATH": str(tmp_path / "test.db"),
    }
    for key in ("DB_HOST", "DB_NAME", "DB_USER", "DB_PASSWORD", "DB_PORT", "DB_SSLMODE", "AI_ENDPOINT", "APP_SECRET_KEY", "API_HOST", "API_PORT", "AUTH_MODE",
                "GMAIL_CLIENT_ID", "GMAIL_CLIENT_SECRET",
                "GMAIL_REFRESH_TOKEN", "POCKET_HRMS_AUTH_TOKEN", "AI_ENABLED", "GROQ_API_KEY", "GEMINI_API_KEY",
                "AI_GROQ_MODEL", "AI_GEMINI_MODEL", "AI_POLICY_DIR"):
        monkeypatch.delenv(key, raising=False)
    if pg_database:
        from sqlalchemy.engine import make_url

        url = make_url(PG_URL)
        env.update({"DB_PROFILE": "postgresql", "DB_HOST": url.host or "127.0.0.1", "DB_PORT": str(url.port or 5432),
                    "DB_NAME": pg_database, "DB_USER": url.username or "",
                    # a server with trust authentication (CI) ignores the password; the profile still requires one
                    "DB_PASSWORD": url.password or "unused-with-trust-auth"})
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    # Never read the developer's real .env (mail secrets) during tests.
    import core.config

    monkeypatch.setattr(core.config, "load_dotenv_if_present", lambda: None)
    get_settings.cache_clear()
    yield env
    get_settings.cache_clear()


@pytest.fixture
def settings(isolated_env) -> Settings:
    """Most tests upload only the Attendance Summary, so emails do not wait for the Permission Report here
    (tests of the waiting behaviour save their own email settings)."""
    s = load_settings()
    # The synthetic data's unmatched codes are "Sales"; most tests expect them in the HR exception email,
    # so the field-sales rule is off here (test_out_of_scope_field_sales covers it).
    s = s.model_copy(update={"rules": s.rules.model_copy(update={"out_of_scope_categories": []})})
    return s.model_copy(update={"email": s.email.model_copy(update={
        "wait_for_permission": False, "approval_required": False, "director_emails": ["director@example.com"],
        "hr_emails": ["hr@example.com"]})})


@pytest.fixture
def config_copy(tmp_path) -> Path:
    """A writable copy of config/ for tests that mutate configuration."""
    dest = tmp_path / "config"
    shutil.copytree(CONFIG_DIR, dest)
    return dest


@pytest.fixture
def engine(settings):
    from database.connection import create_db_engine, session_scope
    from database.migrate import upgrade_to_head
    from database.repositories.security_repository import SecurityRepository

    eng = create_db_engine(settings)
    upgrade_to_head(eng)
    with session_scope(eng) as s:
        SecurityRepository(s).sync_roles_and_permissions(settings.security)
    yield eng
    eng.dispose()


@pytest.fixture
def make_user(engine):
    from database.connection import session_scope
    from database.repositories.security_repository import SecurityRepository
    from security.authentication import hash_password

    hashed = hash_password(TEST_PASSWORD)  # hash once; bcrypt is deliberately slow

    def _make(username: str, roles: list[str], departments: list[str] | None = None, active: bool = True) -> int:
        with session_scope(engine) as s:
            user = SecurityRepository(s).create_user(username, username.title(), hashed, roles, departments)
            user.is_active = active
            return user.user_id

    return _make


@pytest.fixture(autouse=True)
def _fresh_gmail_token():
    """The Gmail access token is cached per process (daily/mailer.py); every test starts without one."""
    from daily import mailer
    mailer._token.clear()
    yield
    mailer._token.clear()
