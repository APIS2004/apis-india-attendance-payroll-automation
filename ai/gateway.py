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


def chain(ai: AiSection, mode: str) -> list:
    """Who is asked, in order: the mode's provider (main model, then its fallback model), then the other provider the
    same way. A rate limit or overload on one model often leaves the other model of the same provider free."""
    out = []
    for p in order(mode, providers(ai)):
        out.append(p)
        backup = ai.groq_fallback_model if p.name == "groq" else ai.gemini_fallback_model
        if backup and backup != p.model:
            out.append(Groq(p.api_key, backup, reasoning_effort=p.reasoning_effort) if p.name == "groq"
                       else Gemini(p.api_key, backup))
    return out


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


HEARTBEAT_S = 15.0


async def numbered(stream: AsyncIterator[str], heartbeat: float = HEARTBEAT_S) -> AsyncIterator[str]:
    """Give each event an `id:` (1, 2, ...) and send a comment line (`: ping`) when nothing was sent for `heartbeat`
    seconds, so proxies keep a slow answer open. Clients ignore both (SSE format); the ids let a client say how far it
    got. A heartbeat never cancels the pending step."""
    n = 0
    it = stream.__aiter__()
    pending = None
    try:
        while True:
            if pending is None:
                pending = asyncio.ensure_future(it.__anext__())
            done, _ = await asyncio.wait({pending}, timeout=heartbeat)
            if not done:
                yield ": ping\n\n"
                continue
            task, pending = pending, None
            try:
                chunk = task.result()
            except StopAsyncIteration:
                return
            if chunk.startswith("event:"):
                n += 1
                yield f"id: {n}\n{chunk}"
            else:
                yield chunk
    finally:
        if pending is not None:
            pending.cancel()
        aclose = getattr(it, "aclose", None)
        if aclose is not None:
            await aclose()


async def chat(ai: AiSection, mode: str, system: str, messages: list[Message], *, masked: dict[str, int],
               references: list[str], outcome: Outcome, transport: httpx.AsyncBaseTransport | None = None,
               extra_meta: dict | None = None) -> AsyncIterator[str]:
    candidates = chain(ai, mode)
    max_tokens = ai.quick_max_output_tokens if mode == "quick" else ai.max_output_tokens
    if not candidates:
        outcome.error = "not_configured"
        yield sse("error", {"code": "not_configured", "message": "No AI provider is configured on the server."})
        return
    timeout = httpx.Timeout(connect=ai.connect_timeout_seconds, read=ai.first_token_timeout_seconds,
                            write=ai.connect_timeout_seconds, pool=ai.connect_timeout_seconds)
    fallback: dict | None = None
    async with httpx.AsyncClient(timeout=timeout, transport=transport) as client:
        for provider in candidates:
            stream = provider.stream(client, system, messages, max_tokens)
            try:
                first = await asyncio.wait_for(anext(stream), timeout=ai.first_token_timeout_seconds)
            except (ProviderError, asyncio.TimeoutError, StopAsyncIteration) as exc:
                await stream.aclose()
                reason = exc.message if isinstance(exc, ProviderError) else "no answer in time"
                log.warning("ai provider failed before answering", extra={
                    "provider": provider.name, "status": getattr(exc, "status", None), "detail": getattr(exc, "extra", {})})
                if fallback is None:
                    fallback = {"from": f"{provider.label} ({provider.model})", "reason": reason}
                    outcome.fallback_from = f"{provider.name}:{provider.model}"
                continue

            outcome.provider, outcome.model = provider.name, provider.model
            yield sse("meta", {"provider": provider.name, "label": provider.label, "model": provider.model,
                               "fallback": fallback if outcome.fallback_from else None, "masked": masked,
                               "references": references, **(extra_meta or {})})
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
