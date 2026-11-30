"""One stream for the browser, whichever provider answers.

Server-sent events, in this order:
    event: meta    {"provider", "label", "model", "fallback": null | {"from", "reason"}, "masked": {...}, "references": [...]}
    event: delta   {"text": "..."}                       (many)
    event: done    {"provider", "usage": {"input_tokens", "output_tokens"}}
or, instead of done:
    event: error   {"code", "message"}

Failover: Quick Assist asks Groq first, Deep Analyst asks Gemini first. If the first provider fails or sends nothing
within `first_token_timeout_seconds`, the other one is asked and `meta.fallback` says so. Once words have been sent,
a failure ends the answer with an error event: switching providers half-way would mix two answers.
"""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import AsyncIterator
from dataclasses import dataclass, field

import httpx

from ai.providers import Message, ProviderError, Usage
from ai.providers.gemini import Gemini
from ai.providers.groq import Groq
from core.config import AiSection

log = logging.getLogger("ai")

MODES = ("quick", "deep")


def providers(ai: AiSection) -> dict[str, Groq | Gemini]:
    """The providers that have a key, by name."""
    out: dict[str, Groq | Gemini] = {}
    if ai.groq_api_key and ai.groq_api_key.get_secret_value():
        out["groq"] = Groq(ai.groq_api_key.get_secret_value(), ai.groq_model, reasoning_effort=ai.groq_reasoning_effort)
    if ai.gemini_api_key and ai.gemini_api_key.get_secret_value():
        out["gemini"] = Gemini(ai.gemini_api_key.get_secret_value(), ai.gemini_model)
    return out


def order(mode: str, available: dict) -> list:
    names = ["groq", "gemini"] if mode == "quick" else ["gemini", "groq"]
    return [available[n] for n in names if n in available]


@dataclass
class Outcome:
    """What happened, for the audit log (never the question or the answer)."""
    provider: str | None = None
    model: str | None = None
    fallback_from: str | None = None
    usage: Usage = field(default_factory=Usage)
    chars_out: int = 0
    error: str | None = None
    stopped: bool = False


def sse(event: str, data: dict) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


async def chat(ai: AiSection, mode: str, system: str, messages: list[Message], *, masked: dict[str, int],
               references: list[str], outcome: Outcome, transport: httpx.AsyncBaseTransport | None = None) -> AsyncIterator[str]:
    candidates = order(mode, providers(ai))
    if not candidates:
        outcome.error = "not_configured"
        yield sse("error", {"code": "not_configured", "message": "No AI provider is configured on the server."})
        return
    timeout = httpx.Timeout(connect=ai.connect_timeout_seconds, read=ai.first_token_timeout_seconds,
                            write=ai.connect_timeout_seconds, pool=ai.connect_timeout_seconds)
    fallback: dict | None = None
    async with httpx.AsyncClient(timeout=timeout, transport=transport) as client:
        for provider in candidates:
            stream = provider.stream(client, system, messages, ai.max_output_tokens)
            try:
                first = await asyncio.wait_for(anext(stream), timeout=ai.first_token_timeout_seconds)
            except (ProviderError, asyncio.TimeoutError, StopAsyncIteration) as exc:
                await stream.aclose()
                reason = exc.message if isinstance(exc, ProviderError) else "no answer in time"
                log.warning("ai provider failed before answering", extra={
                    "provider": provider.name, "status": getattr(exc, "status", None), "detail": getattr(exc, "extra", {})})
                fallback = {"from": provider.label, "reason": reason}
                outcome.fallback_from = provider.name
                continue

            outcome.provider, outcome.model = provider.name, provider.model
            yield sse("meta", {"provider": provider.name, "label": provider.label, "model": provider.model,
                               "fallback": fallback if outcome.fallback_from else None, "masked": masked,
                               "references": references})
            try:
                item = first
                while True:
                    if isinstance(item, Usage):
                        outcome.usage = item
                    elif item:
                        outcome.chars_out += len(item)
                        yield sse("delta", {"text": item})
                    item = await anext(stream)
            except StopAsyncIteration:
                pass
            except ProviderError as exc:
                log.warning("ai provider failed while answering", extra={"provider": provider.name, "detail": exc.extra})
                outcome.error = "interrupted"
                yield sse("error", {"code": "interrupted",
                                    "message": f"{provider.label} stopped part-way ({exc.message}). Try again."})
                return
            finally:
                await stream.aclose()
            yield sse("done", {"provider": provider.name, "usage": {"input_tokens": outcome.usage.input_tokens,
                                                                     "output_tokens": outcome.usage.output_tokens}})
            return

    outcome.error = "unavailable"
    yield sse("error", {"code": "unavailable",
                        "message": "Neither AI service answered just now. Please try again in a minute."})
