"""Configuration loading and validation.

`config/settings.yaml` holds defaults; the counting rules, recipients and email
options a user changes in the Settings screen are stored in the database and
override the defaults (see `daily/settings_store.py`). Secrets come only from
environment variables (optionally a local `.env`).
"""

from __future__ import annotations

import os
from datetime import date
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal, Mapping

import yaml
from pydantic import BaseModel, ConfigDict, Field, SecretStr, ValidationError, field_validator, model_validator

from core.exceptions import ConfigurationError
from core.paths import CONFIG_DIR, resolve_path

Environment = Literal["development", "testing", "production"]
LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class AppSection(_Strict):
    name: str
    short_name: str
    company: str = "APIS India Limited"
    timezone: str = "Asia/Kolkata"
    date_format: str = "%d-%b-%Y"
    datetime_format: str = "%d-%b-%Y %I:%M %p"
    environment: Environment = "development"
    public_url: str | None = None          # link to this app in emails (intranet URL)


class StorageSection(_Strict):
    base_dir: Path

    def area(self, name: str) -> Path:
        return self.base_dir / name


class LoggingSection(_Strict):
    dir: Path
    level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"
    file_name: str = "app.log"
    max_bytes: int = Field(default=10 * 1024 * 1024, gt=0)
    backup_count: int = Field(default=10, ge=0)
    json_format: bool = Field(default=True, alias="json")

    model_config = ConfigDict(extra="forbid", frozen=True, populate_by_name=True)


class UploadSection(_Strict):
    max_file_size_mb: int = Field(gt=0, le=500)
    allowed_extensions: tuple[str, ...]

    @field_validator("allowed_extensions")
    @classmethod
    def _lower_dotted(cls, v: tuple[str, ...]) -> tuple[str, ...]:
        for ext in v:
            if not ext.startswith(".") or ext != ext.lower():
                raise ValueError(f"extension must be lowercase and start with '.': {ext!r}")
        return v


class SessionSection(_Strict):
    idle_timeout_minutes: int = Field(gt=0)
    max_failed_logins: int = Field(gt=0)
    lockout_minutes: int = Field(gt=0)
    min_password_length: int = Field(ge=8)


class Rules(BaseModel):
    """How a day is counted. Defaults here; edited in Settings (stored in the database)."""

    model_config = ConfigDict(extra="forbid")

    late_after: str = Field(default="09:30", pattern=r"^\d{2}:\d{2}$")          # office opens
    # Latest punch-in: a first punch after this is late, minutes counted from it. Arriving between late_after and
    # flexi_until is on time. None = late after late_after. Everyone must still work min_work_hours from their punch-in.
    flexi_until: str | None = Field(default="11:00", pattern=r"^\d{2}:\d{2}$")
    # Office close: leaving before this WITHOUT completing min_work_hours = left early.
    early_before: str = Field(default="19:30", pattern=r"^\d{2}:\d{2}$")
    min_work_hours: float = Field(default=8.0, ge=0, le=24)
    long_work_hours: float = Field(default=11.0, ge=0, le=24)
    on_duty_codes: list[str] = Field(default_factory=lambda: ["LD", "OD"])
    wfh_codes: list[str] = Field(default_factory=lambda: ["WFH", "WH"])
    no_punch_with_shift: Literal["ABSENT", "NOT_TRACKED"] = "ABSENT"
    no_punch_no_shift: Literal["ABSENT", "NOT_TRACKED"] = "NOT_TRACKED"
    single_punch_counts_present: bool = True
    exclude_codes: list[str] = Field(default_factory=list)
    # Employee codes always counted as present (e.g. the Directors): never absent, late, left early, short hours or
    # missing punch. A recorded leave / WFH / on duty still shows as such.
    always_present_codes: list[str] = Field(default_factory=lambda: ["HO0034", "HO0077", "HO0098"])
    # Pocket HRMS staff of these categories who are NOT in the employee master are left out of this tool
    # (field sales: their attendance is handled by the separate Bizom tool). Listed master employees always count.
    out_of_scope_categories: list[str] = Field(default_factory=lambda: ["Sales"])

    @model_validator(mode="after")
    def _flexi_after_start(self) -> "Rules":
        if self.flexi_until and self.flexi_until < self.late_after:
            raise ValueError("Latest punch-in must not be before the office opening time.")
        return self

    @field_validator("exclude_codes")
    @classmethod
    def _valid_patterns(cls, v: list[str]) -> list[str]:
        import re

        for pattern in v:
            try:
                re.compile(pattern)
            except re.error as exc:
                raise ValueError(f"invalid exclusion pattern {pattern!r}: {exc}") from None
        return v


