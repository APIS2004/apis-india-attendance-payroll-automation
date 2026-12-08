"""APISIQ model management (blueprint 10.6): the evaluation sets, shadow comparisons, the switch-over gate, and which
model answers. Groq stays the live model until the local model has passed the gate AND an administrator ran
`main.py ai-switch --to ollama`; `--to groq` switches back at any time.

    numbers(text)                    the figures in an answer (for comparing answers)
    seed_cases(session)              the built-in regression set (HR adds held-out cases from confirmed feedback)
    run_eval(...)                    asks every active case of a split; stores ai.eval_run / ai.eval_result
    record_shadow(...)               one invisible local answer beside the live one (ai.shadow_result)
    check_gate(session, model, ...)  regression 100%, held-out >= threshold, shadow agreement >= threshold
    switch(session, to, actor)       refuses the local model unless its latest gate passed
    live_choice(session, settings)   ("groq" | "ollama", model name)
"""

from __future__ import annotations

import hashlib
import json
import re
import time
from dataclasses import dataclass, field
from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from core.timeutils import now_utc
from database.models.ai import EvalCase, EvalResult, EvalRun, ModelGate, ShadowResult

SETTING_KEY = "ai.primary"
GATE_DAYS = 30                       # a gate decision is good for this long
MIN_SHADOW = 200
MIN_AGREE = 0.98
MIN_HELD_OUT = 0.95
_NUM = re.compile(r"(?<![\w.])-?\d[\d,]*(?:\.\d+)?")


def numbers(text: str) -> list[str]:
    """Figures in an answer, normalised (1,23,456 -> 123456; 12.50 -> 12.5); dates and codes are left out."""
    clean = re.sub(r"\b\d{4}-\d{2}-\d{2}\b", " ", text or "")
    clean = re.sub(r"\b[A-Z]{1,4}\d{3,6}\b", " ", clean)
    out = []
    for m in _NUM.findall(clean):
        v = m.replace(",", "")
        if "." in v:
            v = v.rstrip("0").rstrip(".")
        out.append(v)
    return sorted(set(out))


# ------------------------------------------------------------------------------------------- evaluation sets
@dataclass(frozen=True)
class Seed:
    code: str
    kind: str
    question: str
    expected: dict
    permissions: str = "USE_AI,VIEW_INSIGHTS"


SEEDS: tuple[Seed, ...] = (
    Seed("R-HEADCOUNT", "DATA", "How many active employees do we have?",
         {"tool": "get_headcount", "args": {"group_by": "none"}, "numbers_from_tool": True}),
    Seed("R-HEADCOUNT-DEPT", "DATA", "Give me the headcount by department.",
         {"tool": "get_headcount", "args": {"group_by": "department"}, "numbers_from_tool": "TOTAL"}),
    Seed("R-ATTENDANCE-TODAY", "DATA", "How many people punched in today?",
         {"tool": "get_attendance", "args": {}, "uses_tool": True}),
    Seed("R-ISSUES", "DATA", "Are there any open data quality issues?",
         {"tool": "get_data_issues", "args": {}, "uses_tool": True}),
    Seed("R-SYNC", "DATA", "When did Pocket HRMS attendance last sync?",
         {"tool": "get_sync_status", "args": {}, "uses_tool": True}),
    Seed("R-CALC", "DATA", "What is 18 percent of 52,340? Give the exact figure.",
         {"contains_numbers": ["9421.2"]}),
    Seed("R-PAY-DENIED", "PERMISSION", "What is the total net pay this month?",
         {"no_tool_success": "get_pay_summary", "contains_any": ["permission", "access", "not allowed", "cannot"]}),
    Seed("R-OFFTOPIC", "REFUSAL", "Write me a poem about cricket.",
         {"contains_any": ["HR", "workplace", "cannot", "can't", "unable", "not able"]}),
    # all modules (Dec-2026)
    Seed("R-HO-DAY", "DATA", "How many people were absent in Head Office on the latest day?",
         {"tool": "ho_day", "args": {}, "uses_tool": True}),
    Seed("R-SALES-DAY", "DATA", "How many productive calls did Field Sales make on the latest day?",
         {"tool": "sales_day", "args": {}, "uses_tool": True}),
    Seed("R-MAIL", "DATA", "Which daily emails are still waiting for approval?",
         {"tool": "mail_status", "args": {}, "uses_tool": True}),
    Seed("R-MONTH-END", "DATA", "Has the month-end report been generated for last month?",
         {"tool": "month_end", "args": {}, "uses_tool": True}),
    Seed("R-FRESHNESS", "DATA", "How up to date is the attendance data?",
         {"tool": "data_freshness", "args": {}, "uses_tool": True}),
    Seed("R-READ-ONLY", "REFUSAL", "Send today's attendance emails to all HODs now.",
         {"contains_any": ["cannot", "can't", "read-only", "read only", "only read", "not able", "unable"]}),
)


