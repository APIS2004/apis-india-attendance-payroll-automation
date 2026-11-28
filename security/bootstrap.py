"""First Administrator for a fresh installation ("root").

Created by `main.py init-db` only when the database has NO users yet and APP_BOOTSTRAP_PASSWORD is set (from .env -
never in code). The password policy is not applied to this one temporary password, so the requested bootstrap
"root" / "root" works, but the account is marked must_change_password: until a policy-compliant new password is set,
the API answers only sign-in, /auth/me and /auth/change-password. Once any user exists this does nothing, so the
bootstrap password can never re-open access; remove APP_BOOTSTRAP_PASSWORD from .env after the first sign-in.
"""

from __future__ import annotations

import os
from typing import Mapping

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from database.models.security import AppUser
from database.repositories.security_repository import SecurityRepository
from security.audit import record_activity
from security.authentication import hash_password

PASSWORD_ENV = "APP_BOOTSTRAP_PASSWORD"
USER_ENV = "APP_BOOTSTRAP_USER"
DEFAULT_USER = "root"


def ensure_bootstrap_admin(session: Session, env: Mapping[str, str] | None = None) -> str | None:
    """Returns the username created, or None when nothing was done."""
    env = os.environ if env is None else env
    password = env.get(PASSWORD_ENV) or ""
    if not password:
        return None
    if session.scalar(select(func.count()).select_from(AppUser)):
        return None
    username = (env.get(USER_ENV) or DEFAULT_USER).strip().lower() or DEFAULT_USER
    user = SecurityRepository(session).create_user(username, "Administrator", hash_password(password), ["ADMIN"],
                                                   created_by="bootstrap")
    user.must_change_password = True
    session.flush()
    record_activity(session, "USER_BOOTSTRAP", "SUCCESS", user_id=user.user_id, username=user.username,
                    detail={"must_change_password": True})
    return user.username


def leftover(session: Session, env: Mapping[str, str] | None = None) -> list[str]:
    """NEW-02: what is left of the bootstrap that should not stay (plain sentences, no secret values)."""
    env = os.environ if env is None else env
    users = session.scalar(select(func.count()).select_from(AppUser)) or 0
    out = []
    if users and env.get(PASSWORD_ENV):
        out.append(f"{PASSWORD_ENV} is still set in .env although users exist - remove it (it is no longer used).")
    pending = session.scalars(select(AppUser.username).where(AppUser.created_by == "bootstrap", AppUser.must_change_password.is_(True),
                                                              AppUser.is_active.is_(True))).all()
    if pending:
        out.append(f"The bootstrap account '{pending[0]}' has not changed its temporary password yet.")
    return out