class EmailSettings(BaseModel):
    """Email options. Email is sent only through the Gmail API; its secrets (GMAIL_*) come only from the environment.

    Routing (who gets what) comes from the employee master; these switches mirror the
    Email_Routing_Config sheet of HR's routing workbook and can be changed in Settings."""

    model_config = ConfigDict(extra="forbid")

    mode: Literal["test", "live"] = "test"            # test = save .eml files to the outbox; live = send via the Gmail API
    approval_required: bool = True     # preview mode: emails wait on the Approve screen until someone approves
    auto_send: bool = True             # when approval is off: send right after the upload
    wait_for_permission: bool = True   # prepare emails only once the day's Permission Report is in as well
    sender: str | None = None          # one central mailbox, e.g. attendance@<company domain>
    reply_to: str | None = None
    subject_prefix: str = "Daily Attendance"
    attach_excel: bool = True
    attach_dashboard: bool = True
    retry_attempts: int = Field(default=3, ge=1, le=5)
    # routing switches (Email_Routing_Config)
    team_emails: bool = True           # team lead (Sub split ID) gets their own team's detail
    hod_summary: bool = True           # each HOD gets a summary of everyone under them
    director_report: bool = True       # Director gets the company summary by HOD (+ Director Office staff)
    hr_exceptions: bool = True         # HR gets records that cannot be routed (only on days with any)
    hod_cc_on_team: bool = False       # CC the HOD on team-lead emails (needs HR approval)
    hr_cc_on_hod_summary: bool = False
    always_cc: list[str] = Field(default_factory=list)  # CC on every attendance email (kept for old settings; not shown)
    always_bcc: list[str] = Field(default_factory=list)  # BCC on EVERY attendance email (daily + month-end), e.g. the HR head
    test_recipient: str | None = None  # TESTING: deliver every email only to this address (real recipients shown inside)
    test_cc: list[str] = Field(default_factory=list)   # TESTING: CC on every test email
    director_name: str = "Director"
    director_emails: list[str] = Field(default_factory=list)
    hr_emails: list[str] = Field(default_factory=list)


class JobsSection(_Strict):
    """Unattended jobs run by Windows Task Scheduler (main.py run-daily / backup / monthly / cleanup)."""

    inbox_dir: Path                              # where the day's Pocket HRMS exports are dropped (env APP_INBOX_DIR)
    permission_required: bool = False           # 09:30 job: wait for the Permission Report (False = go without it)
    lock_stale_minutes: int = Field(default=120, ge=5)
    backup_keep_days: int = Field(default=30, ge=1)
    keep_months: int = Field(default=4, ge=1)    # months of attendance kept (current + 3 before); older: archived, then removed
    # attendance retention (daily/retention.py): Module 1, Pocket HRMS punches / day status and Field Sales day data.
    # Nothing before this day is kept, whatever keep_months says; the nightly run acts only when auto is switched on.
    attendance_keep_from: date | None = None
    attendance_retention_auto: bool = False      # env ATTENDANCE_RETENTION_AUTO
    alert_emails: list[str] = Field(default_factory=list)   # job failures; empty = the HR mailbox in Email settings
    # Pocket HRMS auto-sync run by the web app itself (main.py serve), every N minutes; 0 = off (env POCKET_SYNC_MINUTES)
    pocket_sync_minutes: int = Field(default=0, ge=0, le=1440)


class ApiSection(_Strict):
    host: str = "127.0.0.1"
    port: int = Field(default=8000, gt=0, lt=65536)
    cookie_name: str = "apis_mis_session"
    cookie_secure: bool = False
    cors_origins: tuple[str, ...] = ()
    frame_ancestors: tuple[str, ...] = ("'self'",)
    serve_frontend: bool = True
    secret_key: SecretStr | None = None            # only from env APP_SECRET_KEY
    # Host names the app answers to (Host header, port ignored). Empty: no check in sign-in mode; in no-login mode only
    # loopback names are ever accepted (DNS-rebinding protection). Override: API_ALLOWED_HOSTS (comma-separated).
    allowed_hosts: tuple[str, ...] = ()

    @field_validator("allowed_hosts")
    @classmethod
    def _plain_hosts(cls, v: tuple[str, ...]) -> tuple[str, ...]:
        out = tuple(h.strip().lower() for h in v if h.strip())
        for h in out:
            if any(c in h for c in "/*@ "):
                raise ValueError(f"allowed_hosts entries must be plain host names (no scheme, path or wildcard): {h!r}")
        return out

    @field_validator("cors_origins")
    @classmethod
    def _no_wildcard(cls, v: tuple[str, ...]) -> tuple[str, ...]:
        if "*" in v:
            raise ValueError("wildcard CORS origin is not allowed with cookie authentication")
        return v


