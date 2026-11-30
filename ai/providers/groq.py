"""Groq (Quick Assist): OpenAI-compatible chat completions, streamed as SSE ending with `data: [DONE]`.

Docs: https://console.groq.com/docs/openai - POST https://api.groq.com/openai/v1/chat/completions
"""

from __future__ import annotations

from collections.abc import AsyncIterator

import httpx

from ai.providers import Message, ProviderError, Usage
from ai.providers.http import open_stream, sse_json

NAME = "groq"
LABEL = "Quick Assist"
URL = "https://api.groq.com/openai/v1/chat/completions"


class Groq:
    name = NAME
    label = LABEL

    def __init__(self, api_key: str, model: str, *, reasoning_effort: str | None = None) -> None:
        self.api_key, self.model, self.reasoning_effort = api_key, model, reasoning_effort

    async def stream(self, client: httpx.AsyncClient, system: str, messages: list[Message],
                     max_tokens: int) -> AsyncIterator[str | Usage]:
        body: dict = {
            "model": self.model,
            "messages": [{"role": "system", "content": system}]
                        + [{"role": m.role, "content": m.content} for m in messages],
            "stream": True,
            "max_completion_tokens": max_tokens,
            "temperature": 0.3,
        }
        if self.reasoning_effort and self.model.startswith("openai/gpt-oss"):
            body["reasoning_effort"] = self.reasoning_effort
        headers = {"Authorization": f"Bearer {self.api_key}"}
        usage = Usage()
        async with open_stream(client, NAME, URL, headers=headers, body=body) as response:
            async for chunk in sse_json(response, NAME):
                if chunk.get("error"):
                    raise ProviderError(NAME, "the service reported an error", extra={"error": str(chunk["error"])[:300]})
                for choice in chunk.get("choices") or []:
                    text = (choice.get("delta") or {}).get("content")
                    if text:
                        yield text
                u = chunk.get("usage") or (chunk.get("x_groq") or {}).get("usage")
                if u:
                    usage = Usage(u.get("prompt_tokens"), u.get("completion_tokens"))
        yield usage
