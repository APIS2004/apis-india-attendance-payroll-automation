"""HR Assistant API (USE_AI). The browser never sees an AI key: it talks to these routes only.

    GET  /api/v1/ai/status   is it switched on, which providers and models, today's use against the daily limit
    POST /api/v1/ai/chat     streams one answer as server-sent events (format: ai/gateway.py; with portal data also
                             "activity" lines for each read and "action" cards, see ai/agent.py)

Routes (ai/route.py picks one in Auto mode):
    quick  Groq. With ai.data_access it reads the portal AS THE SIGNED-IN USER (ai/portal.py, read-only, the user's own
           permissions) and proposes automation actions that the user confirms in the browser.
    deep   Gemini, for drafting and long analysis. It never receives portal data: earlier answers built from portal
           data are withheld from it.

Every question is audited (route, provider, model, token counts, pages read, actions proposed) - never its text or
the answer.
"""

from __future__ import annotations

from datetime import datetime, time, timezone
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ai import agent, context, dataquery, gateway, portal, prompts, redact
from ai import route as ai_route
from ai.providers import Message
from api.deps import get_db, get_settings, require
from core.config import Settings
from core.timeutils import IST, today_ist
from database.connection import session_scope
from database.models.audit import UserActivityLog
from security.audit import record_activity
from security.permissions import Perm, Principal

router = APIRouter(prefix="/ai", tags=["hr-assistant"])
ACTION = "AI_CHAT"


class ChatMessage(BaseModel):
    model_config = ConfigDict(extra="forbid")
    role: Literal["user", "assistant"]
    content: str = Field(min_length=1, max_length=100_000)
    data: bool = False                                   # an earlier answer built from portal data


class ChatIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    mode: Literal["auto", "quick", "deep"] = "auto"
    messages: list[ChatMessage] = Field(min_length=1, max_length=200)
    page: str | None = Field(None, max_length=64)        # slug of the page the user has open (context, no data)


def _used_today(db: Session, principal: Principal) -> int:
    start = datetime.combine(today_ist(), time.min, tzinfo=IST).astimezone(timezone.utc)
    return db.scalar(select(func.count()).select_from(UserActivityLog).where(
        UserActivityLog.action == ACTION, UserActivityLog.username == principal.username,
        UserActivityLog.occurred_at >= start)) or 0


@router.get("/status")
def ai_status(principal: Principal = Depends(require(Perm.USE_AI)), settings: Settings = Depends(get_settings),
              db: Session = Depends(get_db)) -> dict:
    ai = settings.ai
    configured = gateway.providers(ai)
    return {
        "enabled": ai.enabled and bool(configured),
        "switched_on": ai.enabled,
        "providers": [
            {"name": "groq", "label": "Quick Assist", "model": ai.groq_model, "configured": "groq" in configured},
            {"name": "gemini", "label": "Deep Analyst", "model": ai.gemini_model, "configured": "gemini" in configured},
        ],
        "data_access": ai.data_access and "groq" in configured,
        "daily_limit": ai.daily_requests_per_user,
        "used_today": _used_today(db, principal),
    }