class AiSection(_Strict):
    """HR Assistant (Groq + Google Gemini). Off unless env AI_ENABLED=true; keys only from env GROQ_API_KEY / GEMINI_API_KEY.

    Nothing from the database about a person is ever sent: only what the user types (personal identifiers masked first)
    and non-personal reference material (the holiday calendar, HR policy files in `policy_dir`)."""

    enabled: bool = False
    data_access: bool = True                           # Quick Assist may read the portal as the user (read-only)
    groq_model: str = "openai/gpt-oss-120b"            # Quick Assist
    groq_fallback_model: str | None = "openai/gpt-oss-20b"     # same provider, smaller: own rate limits
    groq_reasoning_effort: Literal["low", "medium", "high"] | None = "low"
    gemini_model: str = "gemini-3.8-flash"             # Deep Analyst
    gemini_fallback_model: str | None = "gemini-3.5-flash-lite"  # same provider, when the main model is overloaded
    connect_timeout_seconds: float = Field(default=10, gt=0, le=60)
    first_token_timeout_seconds: float = Field(default=30, gt=0, le=180)   # no first word by then: try the other provider
    max_output_tokens: int = Field(default=2048, ge=128, le=16384)          # Deep Analyst answers
    quick_max_output_tokens: int = Field(default=900, ge=128, le=16384)     # Quick Assist: short, small for rate limits
    max_message_chars: int = Field(default=8000, ge=200, le=100000)
    max_history_messages: int = Field(default=20, ge=1, le=100)
    daily_requests_per_user: int = Field(default=150, ge=1, le=10000)
    policy_dir: Path = Path("config/hr_policies")
    policy_max_chars: int = Field(default=60000, ge=0, le=2000000)     # policy text sent with each Deep Analyst question
    groq_api_key: SecretStr | None = None
    gemini_api_key: SecretStr | None = None
    # APISIQ (blueprint 10): exact answer cache, policy search, and the local model (Ollama). The local model stays off
    # until `main.py ai-gate` has passed for it and `main.py ai-switch` was run; shadow mode only records comparisons.
    answer_cache_minutes: int = Field(default=15, ge=0, le=1440)        # 0 = no answer cache
    search_top_k: int = Field(default=6, ge=1, le=30)                   # policy passages per question
    ollama_url: str | None = None                                       # e.g. http://localhost:11434 (env OLLAMA_URL)
    ollama_model: str = "apisiq"                                        # built from deploy/ollama/Modelfile.apisiq
    ollama_embed_model: str | None = None                               # pinned embedding model tag; None = keyword search
    shadow: bool = False                                                # local model answers invisibly beside Groq


class DefaultUser(_Strict):
    username: str = Field(min_length=1, max_length=100)
    display_name: str
    roles: tuple[str, ...] = Field(min_length=1)


class AuthSection(_Strict):
    mode: Literal["none", "local"] = "local"
    default_user: DefaultUser | None = None

    @model_validator(mode="after")
    def _default_user_for_none(self) -> "AuthSection":
        if self.mode == "none" and self.default_user is None:
            raise ValueError("auth.mode 'none' requires auth.default_user")
        return self


class DatabaseProfile(_Strict):
    name: str
    backend: Literal["sqlite", "postgresql"]
    path: Path | None = None
    port: int | None = None
    sslmode: str | None = None        # PostgreSQL: libpq sslmode (disable / prefer / require / verify-full)
    connect_timeout_seconds: int = 15
    pool_size: int = 5
    max_overflow: int = 5
    production: bool = False          # a SQLite profile must say production: true to be used with APP_ENV=production


class RoleDefinition(_Strict):
    description: str
    permissions: tuple[str, ...]


