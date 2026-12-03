"""Authentication endpoints: sign-in (rate limited), sign-out (revokes the session), who am I, change password."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from sqlalchemy.orm import Session

from api.deps import current_principal, get_db, get_settings
from api.navigation import visible_pages
from api.schemas import ChangePasswordRequest, LoginRequest, Me, NavPage
from api.sessions import clear_session_cookie, issue_token, read_session, set_session_cookie
from core.config import Settings
from core.timeutils import now_utc
from database.repositories.security_repository import SecurityRepository
from security.audit import record_activity
from security.authentication import GENERIC_FAILURE, authenticate, hash_password, validate_password_policy, verify_password
from security.permissions import Principal
from security.ratelimit import LoginRateLimiter

router = APIRouter(prefix="/auth", tags=["auth"])
ROLE_LABELS = {"ADMIN": "Administrator", "HR": "HR Operator", "PAYROLL": "Payroll Officer", "VIEWER": "Management / HOD"}
_limiter = LoginRateLimiter()


def _me(principal: Principal, settings: Settings) -> Me:
    pages = [] if principal.must_change_password else visible_pages(principal)
    return Me(
        user_id=principal.user_id,
        username=principal.username,
        display_name=principal.display_name,
        roles=sorted(principal.roles),
        permissions=sorted(principal.permissions),
        departments=sorted(principal.departments),
        navigation=[NavPage(section=p.section, title=p.title, slug=p.slug, implemented=p.implemented, phase=p.phase,
                            path=p.path, hidden=p.hidden, entry=p.entry, entry_title=p.entry_title, side=p.side,
                            side_label=p.side_label, tab=p.tab) for p in pages],
        environment=settings.environment,
        app_name=settings.app.name,
        idle_timeout_minutes=settings.session.idle_timeout_minutes,
        auth_mode=settings.auth.mode,
        must_change_password=principal.must_change_password,
        role_labels=[ROLE_LABELS.get(r, r) for r in sorted(principal.roles)],
    )


def _client_key(request: Request) -> str:
    return request.client.host if request.client else "unknown"


@router.post("/login", response_model=Me)
def login(body: LoginRequest, request: Request, response: Response, db: Session = Depends(get_db),
          settings: Settings = Depends(get_settings)) -> Me:
    if settings.auth.mode != "local":
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Sign-in is not enabled")
    key = _client_key(request)
    wait = _limiter.blocked(key)
    if wait:
        record_activity(db, "LOGIN", "DENIED", username=body.username[:100], detail={"reason": "rate_limited"})
        db.commit()
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, f"Too many failed sign-ins. Try again in {max(1, wait // 60)} minute(s).",
                            headers={"Retry-After": str(wait)})
    principal = authenticate(db, body.username, body.password, settings.session)
    if principal is None:
        _limiter.failed(key)
        db.commit()           # keep the failed-attempt counter and audit row
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, GENERIC_FAILURE)
    _limiter.succeeded(key)
    user = SecurityRepository(db).get_user(principal.user_id)
    token = issue_token(principal.user_id, request.app.state.session_secret, settings.session.idle_timeout_minutes, user.session_version)
    set_session_cookie(response, settings, token)
    return _me(principal, settings)


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
def logout(request: Request, db: Session = Depends(get_db), settings: Settings = Depends(get_settings)) -> Response:
    # Not using current_principal: that would re-issue the cookie. Signing out revokes the token on the server too.
    token = request.cookies.get(settings.api.cookie_name)
    claims = read_session(token, request.app.state.session_secret) if token else None
    if claims is not None:
        user = SecurityRepository(db).get_user(claims[0])
        if user is not None and user.session_version == claims[1]:
            user.session_version += 1
        record_activity(db, "LOGOUT", "SUCCESS", user_id=claims[0])
    response = Response(status_code=status.HTTP_204_NO_CONTENT)
    clear_session_cookie(response, settings)
    return response


@router.get("/me", response_model=Me)
def me(principal: Principal = Depends(current_principal), settings: Settings = Depends(get_settings)) -> Me:
    return _me(principal, settings)


@router.post("/change-password", response_model=Me)
def change_password(body: ChangePasswordRequest, request: Request, response: Response,
                    principal: Principal = Depends(current_principal), db: Session = Depends(get_db),
                    settings: Settings = Depends(get_settings)) -> Me:
    """Own password. Required after the bootstrap sign-in or an administrator's reset. Other sessions are signed out."""
    if settings.auth.mode != "local":
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Sign-in is not enabled")
    repo = SecurityRepository(db)
    user = repo.get_user(principal.user_id)
    if user is None or not verify_password(body.current_password, user.password_hash):
        record_activity(db, "PASSWORD_CHANGE", "FAILED", user_id=principal.user_id, username=principal.username,
                        detail={"reason": "wrong_current_password"})
        db.commit()
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "The current password is not correct.")
    problems = validate_password_policy(body.new_password, settings.session.min_password_length)
    if body.new_password == body.current_password:
        problems.append("must be different from the current password")
    if body.new_password.strip().lower() == user.username.lower():
        problems.append("must not be the user ID")
    if problems:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "New password " + "; ".join(problems) + ".")
    user.password_hash = hash_password(body.new_password)
    user.must_change_password = False
    user.password_changed_at = now_utc()
    user.session_version += 1
    db.flush()
    record_activity(db, "PASSWORD_CHANGE", "SUCCESS", user_id=user.user_id, username=user.username)
    set_session_cookie(response, settings, issue_token(user.user_id, request.app.state.session_secret,
                                                       settings.session.idle_timeout_minutes, user.session_version))
    return _me(repo.load_principal(user.user_id), settings)
