"""Answer with the portal's data: a tool loop on Groq (OpenAI-compatible tool calling).

Per step the model either calls a tool (read_portal / propose_action) or answers. Steps are non-streaming (the gpt-oss
models on Groq make one tool call at a time); the final answer is then sent to the browser in pieces, so it reads the
same as a streamed one. Tool calls are shown to the user as "activity" lines; proposed actions as confirm cards.

Format (Groq docs, tool use): request `tools` + `tool_choice: "auto"`; the reply's `choices[0].message.tool_calls[]`
has `id` and `function.name` / `function.arguments` (a JSON string); the result goes back as a message with
`role: "tool"`, `tool_call_id` and `content`, after the assistant message that holds the tool_calls.
"""

from __future__ import annotations

import json
import logging
from collections.abc import AsyncIterator
from dataclasses import dataclass, field

import httpx

from ai.portal import TOOLS, PortalReader, ReadError, action_card
from ai.providers import Message, ProviderError, Usage, error_for_status
from ai.providers.groq import URL, Groq

log = logging.getLogger("ai")

MAX_STEPS = 5
PIECE = 120                         # characters per "delta" when the final answer is sent


@dataclass
class AgentLog:
    reads: list[str] = field(default_factory=list)          # paths read (no query values: they may hold names)
    failed_reads: int = 0
    actions: list[str] = field(default_factory=list)
    usage_in: int = 0
    usage_out: int = 0


def _label(path: str) -> str:
    p = path.strip().split("?")[0].removeprefix("/api/v1")
    return f"Read {p}"


async def _complete(client: httpx.AsyncClient, model: Groq, messages: list[dict], max_tokens: int,
                    allow_tools: bool = True) -> dict:
    body = {"model": model.model, "messages": messages, "tools": TOOLS, "tool_choice": "auto" if allow_tools else "none",
            "max_completion_tokens": max_tokens, "temperature": 0.2, "stream": False}
    if model.reasoning_effort and model.model.startswith("openai/gpt-oss"):
        body["reasoning_effort"] = model.reasoning_effort
    try:
        r = await client.post(URL, headers={"Authorization": f"Bearer {model.api_key}"}, json=body)
    except httpx.TimeoutException as exc:
        raise ProviderError("groq", "no answer in time", extra={"error": type(exc).__name__}) from exc
    except httpx.HTTPError as exc:
        raise ProviderError("groq", "could not reach the service", extra={"error": type(exc).__name__}) from exc
    if r.status_code >= 400:
        raise error_for_status("groq", r.status_code, r.text)
    return r.json()


async def run(models: list[Groq], system: str, history: list[Message], reader: PortalReader,
              permissions: frozenset[str], max_tokens: int, log_: AgentLog,
              transport: httpx.AsyncBaseTransport | None = None, timeout: float = 60) -> AsyncIterator[tuple[str, dict]]:
    """Yields ("activity", {...}), ("action", {...}), ("meta", {...}), ("delta", {"text"}), ("usage", {...})."""
    convo: list[dict] = [{"role": "system", "content": system}] + [{"role": m.role, "content": m.content} for m in history]
    model_i, step, fallback = 0, 0, None
    async with httpx.AsyncClient(timeout=timeout, transport=transport) as client:
        while True:
            try:
                reply = await _complete(client, models[model_i], convo, max_tokens, allow_tools=step < MAX_STEPS)
            except ProviderError as exc:
                log.warning("ai tool step failed", extra={"model": models[model_i].model, "status": exc.status})
                if model_i + 1 >= len(models):
                    raise
                if fallback is None:
                    fallback = {"from": f"{models[model_i].label} ({models[model_i].model})", "reason": exc.message}
                model_i += 1
                continue                                     # same conversation, next model: nothing is lost
            u = reply.get("usage") or {}
            log_.usage_in += int(u.get("prompt_tokens") or 0)
            log_.usage_out += int(u.get("completion_tokens") or 0)
            msg = ((reply.get("choices") or [{}])[0].get("message")) or {}
            calls = msg.get("tool_calls") or []
            if not calls or step >= MAX_STEPS:
                text = (msg.get("content") or "").strip() or "I could not find an answer in the portal data."
                m = models[model_i]
                yield "meta", {"provider": "groq", "label": m.label, "model": m.model, "fallback": fallback,
                               "data": bool(log_.reads), "reads": len(log_.reads)}
                for i in range(0, len(text), PIECE):
                    yield "delta", {"text": text[i:i + PIECE]}
                yield "usage", {"input_tokens": log_.usage_in, "output_tokens": log_.usage_out}
                return
            step += 1
            convo.append({"role": "assistant", "content": msg.get("content") or "", "tool_calls": calls})
            for call in calls:
                fn = call.get("function") or {}
                name = fn.get("name") or ""
                try:
                    args = json.loads(fn.get("arguments") or "{}")
                except ValueError:
                    args = {}
                cid = call.get("id") or f"call_{step}"
                if name == "read_portal":
                    path = str(args.get("path") or "")
                    yield "activity", {"id": cid, "kind": "read", "label": _label(path), "status": "running"}
                    try:
                        _, result = await reader.read(path, args.get("params") if isinstance(args.get("params"), dict) else None)
                        log_.reads.append(path.split("?")[0])
                        yield "activity", {"id": cid, "kind": "read", "label": _label(path), "status": "done"}
                    except (ReadError, httpx.HTTPError, ValueError) as exc:
                        log_.failed_reads += 1
                        result = f"ERROR: {exc}"
                        yield "activity", {"id": cid, "kind": "read", "label": _label(path), "status": "failed"}
                elif name == "propose_action":
                    try:
                        card = action_card(str(args.get("action") or ""), args, permissions)
                        log_.actions.append(card["action"])
                        yield "action", {"id": cid, **card}
                        result = ("Proposed to the user as a card; it runs only if they click Confirm. "
                                  f"Allowed for this user: {card['allowed']}. Do not say it has run.")
                    except ReadError as exc:
                        result = f"ERROR: {exc}"
                else:
                    result = f"ERROR: unknown tool {name}"
                convo.append({"role": "tool", "tool_call_id": cid, "name": name, "content": result})
