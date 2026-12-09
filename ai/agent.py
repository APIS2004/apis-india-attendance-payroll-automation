"""Answer with the portal's data: a tool loop on Groq (OpenAI-compatible tool calling).

Per step the model either calls a read-only tool (fixed lookups, describe_tables, query_data, read_portal) or answers.
Steps are non-streaming (the gpt-oss models on Groq make one tool call at a time); the final answer is then sent to the
browser in pieces, so it reads the same as a streamed one. Tool calls are shown to the user as "activity" lines.
APISIQ has no tool that writes, runs a job or sends an email. Before the answer goes out its figures are checked
against the tool results (ai/grounding.py) and the result travels in the "meta" event.

Format (Groq docs, tool use): request `tools` + `tool_choice: "auto"`; the reply's `choices[0].message.tool_calls[]`
has `id` and `function.name` / `function.arguments` (a JSON string); the result goes back as a message with
`role: "tool"`, `tool_call_id` and `content`, after the assistant message that holds the tool_calls.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, field

import httpx

from ai import grounding
from ai.catalog import DESCRIBE_TOOL
from ai.dataquery import QUERY_TOOL, QueryError
from ai.portal import TOOLS, PortalReader, ReadError
from ai.providers import Message, ProviderError, Usage, error_for_status
from ai.providers.groq import URL, Groq

log = logging.getLogger("ai")

MAX_STEPS = 6
NUDGE = ("Your answer states people, codes or figures, but you looked nothing up in this answer. Look them up with a "
         "tool now and answer from what it returns, or answer without any data you did not look up.")
_TABLE_ROW = re.compile(r"(?m)^\|.*\d.*\|\s*$")


def invents_data(text: str) -> bool:
    """Data written without a lookup: an employee code, a table row with numbers, or a figure above ten."""
    if grounding._CODE.search(text) or len(_TABLE_ROW.findall(text)) >= 2:
        return True
    return any(not (abs(v) <= 10 and float(v).is_integer()) for _, v in grounding.numbers(text))


PIECE = 120                        # characters per "delta" when the final answer is sent
MAX_WAIT_S = 25                     # a rate limit asking to wait this long or less is waited out, once per step
CONVO_BUDGET = 20_000               # characters; above it older tool results are shortened (Groq "request too large")


_FIXED_LABELS = {"get_headcount": "Count employees", "get_attendance": "Read the day's punches",
                 "get_leave": "Count leave and on-duty days", "get_pay_summary": "Read salary totals",
                 "get_sync_status": "Check data sources", "get_data_issues": "Check data issues",
                 "calculate": "Calculate", "find_employee": "Find the person", "employee_profile": "Read the profile",
                 "ho_day": "Read the Head Office day", "sales_day": "Read the Field Sales day",
                 "mail_status": "Check the daily emails", "month_end": "Check month-end",
                 "routing": "Read the routing master", "data_freshness": "Check how current the data is"}
MAX_EVIDENCE = 60_000               # characters of tool results kept for the figure check (memory only, never stored)


@dataclass
class AgentLog:
    reads: list[str] = field(default_factory=list)          # paths read (no query values: they may hold names)
    failed_reads: int = 0
    queries: int = 0
    failed_queries: int = 0
    usage_in: int = 0
    usage_out: int = 0
    tools: list[str] = field(default_factory=list)          # fixed tools called (names only)
    failed_tools: int = 0
    described: int = 0
    evidence: list[str] = field(default_factory=list)       # tool results of this answer, for the figure check only
    grounding: dict = field(default_factory=dict)

    def keep(self, result: str) -> None:
        if sum(len(e) for e in self.evidence) < MAX_EVIDENCE:
            self.evidence.append(result)


def provenance(result: str) -> dict:
    """The "source" and "as_of" lines a module lookup ends with (ai/tools.py), for the answer's evidence panel."""
    out = {}
    for line in (result or "").splitlines()[-4:]:
        key, _, value = line.partition("\t")
        if key in ("source", "as_of") and value:
            out[key] = value[:120]
    return out