class SecurityConfig(_Strict):
    permissions: dict[str, str]
    roles: dict[str, RoleDefinition]

    @model_validator(mode="after")
    def _roles_reference_known_permissions(self) -> "SecurityConfig":
        for role, definition in self.roles.items():
            unknown = set(definition.permissions) - set(self.permissions)
            if unknown:
                raise ValueError(f"role {role} references unknown permissions: {sorted(unknown)}")
        return self


class Settings(_Strict):
    app: AppSection
    storage: StorageSection
    jobs: JobsSection
    logging: LoggingSection
    uploads: UploadSection
    session: SessionSection
    rules: Rules
    email: EmailSettings
    api: ApiSection
    auth: AuthSection
    database: DatabaseProfile
    security: SecurityConfig
    config_dir: Path
    ai: AiSection = AiSection()

    @property
    def environment(self) -> Environment:
        return self.app.environment

    @model_validator(mode="after")
    def _environment_rules(self) -> "Settings":
        if self.environment == "production":
            if self.database.backend == "sqlite" and not self.database.production:
                raise ValueError("The development SQLite profile is not permitted in production; use DB_PROFILE=sqlite_prod")
            key = self.api.secret_key.get_secret_value() if self.api.secret_key else ""
            if len(key) < 32:
                raise ValueError("APP_SECRET_KEY (>= 32 characters) is required in production")
            if not self.api.cookie_secure:
                raise ValueError("api.cookie_secure must be true in production (HTTPS)")
        if self.auth.mode == "none":
            if self.environment == "production":
                raise ValueError("auth.mode 'none' (no login) is not permitted in production")
            if self.api.host not in LOOPBACK_HOSTS:
                raise ValueError("auth.mode 'none' requires api.host to be localhost (127.0.0.1); "
                                 "use auth.mode 'local' to serve other machines")
            assert self.auth.default_user is not None
            unknown = set(self.auth.default_user.roles) - set(self.security.roles)
            if unknown:
                raise ValueError(f"auth.default_user has unknown roles: {sorted(unknown)}")
        return self


def _read_yaml(path: Path) -> dict[str, Any]:
    if not path.is_file():
        raise ConfigurationError(f"Configuration file not found: {path}")
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        raise ConfigurationError(f"Invalid YAML in {path.name}: {exc}") from exc
    if not isinstance(data, dict):
        raise ConfigurationError(f"{path.name} must contain a mapping at the top level")
    return data


def load_dotenv_if_present() -> None:
    try:
        from dotenv import load_dotenv
    except ImportError:  # pragma: no cover
        return
    from core.paths import PROJECT_ROOT

    load_dotenv(PROJECT_ROOT / ".env", override=False)


