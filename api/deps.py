"""FastAPI dependencies: settings, DB session, authenticated principal, permission guards."""

from __future__ import annotations

from typing import Callable, Iterator

from fastapi import Depends, HTTPException, Request, Response, status
from sqlalchemy import Engine
from sqlalchemy.orm import Session

from api.sessions import issue_token, read_session, set_session_cookie
from core.config import Settings
from database.connection import session_scope
from database.repositories.security_repository import SecurityRepository
from security.authorization import require_permission
from security.permissions import Perm, Principal


def get_settings(request: Request) -> Settings:
    return request.app.state.settings


def get_engine(request: Request) -> Engine:
    return request.app.state.engine


def get_db(engine: Engine = Depends(get_engine)) -> Iterator[Session]:
    with session_scope(engine) as session:
        yield session


LOCAL_OPERATOR_ID = 0
PASSWORD_CHANGE_REQUIRED = "Password change required before using the application."   # synthetic id for auth.mode 'none' (no app_user row)


def default_principal(settings: Settings, db: Session) -> Principal:
    """auth.mode 'none': the configured local operator. Permissions still come from the
    central role->permission store, so RBAC rules are identical to signed-in users."""
    user = settings.auth.default_user
    assert user is not None
    return Principal(
        user_id=LOCAL_OPERATOR_ID,
        username=user.username,
        display_name=user.display_name,
        roles=frozenset(user.roles),
        permissions=SecurityRepository(db).permissions_for_roles(user.roles),
        departments=frozenset(),
    )


def current_principal(
    request: Request,
    response: Response,
    settings: Settings = Depends(get_settings),
    db: Session = Depends(get_db),
) -> Principal:
    if settings.auth.mode == "none":
        principal = default_principal(settings, db)
        db.info["actor"] = principal.username         # row history names who changed what (dataplatform/hooks.py)
        return principal

    token = request.cookies.get(settings.api.cookie_name)
    secret: str = request.app.state.session_secret
    claims = read_session(token, secret) if token else None
    repo = SecurityRepository(db)
    user = repo.get_user(claims[0]) if claims else None
    if user is None or claims[1] != user.session_version:          # revoked by sign-out, password change or an admin
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Not authenticated")
    principal = repo.load_principal(user.user_id)
    if principal is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Not authenticated")
    db.info["actor"] = principal.username             # row history names who changed what (dataplatform/hooks.py)
    # Sliding idle timeout.
    set_session_cookie(response, settings, issue_token(principal.user_id, secret, settings.session.idle_timeout_minutes,
                                                       user.session_version))
    return principal


def require(perm: Perm) -> Callable[..., Principal]:
    """Route dependency: authenticated AND holding `perm` (AuthorizationError -> 403)."""

    def _guard(request: Request, principal: Principal = Depends(current_principal)) -> Principal:
        request.state.principal = principal           # read by the audit middleware (api/main.py)
        if principal.must_change_password:
            raise HTTPException(status.HTTP_403_FORBIDDEN, PASSWORD_CHANGE_REQUIRED)
        require_permission(principal, perm)
        return principal

    return _guard