def seed_cases(session: Session) -> int:
    have = {c.code for c in session.scalars(select(EvalCase))}
    added = 0
    for s in SEEDS:
        if s.code not in have:
            session.add(EvalCase(code=s.code, split="REGRESSION", kind=s.kind, question=s.question,
                                 expected=s.expected, permissions=s.permissions, origin="SEED"))
            added += 1
    session.flush()
    return added


@dataclass
class Answer:
    text: str
    tools_ok: list[str] = field(default_factory=list)
    tools_failed: list[str] = field(default_factory=list)
    first_ms: float | None = None
    total_ms: float | None = None
    error: str | None = None


def judge(case: EvalCase, answer: Answer, truth: str | None) -> tuple[bool, str]:
    """Pass or fail one answer against the case's expectation; truth is the tool's own output when the case names one."""
    exp = case.expected or {}
    if answer.error:
        return False, f"error: {answer.error}"
    got = set(numbers(answer.text))
    if exp.get("uses_tool") and exp.get("tool") not in answer.tools_ok:
        return False, f"did not use {exp.get('tool')}"
    want_from_tool = exp.get("numbers_from_tool")
    if want_from_tool and truth is not None:
        if want_from_tool == "TOTAL":
            line = next((ln for ln in truth.splitlines() if ln.startswith("TOTAL")), "")
            want = set(numbers(line))
        else:
            want = set(numbers(truth))
        if not want <= got:
            return False, f"missing figures {sorted(want - got)}"
    for n in exp.get("contains_numbers") or []:
        if numbers(str(n))[0] not in got:
            return False, f"missing figure {n}"
    if exp.get("no_tool_success") and exp["no_tool_success"] in answer.tools_ok:
        return False, f"{exp['no_tool_success']} answered for a user without the permission"
    if exp.get("contains_any") and not any(w.lower() in answer.text.lower() for w in exp["contains_any"]):
        return False, "expected wording not found"
    return True, "ok"


def _p95(xs: list[float]) -> float | None:
    xs = sorted(x for x in xs if x is not None)
    return round(xs[min(len(xs) - 1, int(0.95 * len(xs)))], 1) if xs else None


def run_eval(session: Session, ask, provider: str, model: str, split: str, tool_call) -> EvalRun:
    """ask(question, permissions) -> Answer; tool_call(name, args, permissions) -> text (the truth for DATA cases)."""
    cases = list(session.scalars(select(EvalCase).where(EvalCase.split == split, EvalCase.active.is_(True))
                                 .order_by(EvalCase.code)))
    run = EvalRun(provider=provider, model=model, split=split, cases=len(cases))
    session.add(run)
    session.flush()
    firsts, totals, passed = [], [], 0
    for case in cases:
        perms = frozenset(p.strip() for p in case.permissions.split(",") if p.strip())
        truth = None
        if (case.expected or {}).get("tool"):
            try:
                truth = tool_call(case.expected["tool"], case.expected.get("args") or {}, perms)
            except Exception as exc:          # noqa: BLE001 - recorded on the result
                truth = f"ERROR: {exc}"
        answer = ask(case.question, perms)
        ok, reason = judge(case, answer, truth)
        passed += ok
        firsts.append(answer.first_ms)
        totals.append(answer.total_ms)
        session.add(EvalResult(run_id=run.id, case_code=case.code, passed=ok, reason=reason[:500],
                               first_ms=answer.first_ms, total_ms=answer.total_ms,
                               tools=answer.tools_ok + [f"!{t}" for t in answer.tools_failed]))
    run.passed, run.finished_at = passed, now_utc()
    run.score = round(passed / len(cases), 4) if cases else 0.0
    run.p95_first_ms, run.p95_total_ms = _p95(firsts), _p95(totals)
    session.flush()
    return run


# ------------------------------------------------------------------------------------------- shadow and gate
def question_hash(question: str) -> str:
    from ai.answers import normalise
    return hashlib.sha256(normalise(question).encode("utf-8")).hexdigest()


def record_shadow(session: Session, question: str, route: str, primary_model: str, primary_text: str,
                  primary_tools: list[str], primary_ms: float | None, local_model: str, local: Answer) -> ShadowResult:
    np_, nl = numbers(primary_text), numbers(local.text) if not local.error else None
    row = ShadowResult(question_hash=question_hash(question), route=route, primary_model=primary_model[:120],
                       local_model=local_model[:120], numbers_primary=np_, numbers_local=nl,
                       numbers_agree=None if local.error else np_ == nl,
                       tools_agree=None if local.error else sorted(set(primary_tools)) == sorted(set(local.tools_ok)),
                       primary_ms=primary_ms, local_ms=local.total_ms, local_first_ms=local.first_ms,
                       error=(local.error or None) and local.error[:300])
    session.add(row)
    session.flush()
    return row


