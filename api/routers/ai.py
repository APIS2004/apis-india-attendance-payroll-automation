"""HR Assistant API (USE_AI). The browser never sees an AI key: it talks to these routes only.

    GET  /api/v1/ai/status   is it switched on, which providers and models, today's use against the daily limit
    POST /api/v1/ai/chat     streams one answer as server-sent events (format: ai/gateway.py)

Every question is audited (provider, model, token counts, fallback, outcome) - never its text or the answer.
"""

from __future__ import annotations

from datetime import datetime, time, timezone
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ai import context, gateway, prompts, redact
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


class ChatIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    mode: Literal["quick", "deep"] = "quick"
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

    masked_total: dict[str, int] = {}
    messages = []
    for m in body.messages[-ai.max_history_messages:]:
        text, found = redact.mask(m.content)
        for kind, n in found.items():
            masked_total[kind] = masked_total.get(kind, 0) + n
        messages.append(Message(m.role, text))
    if messages[0].role != "user":                     # providers expect the conversation to start with the user
        messages = messages[1:]

    today = today_ist()
    sources = [context.PortalGuide(), context.HolidayCalendar(), context.PolicyFiles(ai.policy_dir)]
    budget = context.QUICK_BUDGET if body.mode == "quick" else ai.policy_max_chars
    reference, titles = context.reference_text(sources, db, messages[-1].content, today, budget)
    system = prompts.system_instruction(body.mode, reference, today, _page_name(body.page))

    outcome = gateway.Outcome()
    engine = request.app.state.engine
    transport = getattr(request.app.state, "ai_transport", None)   # tests replace the network here

    async def events():
        try:
            async for chunk in gateway.chat(ai, body.mode, system, messages, masked=masked_total, references=titles,
                                            outcome=outcome, transport=transport):
                yield chunk
        except BaseException:
            outcome.stopped = True                     # the browser stopped or closed the answer
            raise
        finally:
            _audit(engine, principal, body.mode, outcome, masked_total, len(titles))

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


def _audit(engine, principal: Principal, mode: str, outcome: gateway.Outcome, masked: dict[str, int], references: int) -> None:
    detail = {"mode": mode, "provider": outcome.provider, "model": outcome.model, "fallback_from": outcome.fallback_from,
              "usage_in": outcome.usage.input_tokens, "usage_out": outcome.usage.output_tokens,   # "token" keys get redacted
              "answer_chars": outcome.chars_out, "masked": masked, "references": references,
              "stopped": outcome.stopped, "error": outcome.error}
    with session_scope(engine) as s:
        record_activity(s, ACTION, "FAILED" if outcome.error else "SUCCESS", user_id=principal.user_id or None,
                        username=principal.username, detail=detail)
