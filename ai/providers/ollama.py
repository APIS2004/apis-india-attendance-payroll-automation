"""Ollama (the local model, blueprint 10.6): chat with tools for the data route, and embeddings for search.

Docs (github.com/ollama/ollama, docs/api.md):
    POST /api/chat   {"model", "messages", "tools", "stream", "options"}; with "stream": false one JSON object whose
                     `message` has `content` and `tool_calls[].function.name` / `.arguments` (an object, not text);
                     counts in `prompt_eval_count`, `eval_count`. A tool result goes back as
                     {"role": "tool", "content": ..., "tool_name": ...}. With "stream": true: one JSON object per line,
                     the last with "done": true.
    POST /api/embed  {"model", "input": [texts]} -> {"embeddings": [[...], ...]}
    GET  /api/tags   installed models;  GET /api/version
Default address http://localhost:11434. Nothing here leaves the server.

The class exposes the same `name`, `label`, `model` as Groq, so the agent loop and the gateway can hold either.
"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator

import httpx

from ai.providers import Message, ProviderError, Usage, error_for_status

NAME = "ollama"
LABEL = "APISIQ local"
DEFAULT_URL = "http://localhost:11434"


class Ollama:
    name = NAME
    label = LABEL
    api_key = ""                    # the agent loop reads it for Groq; Ollama has none
    reasoning_effort = None

    def __init__(self, model: str, base_url: str = DEFAULT_URL, *, num_ctx: int | None = None) -> None:
        self.model, self.base_url, self.num_ctx = model, base_url.rstrip("/"), num_ctx

    def _options(self, temperature: float, max_tokens: int) -> dict:
        opts: dict = {"temperature": temperature, "num_predict": max_tokens}
        if self.num_ctx:
            opts["num_ctx"] = self.num_ctx
        return opts

    async def stream(self, client: httpx.AsyncClient, system: str, messages: list[Message],
                     max_tokens: int) -> AsyncIterator[str | Usage]:
        """Plain text answer, streamed (NDJSON), for routes without tools."""
        body = {"model": self.model, "stream": True, "options": self._options(0.3, max_tokens),
                "messages": [{"role": "system", "content": system}]
                            + [{"role": m.role, "content": m.content} for m in messages]}
        usage = Usage()
        try:
            async with client.stream("POST", f"{self.base_url}/api/chat", json=body) as r:
                if r.status_code >= 400:
                    raise error_for_status(NAME, r.status_code, (await r.aread()).decode("utf-8", "replace"))
                async for line in r.aiter_lines():
                    if not line.strip():
                        continue
                    chunk = json.loads(line)
                    if chunk.get("error"):
                        raise ProviderError(NAME, "the local model reported an error",
                                            extra={"error": str(chunk["error"])[:300]})
                    text = (chunk.get("message") or {}).get("content")
                    if text:
                        yield text
                    if chunk.get("done"):
                        usage = Usage(chunk.get("prompt_eval_count"), chunk.get("eval_count"))
        except httpx.TimeoutException as exc:
            raise ProviderError(NAME, "no answer in time", extra={"error": type(exc).__name__}) from exc
        except httpx.HTTPError as exc:
            raise ProviderError(NAME, "could not reach the local model", extra={"error": type(exc).__name__}) from exc
        yield usage


def to_ollama_messages(convo: list[dict]) -> list[dict]:
    """The agent's OpenAI-shaped conversation in Ollama's shape (tool arguments as objects, tool results by name)."""
    out: list[dict] = []
    for m in convo:
        if m.get("role") == "tool":
            out.append({"role": "tool", "content": m.get("content") or "", "tool_name": m.get("name") or ""})
            continue
        msg = {"role": m["role"], "content": m.get("content") or ""}
        calls = []
        for c in m.get("tool_calls") or []:
            fn = c.get("function") or {}
            args = fn.get("arguments")
            if isinstance(args, str):
                try:
                    args = json.loads(args or "{}")
                except ValueError:
                    args = {}
            calls.append({"function": {"name": fn.get("name") or "", "arguments": args or {}}})
        if calls:
            msg["tool_calls"] = calls
        out.append(msg)
    return out


async def complete(client: httpx.AsyncClient, model: Ollama, convo: list[dict], tools: list, max_tokens: int,
                   allow_tools: bool = True) -> dict:
    """One tool-loop step; the answer in the OpenAI shape the agent loop reads."""
    body = {"model": model.model, "stream": False, "messages": to_ollama_messages(convo),
            "options": model._options(0.1, max_tokens)}
    if allow_tools:
        body["tools"] = tools
    try:
        r = await client.post(f"{model.base_url}/api/chat", json=body)
    except httpx.TimeoutException as exc:
        raise ProviderError(NAME, "no answer in time", extra={"error": type(exc).__name__}) from exc
    except httpx.HTTPError as exc:
        raise ProviderError(NAME, "could not reach the local model", extra={"error": type(exc).__name__}) from exc
    if r.status_code >= 400:
        raise error_for_status(NAME, r.status_code, r.text)
    data = r.json()
    msg = data.get("message") or {}
    calls = [{"id": f"call_{i}", "type": "function",
              "function": {"name": (c.get("function") or {}).get("name") or "",
                           "arguments": json.dumps((c.get("function") or {}).get("arguments") or {})}}
             for i, c in enumerate(msg.get("tool_calls") or [])]
    return {"choices": [{"message": {"content": msg.get("content") or "", "tool_calls": calls or None}}],
            "usage": {"prompt_tokens": data.get("prompt_eval_count") or 0,
                      "completion_tokens": data.get("eval_count") or 0},
            "timing": {"total_ns": data.get("total_duration"), "eval_ns": data.get("eval_duration")}}


class Embedder:
    """POST /api/embed. Synchronous (the index command and the outbox worker are not async)."""

    def __init__(self, model: str, base_url: str = DEFAULT_URL, *, timeout: float = 120,
                 transport: httpx.BaseTransport | None = None) -> None:
        self.model, self.base_url = model, base_url.rstrip("/")
        self._client = httpx.Client(timeout=timeout, transport=transport)

    def embed(self, texts: list[str]) -> list[list[float]]:
        try:
            r = self._client.post(f"{self.base_url}/api/embed", json={"model": self.model, "input": texts})
        except httpx.HTTPError as exc:
            raise ProviderError(NAME, "could not reach the local model", extra={"error": type(exc).__name__}) from exc
        if r.status_code >= 400:
            raise error_for_status(NAME, r.status_code, r.text)
        vectors = r.json().get("embeddings") or []
        if len(vectors) != len(texts):
            raise ProviderError(NAME, "the embedding answer has the wrong number of vectors")
        return vectors

    def close(self) -> None:
        self._client.close()
