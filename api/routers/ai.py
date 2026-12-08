"""APISIQ (the HR Assistant) API (USE_AI). The browser never sees an AI key: it talks to these routes only.

    GET  /api/v1/ai/status   is it switched on, which providers and models, today's use against the daily limit
    POST /api/v1/ai/chat     streams one answer as server-sent events (format: ai/gateway.py; with portal data also
                             "activity" lines for each read and "action" cards, see ai/agent.py)

Routes (ai/route.py picks one in Auto mode):
    quick  Groq. With ai.data_access it reads the database and the portal AS THE SIGNED-IN USER, read-only, with the
           user's own permissions (ai/catalog.py, ai/dataquery.py, ai/tools.py, ai/portal.py). It never runs a job,
           changes data or sends an email: no such tool exists. Figures in the answer are checked against what was
           looked up (ai/grounding.py).
    deep   Gemini, for drafting and long analysis. It never receives portal data: earlier answers built from portal
           data are withheld from it.

Every question is audited (route, provider, model, token counts, pages read, untraced figures) - never its text or
the answer.
"""

from __future__ import annotations

import time as time_
from datetime import datetime, time, timezone
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ai import agent, answers, apisiq, context, dataquery, gateway, portal, prompts, redact, search
from ai import tools as fixed_tools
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
        "assistant": "APISIQ",
        "live_model": dict(zip(("provider", "model"), apisiq.live_choice(db, ai))),
        "local_model": {"configured": bool(ai.ollama_url), "model": ai.ollama_model, "shadow": ai.shadow,
                        "embeddings": bool(ai.ollama_url and ai.ollama_embed_model)},
        "data_access": ai.data_access and "groq" in configured,
        "daily_limit": ai.daily_requests_per_user,
        "used_today": _used_today(db, principal),
    }


@router.post("/chat")
def ai_chat(body: ChatIn, request: Request, principal: Principal = Depends(require(Perm.USE_AI)),
            settings: Settings = Depends(get_settings), db: Session = Depends(get_db)) -> StreamingResponse:
    ai = settings.ai
    if not ai.enabled or not gateway.providers(ai):
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "APISIQ is not switched on.")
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
    live, local_name = apisiq.live_choice(db, ai)
    if live == "ollama":                                # switched after the gate passed (ai/apisiq.py); Groq backs it up
        from ai.providers.ollama import Ollama
        groq_models = [Ollama(local_name, ai.ollama_url)] + groq_models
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
    # exact answers from the database (SQLite or PostgreSQL); read-only, guarded per user (ai/dataquery.py)
    query = dataquery.runner(settings, db.get_bind(), principal.permissions) if use_tools else None
    fixed = fixed_tools.runner(db.get_bind(), principal.permissions) if use_tools else None
    describe = dataquery.describer(settings, db.get_bind(), principal.permissions) if query else None
    embedder = None
    if ai.ollama_url and ai.ollama_embed_model:
        from ai.providers.ollama import Embedder
        embedder = Embedder(ai.ollama_embed_model, ai.ollama_url, timeout=ai.connect_timeout_seconds)
    policies = search.PolicySearch(ai.policy_dir, ai.search_top_k, embedder)   # matching passages (whole files until indexed)
    if use_tools:
        # the data route looks things up itself: no page guide or holiday list in the instruction (fewer tokens)
        sources, budget = [policies], 2_500
    else:
        sources = [context.PortalGuide(), context.HolidayCalendar(), policies]
        budget = context.QUICK_BUDGET if route == "quick" else ai.policy_max_chars
    try:
        reference, titles = context.reference_text(sources, db, messages[-1].content, today, budget)
    finally:
        if embedder is not None:
            embedder.close()
    cache_key = None
    if use_tools and len(body.messages) == 1 and ai.answer_cache_minutes:
        cache_key = answers.key_for(db, messages[-1].content, principal.permissions, route)
        hit = answers.get(db, cache_key)
        if hit is not None:
            return _cached_answer(hit, request.app.state.engine, principal, route, masked_total, body.mode == "auto")
    system = prompts.system_instruction(route, reference, today, _page_name(body.page), data_access=use_tools,
                                        catalog=(portal.CATALOG_SHORT if query else portal.CATALOG) if use_tools else "",
                                        schema=dataquery.schema_text(settings.database.backend, principal.permissions)
                                        if query else "")

    outcome = gateway.Outcome()
    tool_log = agent.AgentLog()
    engine = request.app.state.engine
    transport = getattr(request.app.state, "ai_transport", None)   # tests replace the network here
    reader = portal.PortalReader(app=request.app, cookies=dict(request.cookies),
                                 host=request.headers.get("host") or "localhost")
    routing = {"route": route, "auto": body.mode == "auto", "data_access": use_tools}

    answer_parts: list[str] = []
    answer_meta: dict = {}
    started = time_.perf_counter()

    async def with_tools():
        try:
            async for kind, data in agent.run(groq_models, system, messages, reader, principal.permissions,
                                              ai.quick_max_output_tokens, tool_log, transport=transport,
                                              timeout=ai.first_token_timeout_seconds * 2, query=query, fixed=fixed,
                                              describe=describe):
                if kind == "meta":
                    outcome.provider, outcome.model = data["provider"], data["model"]
                    outcome.fallback_from = (data.get("fallback") or {}).get("from")
                    data = {**data, **routing, "masked": masked_total, "references": titles}
                    answer_meta.update(data)
                elif kind == "delta":
                    outcome.chars_out += len(data["text"])
                    answer_parts.append(data["text"])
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
        clean = False
        try:
            stream = with_tools() if use_tools else gateway.chat(
                ai, route, system, messages, masked=masked_total, references=titles, outcome=outcome, transport=transport,
                extra_meta=routing)
            async for chunk in gateway.numbered(stream):
                yield chunk
            clean = True
        except BaseException:
            outcome.stopped = True                     # the browser stopped or closed the answer
            raise
        finally:
            _audit(engine, principal, route, outcome, masked_total, len(titles), tool_log, body.mode == "auto")
            if clean and use_tools and not outcome.error and answer_parts:
                text = "".join(answer_parts)
                if cache_key and not (tool_log.grounding or {}).get("untraced"):   # only fully traced answers
                    with session_scope(engine) as s:
                        answers.put(s, cache_key, route, {"meta": answer_meta, "text": text}, ai.answer_cache_minutes)
                if ai.shadow and ai.ollama_url and live == "groq":
                    _shadow(engine, ai, system, messages[-1].content, principal.permissions, route,
                            outcome.model or "", text, list(tool_log.tools),
                            round((time_.perf_counter() - started) * 1000, 1), query, fixed)

    return StreamingResponse(events(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})


