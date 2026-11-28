"""Backend-only authentication manager for Pocket HRMS APIs."""

from __future__ import annotations

import os
from typing import Mapping

from core.config import load_dotenv_if_present
from integrations.pockethrms.errors import PocketHRMSAuthError

ENV_TOKEN_KEY = "POCKET_HRMS_AUTH_TOKEN"


class AuthenticationManager:
    """Resolves POCKET_HRMS_AUTH_TOKEN safely without ever exposing it in logs, repr, or errors."""

    def __init__(self, token: str | None = None, env: Mapping[str, str] | None = None) -> None:
        if token is not None:
            raw = token.strip()
        else:
            if env is None:
                load_dotenv_if_present()
                env = os.environ
            raw = (env.get(ENV_TOKEN_KEY) or "").strip()
        self._token = raw

    def __repr__(self) -> str:
        return f"AuthenticationManager(configured={self.is_configured})"

    __str__ = __repr__

    @property
    def is_configured(self) -> bool:
        return bool(self._token)

    def headers(self) -> dict[str, str]:
        """Pocket HRMS requires the raw token directly in the Authorization header (not Bearer)."""
        if not self._token:
            raise PocketHRMSAuthError(
                f"{ENV_TOKEN_KEY} is not configured on the server.",
                status_code=None,
            )
        return {"Authorization": self._token}

    def redact(self, text: str) -> str:
        if not text or not self._token:
            return text
        return text.replace(self._token, "[REDACTED]")