def _rows(result: str) -> int | None:
    m = re.match(r"(\d+) row", result or "")
    return int(m.group(1)) if m else None


def _label(path: str) -> str:
    p = path.strip().split("?")[0].removeprefix("/api/v1")
    return f"Read {p}"


def _wait_seconds(exc: ProviderError) -> float | None:
    """Groq's 429 says how long to wait ("Please try again in 15.96s" / "in 1m2.5s")."""
    m = re.search(r"try again in (?:(\d+)m)?([\d.]+)s", str((exc.extra or {}).get("body", "")))
    if not m:
        return None
    return int(m.group(1) or 0) * 60 + float(m.group(2))


def _shrink(convo: list[dict], keep_last: int = 1, limit: int = 700) -> bool:
    """Shorten older tool results (the newest `keep_last` stay whole). True if anything changed."""
    tools = [m for m in convo if m.get("role") == "tool"]
    changed = False
    for m in tools[:-keep_last] if keep_last else tools:
        if len(m["content"]) > limit:
            m["content"] = m["content"][:limit] + " ...[shortened: already used above]"
            changed = True
    return changed


def _size(convo: list[dict]) -> int:
    return sum(len(str(m.get("content") or "")) + len(json.dumps(m.get("tool_calls") or "")) for m in convo)