def _cached_answer(hit: dict, engine, principal: Principal, route: str, masked: dict[str, int],
                   auto: bool) -> StreamingResponse:
    """The same question with the same data and permissions was answered minutes ago: replay that answer."""
    outcome = gateway.Outcome(provider="cache", model=(hit.get("meta") or {}).get("model"))
    text = hit.get("text") or ""
    outcome.chars_out = len(text)

    async def events():
        try:
            yield gateway.sse("meta", {**(hit.get("meta") or {}), "cached": True, "masked": masked})
            for i in range(0, len(text), agent.PIECE):
                yield gateway.sse("delta", {"text": text[i:i + agent.PIECE]})
            yield gateway.sse("done", {"provider": "cache", "usage": {"input_tokens": 0, "output_tokens": 0}})
        finally:
            _audit(engine, principal, route, outcome, masked, 0, None, auto)

    return StreamingResponse(gateway.numbered(events()), media_type="text/event-stream",
                             headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})


def _shadow(engine, ai, system: str, question: str, permissions: frozenset[str], route: str, primary_model: str,
            primary_text: str, primary_tools: list[str], primary_ms: float, query, fixed) -> None:
    """Shadow mode: the local model answers the same question in a background thread; only the comparison is kept
    (ai.shadow_result: figures, tools, timings, a hash of the question)."""
    import threading

    from ai.providers.ollama import Ollama

    def run() -> None:
        local = apisiq.ask_agent([Ollama(ai.ollama_model, ai.ollama_url)], system, question, permissions,
                                 fixed=fixed, query=query, max_tokens=ai.quick_max_output_tokens)
        try:
            with session_scope(engine) as s:
                apisiq.record_shadow(s, question, route, primary_model, primary_text, primary_tools, primary_ms,
                                     ai.ollama_model, local)
        except Exception:                          # noqa: BLE001 - shadow never affects users
            import logging
            logging.getLogger("ai").warning("could not record a shadow answer", exc_info=True)

    threading.Thread(target=run, name="ai-shadow", daemon=True).start()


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
              "described": tools.described if tools else 0,
              "figures": (tools.grounding or {}).get("figures", 0) if tools else 0,
              "untraced_figures": (tools.grounding or {}).get("untraced", 0) if tools else 0,
              "queries": tools.queries if tools else 0, "failed_queries": tools.failed_queries if tools else 0, "model": outcome.model, "fallback_from": outcome.fallback_from,
              "usage_in": outcome.usage.input_tokens, "usage_out": outcome.usage.output_tokens,   # "token" keys get redacted
              "answer_chars": outcome.chars_out, "masked": masked, "references": references,
              "stopped": outcome.stopped, "error": outcome.error}
    with session_scope(engine) as s:
        record_activity(s, ACTION, "FAILED" if outcome.error else "SUCCESS", user_id=principal.user_id or None,
                        username=principal.username, detail=detail)