def load_settings(config_dir: Path | None = None, env: Mapping[str, str] | None = None) -> Settings:
    config_dir = Path(config_dir or CONFIG_DIR)
    env = os.environ if env is None else env

    raw = _read_yaml(config_dir / "settings.yaml")
    app = dict(raw.get("app", {}))
    storage = dict(raw.get("storage", {}))
    logging_cfg = dict(raw.get("logging", {}))
    if env.get("APP_ENV"):
        app["environment"] = env["APP_ENV"]
    if env.get("APP_PUBLIC_URL"):
        app["public_url"] = env["APP_PUBLIC_URL"]
    storage["base_dir"] = resolve_path(env.get("APP_STORAGE_DIR") or storage.get("base_dir", "storage"))
    jobs_cfg = dict(raw.get("jobs", {}))
    jobs_cfg["inbox_dir"] = resolve_path(env.get("APP_INBOX_DIR") or jobs_cfg.get("inbox_dir")
                                         or str(Path(storage["base_dir"]) / "inbox"))
    if env.get("POCKET_SYNC_MINUTES"):
        jobs_cfg["pocket_sync_minutes"] = int(env["POCKET_SYNC_MINUTES"])
    if env.get("ATTENDANCE_RETENTION_AUTO"):
        jobs_cfg["attendance_retention_auto"] = env["ATTENDANCE_RETENTION_AUTO"].strip().lower() in {"1", "yes", "true"}
    logging_cfg["dir"] = resolve_path(env.get("APP_LOG_DIR") or logging_cfg.get("dir", "logs"))
    if env.get("APP_LOG_LEVEL"):
        logging_cfg["level"] = env["APP_LOG_LEVEL"].upper()

    db_raw = _read_yaml(config_dir / "database.yaml")
    profile_name = env.get("DB_PROFILE") or db_raw.get("default_profile")
    profiles = db_raw.get("profiles", {})
    if profile_name not in profiles:
        raise ConfigurationError(f"database profile {profile_name!r} not found in database.yaml")
    profile = {"name": profile_name, **profiles[profile_name]}
    if profile.get("backend") == "sqlite":
        profile["path"] = resolve_path(env.get("DB_SQLITE_PATH") or profile.get("path") or "storage/dev/dev.db")
    if env.get("DB_SSLMODE"):
        profile["sslmode"] = env["DB_SSLMODE"]

    api_cfg = dict(raw.get("api", {}))
    if "secret_key" in api_cfg:
        raise ConfigurationError("settings.yaml must not contain api.secret_key; use env APP_SECRET_KEY")
    if env.get("APP_SECRET_KEY"):
        api_cfg["secret_key"] = env["APP_SECRET_KEY"]
    if env.get("API_HOST"):
        api_cfg["host"] = env["API_HOST"]
    if env.get("API_PORT"):
        api_cfg["port"] = env["API_PORT"]
    if env.get("API_ALLOWED_HOSTS"):
        api_cfg["allowed_hosts"] = [h for h in env["API_ALLOWED_HOSTS"].split(",") if h.strip()]
    if env.get("API_COOKIE_SECURE"):
        api_cfg["cookie_secure"] = env["API_COOKIE_SECURE"].strip().lower() in {"1", "yes", "true"}
    ai_cfg = dict(raw.get("ai", {}))
    if {"groq_api_key", "gemini_api_key"} & set(ai_cfg):
        raise ConfigurationError("settings.yaml must not contain AI keys; use env GROQ_API_KEY / GEMINI_API_KEY")
    if env.get("AI_ENABLED"):
        ai_cfg["enabled"] = env["AI_ENABLED"].strip().lower() in {"1", "yes", "true"}
    if env.get("AI_DATA_ACCESS"):
        ai_cfg["data_access"] = env["AI_DATA_ACCESS"].strip().lower() in {"1", "yes", "true"}
    for key in ("GROQ_API_KEY", "GEMINI_API_KEY"):
        if env.get(key, "").strip():
            ai_cfg[key.lower()] = env[key].strip()
    if env.get("AI_GROQ_MODEL"):
        ai_cfg["groq_model"] = env["AI_GROQ_MODEL"].strip()
    if env.get("AI_GEMINI_MODEL"):
        ai_cfg["gemini_model"] = env["AI_GEMINI_MODEL"].strip()
    for key in ("AI_GROQ_FALLBACK_MODEL", "AI_GEMINI_FALLBACK_MODEL"):
        if key in env:
            ai_cfg[key[3:].lower()] = env[key].strip() or None     # empty value = no fallback model
    for key, field_ in (("OLLAMA_URL", "ollama_url"), ("AI_OLLAMA_MODEL", "ollama_model"),
                        ("AI_OLLAMA_EMBED_MODEL", "ollama_embed_model")):
        if env.get(key, "").strip():
            ai_cfg[field_] = env[key].strip()
    if env.get("AI_SHADOW"):
        ai_cfg["shadow"] = env["AI_SHADOW"].strip().lower() in {"1", "yes", "true"}
    ai_cfg["policy_dir"] = resolve_path(env.get("AI_POLICY_DIR") or ai_cfg.get("policy_dir") or "config/hr_policies")
    auth_cfg = dict(raw.get("auth", {}))
    if env.get("AUTH_MODE"):
        auth_cfg["mode"] = env["AUTH_MODE"].strip().lower()

    data = {
        "app": app, "storage": storage, "jobs": jobs_cfg, "logging": logging_cfg,
        "uploads": raw.get("uploads", {}), "session": raw.get("session", {}),
        "rules": raw.get("rules", {}), "email": raw.get("email", {}),
        "api": api_cfg, "auth": auth_cfg, "database": profile,
        "security": _read_yaml(config_dir / "security.yaml"), "config_dir": config_dir, "ai": ai_cfg,
    }
    try:
        return Settings.model_validate(data)
    except ValidationError as exc:
        raise ConfigurationError(f"settings: {exc}") from exc


def validate_all_configs(config_dir: Path | None = None, env: Mapping[str, str] | None = None) -> list[str]:
    try:
        load_settings(config_dir, env)
    except ConfigurationError as exc:
        return [str(exc)]
    return []


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Process-wide settings (cached). Call ``get_settings.cache_clear()`` in tests."""
    load_dotenv_if_present()
    return load_settings()
