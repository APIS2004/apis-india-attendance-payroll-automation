"""Permission and role vocabulary (assignments live in the security.* tables)."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum


class Role(StrEnum):
    ADMIN = "ADMIN"
    HR = "HR"
    PAYROLL = "PAYROLL"
    VIEWER = "VIEWER"


class Perm(StrEnum):
    VIEW_INSIGHTS = "VIEW_INSIGHTS"
    UPLOAD_AND_SEND = "UPLOAD_AND_SEND"
    MANAGE_SETTINGS = "MANAGE_SETTINGS"
    MANAGE_EMPLOYEES = "MANAGE_EMPLOYEES"
    ADMIN_USERS = "ADMIN_USERS"
    VIEW_PAYROLL = "VIEW_PAYROLL"          # P12: salary figures and expense claims from Pocket HRMS (Admin by default)
    USE_AI = "USE_AI"                      # HR Assistant (Groq / Gemini); Admin and HR by default
    RUN_PAYROLL = "RUN_PAYROLL"            # Module 4: salary master, prepare / calculate / submit payroll runs
    APPROVE_PAYROLL = "APPROVE_PAYROLL"    # Module 4: approve / lock runs, payroll policy, share payslips


@dataclass(frozen=True)
class Principal:
    """An authenticated user's effective rights, loaded fresh from the database."""

    user_id: int
    username: str
    display_name: str
    roles: frozenset[str] = field(default_factory=frozenset)
    permissions: frozenset[str] = field(default_factory=frozenset)
    departments: frozenset[str] = field(default_factory=frozenset)
    must_change_password: bool = False      # only sign-in, /auth/me and /auth/change-password work until it is changed
