from __future__ import annotations

import pytest

from core.config import DatabaseProfile
from core.exceptions import DatabaseConfigurationError
from database.connection import DOMAIN_SCHEMAS, LOGICAL_SCHEMAS, build_url

PG = DatabaseProfile(name="postgresql", backend="postgresql", port=5432)


def test_postgresql_requires_host_and_name():
    with pytest.raises(DatabaseConfigurationError, match="DB_HOST"):
        build_url(PG, env={})


def test_postgresql_requires_user_and_password():
    with pytest.raises(DatabaseConfigurationError, match="DB_USER"):
        build_url(PG, env={"DB_HOST": "h", "DB_NAME": "d"})


def test_postgresql_url():
    url = build_url(PG, env={"DB_HOST": "localhost", "DB_NAME": "apis", "DB_USER": "u", "DB_PASSWORD": "p@ss;word"})
    assert url.drivername == "postgresql+psycopg"
    assert url.host == "localhost" and url.port == 5432 and url.database == "apis"
    assert url.query["application_name"] == "APIS-HR-Portal" and "sslmode" not in url.query
    # Password never appears in the rendered (loggable) form.
    assert "p@ss;word" not in url.render_as_string(hide_password=True)


def test_postgresql_port_and_sslmode():
    profile = PG.model_copy(update={"sslmode": "require"})
    url = build_url(profile, env={"DB_HOST": "h", "DB_NAME": "d", "DB_USER": "u", "DB_PASSWORD": "p", "DB_PORT": "6543"})
    assert url.port == 6543 and url.query["sslmode"] == "require"


def test_every_model_table_lives_in_a_domain_schema():
    from database.models import Base

    assert {t.schema for t in Base.metadata.tables.values()} <= set(DOMAIN_SCHEMAS)
    assert set(DOMAIN_SCHEMAS) <= set(LOGICAL_SCHEMAS)


def test_migration_0029_moves_every_table_to_its_model_schema():
    """The move list in 0029 is written out by hand (migrations never import models); it must match the models."""
    import importlib.util

    from core.paths import PROJECT_ROOT
    from database.models import Base

    path = PROJECT_ROOT / "database" / "migrations" / "versions" / "0029_domain_schemas.py"
    spec = importlib.util.spec_from_file_location("m0029", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    moved = {t: new for t, (_old, new) in mod.MOVES.items()}
    import re
    versions = PROJECT_ROOT / "database" / "migrations" / "versions"
    created_later = {name for later in ("0031_data_platform.py", "0036_workforce360.py")     # tables made after 0029
                     for name in re.findall(r'op\.create_table\(\s*"(\w+)"', (versions / later).read_text(encoding="utf-8"))}
    assert {"raw_record", "row_change", "ai_chunk"} <= created_later
    models = {t.name: t.schema for t in Base.metadata.tables.values()
              if t.schema not in ("security", "audit") and t.name not in created_later}
    assert moved == models