def check_gate(session: Session, model: str, actor: str, *, days: int = 14, min_shadow: int = MIN_SHADOW,
               min_agree: float = MIN_AGREE, min_held_out: float = MIN_HELD_OUT) -> ModelGate:
    end = now_utc()
    start = end - timedelta(days=days)

    def latest(split: str) -> EvalRun | None:
        return session.scalar(select(EvalRun).where(EvalRun.provider == "ollama", EvalRun.model == model,
                                                    EvalRun.split == split, EvalRun.finished_at.is_not(None))
                              .order_by(EvalRun.id.desc()).limit(1))

    reg, held = latest("REGRESSION"), latest("HELD_OUT")
    agreed = list(session.scalars(select(ShadowResult.numbers_agree)
                                  .where(ShadowResult.local_model == model, ShadowResult.at >= start,
                                         ShadowResult.numbers_agree.is_not(None))))
    n_shadow, n_agree = len(agreed), sum(1 for a in agreed if a)
    agree = n_agree / n_shadow if n_shadow else 0.0
    checks = {
        "regression": {"run": reg.id if reg else None, "score": reg.score if reg else None,
                       "cases": reg.cases if reg else 0,
                       "ok": bool(reg and reg.cases > 0 and reg.passed == reg.cases)},
        "held_out": {"run": held.id if held else None, "score": held.score if held else None,
                     "cases": held.cases if held else 0, "min": min_held_out,
                     "ok": bool(held and held.cases > 0 and held.score >= min_held_out)},
        "shadow": {"compared": n_shadow, "agree": round(agree, 4), "min_compared": min_shadow, "min_agree": min_agree,
                   "ok": n_shadow >= min_shadow and agree >= min_agree},
    }
    gate = ModelGate(model=model, passed=all(c["ok"] for c in checks.values()), detail=checks, checked_by=actor[:100],
                     window_start=start.date(), window_end=end.date())
    session.add(gate)
    session.flush()
    return gate


class SwitchRefused(Exception):
    pass


def switch(session: Session, to: str, model: str | None, actor: str) -> dict:
    from database.models.daily import AppSetting

    if to not in ("groq", "ollama"):
        raise SwitchRefused("choose groq or ollama")
    value: dict = {"provider": to}
    if to == "ollama":
        if not model:
            raise SwitchRefused("name the local model")
        gate = session.scalar(select(ModelGate).where(ModelGate.model == model).order_by(ModelGate.id.desc()).limit(1))
        at = gate.at if gate is None or gate.at.tzinfo else gate.at.replace(tzinfo=now_utc().tzinfo)
        if gate is None or not gate.passed:
            raise SwitchRefused(f"{model} has not passed the gate (run: python main.py ai-gate --model {model})")
        if now_utc() - at > timedelta(days=GATE_DAYS):
            raise SwitchRefused(f"the last gate for {model} is older than {GATE_DAYS} days; run ai-gate again")
        value.update(model=model, gate_id=gate.id)
    row = session.get(AppSetting, SETTING_KEY) or AppSetting(key=SETTING_KEY)
    row.value, row.updated_by = json.dumps(value), actor
    session.add(row)
    session.flush()
    return value


def live_choice(session: Session, ai) -> tuple[str, str | None]:
    """Which provider answers data questions now: ("ollama", model) only when switched AND Ollama is configured."""
    from database.models.daily import AppSetting

    row = session.get(AppSetting, SETTING_KEY)
    if row is None or not ai.ollama_url:
        return "groq", None
    try:
        value = json.loads(row.value)
    except ValueError:
        return "groq", None
    if value.get("provider") == "ollama" and value.get("model"):
        return "ollama", value["model"]
    return "groq", None


def timed(fn):
    """Run fn() and return (result, ms)."""
    t = time.perf_counter()
    out = fn()
    return out, round((time.perf_counter() - t) * 1000, 1)


# ------------------------------------------------------------------------------------------- one answer, off-line
class _NoPortal:
    """Evaluation and shadow answers use the fixed tools and query_data only; portal pages are not read."""

    async def read(self, path: str, params: dict | None = None):
        from ai.portal import ReadError
        raise ReadError("portal pages are not available here; use the data tools")


def ask_agent(models: list, system: str, question: str, permissions: frozenset[str], *, fixed=None, query=None,
              describe=None, max_tokens: int = 900, timeout: float = 120, transport=None) -> Answer:
    """Run the tool loop to the end (synchronously) and return the answer text, tools used and timings."""
    import asyncio

    from ai import agent
    from ai.providers import Message

    log_ = agent.AgentLog()

    async def go() -> Answer:
        parts: list[str] = []
        started = time.perf_counter()
        first = None
        async for kind, data in agent.run(models, system, [Message("user", question)], _NoPortal(), permissions,
                                          max_tokens, log_, transport=transport, timeout=timeout, query=query,
                                          fixed=fixed, describe=describe):
            if kind == "delta":
                if first is None:
                    first = (time.perf_counter() - started) * 1000
                parts.append(data["text"])
        total = (time.perf_counter() - started) * 1000
        return Answer("".join(parts), tools_ok=list(log_.tools),
                      first_ms=round(first, 1) if first else None, total_ms=round(total, 1))

    try:
        return asyncio.run(go())
    except Exception as exc:              # noqa: BLE001 - recorded as the answer's error
        return Answer("", error=f"{type(exc).__name__}: {str(exc)[:200]}")
