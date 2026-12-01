"""User administration for the 2-3 application users (Administrator only, sign-in mode).

Create, activate / deactivate, change role, reset password (forces a change at next sign-in), revoke sessions.
Passwords are never returned. The last active Administrator cannot be deactivated or demoted.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from api.deps import get_db, get_settings, require
from api.routers.auth import ROLE_LABELS
from core.config import Settings
from database.models.security import AppRole, AppUser, UserRole
from database.repositories.security_repository import SecurityRepository
from security.audit import record_activity
from security.authentication import hash_password, validate_password_policy
from security.permissions import Perm, Principal

router = APIRouter(prefix="/users", tags=["users"])
ROLES = tuple(ROLE_LABELS)        # ADMIN, HR, PAYROLL, VIEWER


class UserIn(BaseModel):
    username: str = Field(min_length=1, max_length=100)
    display_name: str = Field(min_length=1, max_length=200)
    email: str | None = Field(default=None, max_length=320)
    role: str
    temporary_password: str = Field(min_length=1, max_length=200)


class UserUpdate(BaseModel):
    display_name: str | None = Field(default=None, max_length=200)
    email: str | None = Field(default=None, max_length=320)
    role: str | None = None
    is_active: bool | None = None


class ResetIn(BaseModel):
    temporary_password: str = Field(min_length=1, max_length=200)


def _role_of(user: AppUser) -> str | None:
    codes = sorted(r.role.role_code for r in user.roles)
    return codes[0] if codes else None


def _dict(user: AppUser) -> dict:
    role = _role_of(user)
    return {"user_id": user.user_id, "username": user.username, "display_name": user.display_name, "email": user.email,
            "role": role, "role_label": ROLE_LABELS.get(role or "", role), "is_active": user.is_active,
            "must_change_password": user.must_change_password, "locked": bool(user.locked_until),
            "last_login_at": user.last_login_at.isoformat() if user.last_login_at else None,
            "password_changed_at": user.password_changed_at.isoformat() if user.password_changed_at else None,
            "created_at": user.created_at.isoformat() if user.created_at else None}


def _active_admins(db: Session) -> set[int]:
    return set(db.scalars(select(AppUser.user_id).join(UserRole).join(AppRole)
                          .where(AppRole.role_code == "ADMIN", AppUser.is_active.is_(True))))


def _check_password(settings: Settings, password: str, username: str) -> None:
    problems = validate_password_policy(password, settings.session.min_password_length)
    if password.strip().lower() == username.strip().lower():
        problems.append("must not be the user ID")
    if problems:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Temporary password " + "; ".join(problems) + ".")


def _user(db: Session, user_id: int) -> AppUser:
    user = db.get(AppUser, user_id)
    if user is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such user.")
    return user


def _set_role(db: Session, user: AppUser, role: str, actor: str) -> None:
    if role not in ROLES:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, f"Role must be one of {', '.join(ROLES)}.")
    row = db.scalar(select(AppRole).where(AppRole.role_code == role))
    if row is None:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Roles are not set up (run main.py init-db).")
    user.roles = [UserRole(role=row, granted_by=actor)]


@router.get("")
def list_users(_: Principal = Depends(require(Perm.ADMIN_USERS)), settings: Settings = Depends(get_settings),
               db: Session = Depends(get_db)) -> dict:
    users = SecurityRepository(db).list_users()
    return {"auth_mode": settings.auth.mode, "roles": [{"code": c, "label": ROLE_LABELS[c]} for c in ROLES],
            "min_password_length": settings.session.min_password_length, "users": [_dict(u) for u in users]}


@router.post("", status_code=status.HTTP_201_CREATED)
def create_user(body: UserIn, principal: Principal = Depends(require(Perm.ADMIN_USERS)),
                settings: Settings = Depends(get_settings), db: Session = Depends(get_db)) -> dict:
    if body.role not in ROLES:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, f"Role must be one of {', '.join(ROLES)}.")
    _check_password(settings, body.temporary_password, body.username)
    try:
        user = SecurityRepository(db).create_user(body.username, body.display_name, hash_password(body.temporary_password),
                                                  [body.role], email=(body.email or None), created_by=principal.username)
    except ValueError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT if "exists" in str(exc) else status.HTTP_422_UNPROCESSABLE_CONTENT,
                            str(exc)) from None
    user.must_change_password = True
    db.flush()
    record_activity(db, "USER_CREATE", "SUCCESS", user_id=principal.user_id, username=principal.username,
                    detail={"user": user.username, "role": body.role})
    return _dict(user)


@router.put("/{user_id}")
def update_user(user_id: int, body: UserUpdate, principal: Principal = Depends(require(Perm.ADMIN_USERS)),
                db: Session = Depends(get_db)) -> dict:
    user = _user(db, user_id)
    admins = _active_admins(db)
    losing_admin = user.user_id in admins and ((body.is_active is False) or (body.role is not None and body.role != "ADMIN"))
    if losing_admin and len(admins) <= 1:
        raise HTTPException(status.HTTP_409_CONFLICT, "This is the last active Administrator; add another one first.")
    changed = {}
    if body.display_name is not None and body.display_name.strip():
        user.display_name, changed["display_name"] = body.display_name.strip(), True
    if body.email is not None:
        user.email, changed["email"] = body.email.strip() or None, True
    if body.role is not None and body.role != _role_of(user):
        _set_role(db, user, body.role, principal.username)
        user.session_version += 1                 # new rights apply now; old sessions end
        changed["role"] = body.role
    if body.is_active is not None and body.is_active != user.is_active:
        user.is_active = body.is_active
        user.session_version += 1
        changed["is_active"] = body.is_active
    db.flush()
    record_activity(db, "USER_UPDATE", "SUCCESS", user_id=principal.user_id, username=principal.username,
                    detail={"user": user.username, **changed})
    return _dict(user)


@router.post("/{user_id}/reset-password")
def reset_password(user_id: int, body: ResetIn, principal: Principal = Depends(require(Perm.ADMIN_USERS)),
                   settings: Settings = Depends(get_settings), db: Session = Depends(get_db)) -> dict:
    user = _user(db, user_id)
    _check_password(settings, body.temporary_password, user.username)
    user.password_hash = hash_password(body.temporary_password)
    user.must_change_password = True
    user.failed_login_count, user.locked_until = 0, None
    user.session_version += 1
    db.flush()
    record_activity(db, "USER_PASSWORD_RESET", "SUCCESS", user_id=principal.user_id, username=principal.username,
                    detail={"user": user.username})
    return _dict(user)


@router.post("/{user_id}/revoke-sessions")
def revoke_sessions(user_id: int, principal: Principal = Depends(require(Perm.ADMIN_USERS)), db: Session = Depends(get_db)) -> dict:
    user = _user(db, user_id)
    user.session_version += 1
    db.flush()
    record_activity(db, "USER_SESSIONS_REVOKED", "SUCCESS", user_id=principal.user_id, username=principal.username,
                    detail={"user": user.username})
    return _dict(user)