# ------------------------------------------------------------------------------------------- "wrong answer" feedback
class FeedbackIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    question: str = Field(min_length=1, max_length=8000)
    note: str | None = Field(None, max_length=1000)
    route: str | None = Field(None, max_length=10)
    provider: str | None = Field(None, max_length=20)
    model: str | None = Field(None, max_length=100)


@router.post("/feedback", status_code=status.HTTP_201_CREATED)
def feedback(body: FeedbackIn, principal: Principal = Depends(require(Perm.USE_AI)), db: Session = Depends(get_db)) -> dict:
    """A user marks an answer wrong. Only the MASKED question and their note are kept (decision D9), for HR review;
    a confirmed one becomes a held-out evaluation case."""
    from database.models.ai import AiFeedback

    question, _ = redact.mask(body.question, frozenset())
    note, _ = redact.mask(body.note or "", frozenset())
    row = AiFeedback(question_masked=question, note=note or None, route=body.route, provider=body.provider,
                     model=body.model)
    db.add(row)
    db.flush()
    record_activity(db, "AI_FEEDBACK", "SUCCESS", username=principal.username, detail={"id": row.id})
    return {"id": row.id, "status": row.status}


@router.get("/feedback")
def feedback_list(status_: str = "NEW", _: Principal = Depends(require(Perm.MANAGE_SETTINGS)),
                  db: Session = Depends(get_db)) -> dict:
    from database.models.ai import AiFeedback

    q = select(AiFeedback).order_by(AiFeedback.id.desc()).limit(500)
    if status_ != "ALL":
        q = q.where(AiFeedback.status == status_)
    return {"items": [{"id": f.id, "created_at": f.created_at, "question": f.question_masked, "note": f.note,
                       "route": f.route, "provider": f.provider, "model": f.model, "status": f.status,
                       "reviewed_by": f.reviewed_by, "eval_case_id": f.eval_case_id} for f in db.scalars(q)]}


class FeedbackReviewIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    status: Literal["CONFIRMED", "REJECTED"]
    expected: dict | None = None          # with CONFIRMED: becomes a held-out case (see ai/apisiq.py judge())
    kind: Literal["DATA", "POLICY", "DRAFT", "REFUSAL", "PERMISSION"] = "DATA"


@router.patch("/feedback/{feedback_id}")
def feedback_review(feedback_id: int, body: FeedbackReviewIn, principal: Principal = Depends(require(Perm.MANAGE_SETTINGS)),
                    db: Session = Depends(get_db)) -> dict:
    from core.timeutils import now_utc
    from database.models.ai import AiFeedback, EvalCase

    f = db.get(AiFeedback, feedback_id)
    if f is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such feedback.")
    f.status, f.reviewed_by, f.reviewed_at = body.status, principal.username, now_utc()
    if body.status == "CONFIRMED" and body.expected and f.eval_case_id is None:
        case = EvalCase(code=f"F-{f.id}", split="HELD_OUT", kind=body.kind, question=f.question_masked,
                        expected=body.expected, origin="FEEDBACK")
        db.add(case)
        db.flush()
        f.eval_case_id = case.id
    db.flush()
    return {"id": f.id, "status": f.status, "eval_case_id": f.eval_case_id}
