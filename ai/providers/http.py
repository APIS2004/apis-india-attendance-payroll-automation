"""Shared plumbing: read a provider's server-sent-event stream line by line, map transport failures to ProviderError."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import httpx

from ai.providers import ProviderError, error_for_status


@asynccontextmanager
async def open_stream(client: httpx.AsyncClient, provider: str, url: str, *, headers: dict, body: dict):
    """POST and hold the streamed response; an HTTP error becomes a ProviderError before any text is read."""
    try:
        async with client.stream("POST", url, headers=headers, json=body) as response:
            if response.status_code >= 400:
                raw = (await response.aread()).decode("utf-8", errors="replace")
                raise error_for_status(provider, response.status_code, raw)
            yield response
    except httpx.TimeoutException as exc:
        raise ProviderError(provider, "no answer in time", extra={"error": type(exc).__name__}) from exc
    except httpx.HTTPError as exc:
        raise ProviderError(provider, "could not reach the service", extra={"error": type(exc).__name__}) from exc


async def sse_json(response: httpx.Response, provider: str) -> AsyncIterator[dict]:
    """Each `data:` line as JSON. Stops at `data: [DONE]` (Groq) or at the end of the stream (Gemini)."""
    try:
        async for line in response.aiter_lines():
            if not line.startswith("data:"):
                continue
            data = line[5:].strip()
            if not data:
                continue
            if data == "[DONE]":
                return
            try:
                yield json.loads(data)
            except ValueError:
                continue
    except httpx.TimeoutException as exc:
        raise ProviderError(provider, "the answer stopped arriving", extra={"error": type(exc).__name__}) from exc
    except httpx.HTTPError as exc:
        raise ProviderError(provider, "the connection was lost", extra={"error": type(exc).__name__}) from exc
