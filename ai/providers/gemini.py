"""Google Gemini (Deep Analyst): REST streamGenerateContent with `alt=sse`.

Called over plain HTTPS with the httpx the app already uses: the official `google-genai` SDK would add 15 packages
(cryptography, requests, google-auth, ...) to the production server. This class is the only place to change to use it.
Docs: https://ai.google.dev/api/generate-content
"""

from __future__ import annotations

from collections.abc import AsyncIterator

import httpx

from ai.providers import Message, ProviderError, Usage
from ai.providers.http import open_stream, sse_json

NAME = "gemini"
LABEL = "Deep Analyst"
BASE = "https://generativelanguage.googleapis.com/v1beta/models"


class Gemini:
    name = NAME
    label = LABEL

    def __init__(self, api_key: str, model: str) -> None:
        self.api_key, self.model = api_key, model

    async def stream(self, client: httpx.AsyncClient, system: str, messages: list[Message],
                     max_tokens: int) -> AsyncIterator[str | Usage]:
        body = {
            "systemInstruction": {"parts": [{"text": system}]},
            "contents": [{"role": "model" if m.role == "assistant" else "user", "parts": [{"text": m.content}]}
                         for m in messages],
            "generationConfig": {"maxOutputTokens": max_tokens, "temperature": 0.4},
        }
        url = f"{BASE}/{self.model}:streamGenerateContent?alt=sse"
        headers = {"x-goog-api-key": self.api_key}           # header, never in the URL (URLs end up in logs)
        usage = Usage()
        async with open_stream(client, NAME, url, headers=headers, body=body) as response:
            async for chunk in sse_json(response, NAME):
                if chunk.get("error"):
                    raise ProviderError(NAME, "the service reported an error", extra={"error": str(chunk["error"])[:300]})
                feedback = chunk.get("promptFeedback") or {}
                if feedback.get("blockReason"):
                    raise ProviderError(NAME, "the request was blocked by the provider's safety filter",
                                        extra={"reason": feedback["blockReason"]})
                for cand in chunk.get("candidates") or []:
                    for part in (cand.get("content") or {}).get("parts") or []:
                        if part.get("text") and not part.get("thought"):
                            yield part["text"]
                u = chunk.get("usageMetadata")
                if u:
                    usage = Usage(u.get("promptTokenCount"), u.get("candidatesTokenCount"))
        yield usage