async def _complete(client: httpx.AsyncClient, model: Groq, messages: list[dict], max_tokens: int,
                    allow_tools: bool = True, tools: list | None = None) -> dict:
    if getattr(model, "name", "groq") == "ollama":      # the local model (Phase 5): its own wire format
        from ai.providers import ollama
        return await ollama.complete(client, model, messages, tools or TOOLS, max_tokens, allow_tools)
    body = {"model": model.model, "messages": messages, "tools": tools or TOOLS,
            "tool_choice": "auto" if allow_tools else "none",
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
              transport: httpx.AsyncBaseTransport | None = None, timeout: float = 60,
              query: Callable[[str], str] | None = None,
              fixed: Callable[[str, dict], str] | None = None,
              describe: Callable[[list], str] | None = None) -> AsyncIterator[tuple[str, dict]]:
    """Yields ("activity", {...}), ("meta", {...}), ("delta", {"text"}), ("usage", {...}).
    `query` runs read-only SQL for the user (ai/dataquery.py), `describe` lists a table's columns (ai/catalog.py);
    without them only read_portal is offered. `permissions` is kept for callers; every tool checks its own."""
    convo: list[dict] = [{"role": "system", "content": system}] + [{"role": m.role, "content": m.content} for m in history]
    tools = list(TOOLS)
    if query:
        tools = ([DESCRIBE_TOOL] if describe else []) + tools + [QUERY_TOOL]
    if fixed is not None:                          # APISIQ fixed tools first: exact figures from tested queries
        from ai import tools as fixed_tools
        tools = fixed_tools.TOOL_SPECS + tools
    fixed_names = {t["function"]["name"] for t in tools} - {"read_portal", "query_data", "describe_tables"}
    model_i, step, fallback, waited_step, shrunk_step, retried_step = 0, 0, None, -1, -1, -1
    nudged = fixed is None and query is None             # with no data tools there is nothing to look up
    async with httpx.AsyncClient(timeout=timeout, transport=transport) as client:
        while True:
            if _size(convo) > CONVO_BUDGET:
                _shrink(convo)
            try:
                reply = await _complete(client, models[model_i], convo, max_tokens, allow_tools=step < MAX_STEPS,
                                        tools=tools)
            except ProviderError as exc:
                log.warning("ai tool step failed", extra={"model": models[model_i].model, "status": exc.status})
                wait = _wait_seconds(exc) if exc.status == 429 else None
                if wait is not None and wait <= MAX_WAIT_S and waited_step != step:
                    waited_step = step                   # a short per-minute limit: wait it out instead of failing
                    wid = f"wait-{step}"
                    yield "activity", {"id": wid, "kind": "wait", "label": f"Groq is busy - waiting {wait:.0f} s",
                                       "status": "running"}
                    await asyncio.sleep(wait + 0.5)
                    yield "activity", {"id": wid, "kind": "wait", "label": f"Groq is busy - waited {wait:.0f} s",
                                       "status": "done"}
                    continue
                if (exc.status == 400 and retried_step != step
                        and "tool_use_failed" in str((exc.extra or {}).get("body", ""))):
                    retried_step = step                  # the model wrote a malformed tool call: ask it once more
                    continue
                if exc.status == 413 and shrunk_step != step and _shrink(convo, keep_last=0, limit=400):
                    shrunk_step = step                   # request too large: shorten what was read and try again
                    continue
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
                looked_up = bool(log_.reads or log_.queries or log_.tools)
                if not looked_up and not nudged and step < MAX_STEPS and invents_data(text):
                    # live test 09-Dec-2026: the fallback model wrote a table of "late comers" with codes and minutes
                    # without looking anything up. Ask once for the lookup; the figure check below runs either way.
                    nudged = True
                    convo.append({"role": "assistant", "content": text})
                    convo.append({"role": "user", "content": NUDGE})
                    continue
                log_.grounding = grounding.check(text, log_.evidence).as_dict() if (looked_up or nudged) else {}
                yield "meta", {"provider": getattr(m, "name", "groq"), "label": m.label, "model": m.model, "fallback": fallback,
                               "data": looked_up, "reads": len(log_.reads) + log_.queries + len(log_.tools),
                               "grounding": log_.grounding}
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
                elif name == "query_data" and query is not None:
                    sql = str(args.get("sql") or "").strip()
                    label = "Query " + re.sub(r"\s+", " ", sql)[:70] + ("..." if len(sql) > 70 else "")
                    yield "activity", {"id": cid, "kind": "query", "label": label, "status": "running"}
                    try:
                        result = await asyncio.to_thread(query, sql)
                        log_.queries += 1
                        yield "activity", {"id": cid, "kind": "query", "label": label, "status": "done",
                                           "rows": _rows(result)}
                    except QueryError as exc:
                        log_.failed_queries += 1
                        result = f"ERROR: {exc}"
                        yield "activity", {"id": cid, "kind": "query", "label": label, "status": "failed"}
                elif name == "describe_tables" and describe is not None:
                    names = args.get("tables") or args.get("table") or []
                    label = "Look up columns"
                    yield "activity", {"id": cid, "kind": "tool", "label": label, "status": "running"}
                    try:
                        result = await asyncio.to_thread(describe, names if isinstance(names, list) else [names])
                        log_.described += 1
                        yield "activity", {"id": cid, "kind": "tool", "label": label, "status": "done"}
                    except Exception as exc:          # a database error: the model is told, not the user
                        result = f"ERROR: {exc}"
                        yield "activity", {"id": cid, "kind": "tool", "label": label, "status": "failed"}
                elif fixed is not None and name in fixed_names:
                    label = _FIXED_LABELS.get(name, name)
                    yield "activity", {"id": cid, "kind": "tool", "label": label, "status": "running"}
                    try:
                        result = await asyncio.to_thread(fixed, name, args)
                        log_.tools.append(name)
                        yield "activity", {"id": cid, "kind": "tool", "label": label, "status": "done",
                                           "tool": name, **provenance(result)}
                    except Exception as exc:          # ToolError, or a database error: the model is told, not the user
                        log_.failed_tools += 1
                        result = f"ERROR: {exc}"
                        yield "activity", {"id": cid, "kind": "tool", "label": label, "status": "failed"}
                else:
                    result = f"ERROR: unknown tool {name}. APISIQ can only read; it cannot run jobs or send emails."
                if name != "describe_tables" and not result.startswith("ERROR"):
                    log_.keep(result)
                convo.append({"role": "tool", "tool_call_id": cid, "name": name, "content": result})