@router.post("/chat")
def ai_chat(body: ChatIn, request: Request, principal: Principal = Depends(require(Perm.USE_AI)),
            settings: Settings = Depends(get_settings), db: Session = Depends(get_db)) -> StreamingResponse:
    ai = settings.ai
    if not ai.enabled or not gateway.providers(ai):
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "The HR Assistant is not switched on.")
    if body.messages[-1].role != "user":
        raise HTTPException(422, "The last message must be the question.")
    too_long = next((m for m in body.messages if len(m.content) > ai.max_message_chars), None)
    if too_long:
        raise HTTPException(422, f"A message is longer than {ai.max_message_chars:,} characters. Shorten it and try again.")
    if _used_today(db, principal) >= ai.daily_requests_per_user:
        raise HTTPException(429, f"You have reached today's limit of {ai.daily_requests_per_user} questions. It resets at midnight.")

    question = body.messages[-1].content
    route = ai_route.decide(question) if body.mode == "auto" else body.mode
    groq_models = [p for p in gateway.chain(ai, "quick") if p.name == "groq"]
    use_tools = route == "quick" and ai.data_access and bool(groq_models)

    masked_total: dict[str, int] = {}
    messages = []
    keep = frozenset({"EMPLOYEE_CODE", "EMAIL"}) if use_tools else frozenset()
    for m in body.messages[-ai.max_history_messages:]:
        content = m.content
        if m.data and not use_tools:                    # portal data never goes to the assistant without data access
            content = "[An earlier answer used portal data. It is not shared with this assistant.]"
        text, found = redact.mask(content, keep)
        for kind, n in found.items():
            masked_total[kind] = masked_total.get(kind, 0) + n
        messages.append(Message(m.role, text))
    if messages[0].role != "user":                     # providers expect the conversation to start with the user
        messages = messages[1:]

    today = today_ist()
    # exact answers from the database (SQLite, the production profile); read-only, guarded per user (ai/dataquery.py)
    query = None
    if use_tools and settings.database.backend == "sqlite" and settings.database.path:
        db_path, perms = settings.database.path, principal.permissions
        query = lambda sql: dataquery.run(db_path, sql, perms)    # noqa: E731
    if use_tools:
        # the data route looks things up itself: no page guide or holiday list in the instruction (fewer tokens)
        sources, budget = [context.PolicyFiles(ai.policy_dir)], 2_500
    else:
        sources = [context.PortalGuide(), context.HolidayCalendar(), context.PolicyFiles(ai.policy_dir)]
        budget = context.QUICK_BUDGET if route == "quick" else ai.policy_max_chars
    reference, titles = context.reference_text(sources, db, messages[-1].content, today, budget)
    system = prompts.system_instruction(route, reference, today, _page_name(body.page), data_access=use_tools,
                                        catalog=(portal.CATALOG_SHORT if query else portal.CATALOG) if use_tools else "",
                                        schema=dataquery.SCHEMA if query else "")

    outcome = gateway.Outcome()
    tool_log = agent.AgentLog()
    engine = request.app.state.engine
    transport = getattr(request.app.state, "ai_transport", None)   # tests replace the network here
    reader = portal.PortalReader(app=request.app, cookies=dict(request.cookies),
                                 host=request.headers.get("host") or "localhost")
    routing = {"route": route, "auto": body.mode == "auto", "data_access": use_tools}

    async def with_tools():
        try:
            async for kind, data in agent.run(groq_models, system, messages, reader, principal.permissions,
                                              ai.quick_max_output_tokens, tool_log, transport=transport,
                                              timeout=ai.first_token_timeout_seconds * 2, query=query):
                if kind == "meta":
                    outcome.provider, outcome.model = data["provider"], data["model"]
                    outcome.fallback_from = (data.get("fallback") or {}).get("from")
                    data = {**data, **routing, "masked": masked_total, "references": titles}
                elif kind == "delta":
                    outcome.chars_out += len(data["text"])
                elif kind == "usage":
                    outcome.usage.input_tokens, outcome.usage.output_tokens = data["input_tokens"], data["output_tokens"]
                    yield gateway.sse("done", {"provider": outcome.provider, "usage": data})
                    continue
                yield gateway.sse(kind, data)
        except gateway.ProviderError as exc:
            outcome.error = "unavailable"
            yield gateway.sse("error", {"code": "unavailable",
                                        "message": f"Quick Assist could not answer just now ({exc.message}). "
                                                   "Please try again in a minute."})

    async def events():
        try:
            stream = with_tools() if use_tools else gateway.chat(
                ai, route, system, messages, masked=masked_total, references=titles, outcome=outcome, transport=transport,
                extra_meta=routing)
            async for chunk in stream:
                yield chunk
        except BaseException:
            outcome.stopped = True                     # the browser stopped or closed the answer
            raise
        finally:
            _audit(engine, principal, route, outcome, masked_total, len(titles), tool_log, body.mode == "auto")

    return StreamingResponse(events(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})


def _page_name(slug: str | None) -> str | None:
    """The page's menu name and section for a known slug; anything else is ignored (it is sent to the provider)."""
    from api.navigation import PAGES
    spec = next((p for p in PAGES if p.slug == slug), None)
    if spec is None:
        return None
    name = spec.entry_title or spec.title
    return (f"{spec.section} > {name}" + (f" ({spec.side_label})" if spec.side_label else "")
            + (f", tab {spec.tab}" if spec.tab else ""))


def _audit(engine, principal: Principal, mode: str, outcome: gateway.Outcome, masked: dict[str, int], references: int,
           tools: agent.AgentLog | None = None, auto: bool = False) -> None:
    detail = {"mode": mode, "auto": auto, "provider": outcome.provider,
              "pages_read": sorted(set(tools.reads)) if tools else [], "failed_reads": tools.failed_reads if tools else 0,
              "actions_proposed": tools.actions if tools else [],
              "queries": tools.queries if tools else 0, "failed_queries": tools.failed_queries if tools else 0, "model": outcome.model, "fallback_from": outcome.fallback_from,
              "usage_in": outcome.usage.input_tokens, "usage_out": outcome.usage.output_tokens,   # "token" keys get redacted
              "answer_chars": outcome.chars_out, "masked": masked, "references": references,
              "stopped": outcome.stopped, "error": outcome.error}
    with session_scope(engine) as s:
        record_activity(s, ACTION, "FAILED" if outcome.error else "SUCCESS", user_id=principal.user_id or None,
                        username=principal.username, detail=detail)
