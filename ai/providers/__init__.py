"""The two AI providers behind one interface: `stream(system, messages)` yields text chunks and finally a Usage."""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class Message:
    role: str            # "user" or "assistant"
    content: str


@dataclass
class Usage:
    input_tokens: int | None = None
    output_tokens: int | None = None


@dataclass
class ProviderError(Exception):
    """A provider call failed (rate limit, timeout, outage, refused key or model). Before the first word the gateway then
    tries the other provider; after it, the answer stops with an error."""

    provider: str
    message: str
    status: int | None = None
    extra: dict = field(default_factory=dict)

    def __str__(self) -> str:
        return f"{self.provider}: {self.message}" + (f" (HTTP {self.status})" if self.status else "")


def error_for_status(provider: str, status: int, body: str) -> ProviderError:
    """Map an HTTP error to a ProviderError. The body is kept only in `extra` for the log; never shown to users."""
    if status in (401, 403):
        message = "the API key was refused"
    elif status == 429:
        message = "rate limit or quota reached"
    elif status == 404:
        message = "the model was not found (check the model name in settings)"
    elif status == 400:
        message = "the request was refused"
    else:
        message = "the service is unavailable"
    return ProviderError(provider, message, status=status, extra={"body": body[:500]})
