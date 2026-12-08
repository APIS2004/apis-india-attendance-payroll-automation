/** APISIQ building blocks shared by the drawer and the full page. */
import { lazy, Suspense, useEffect, useLayoutEffect, useMemo, useRef, useState, type KeyboardEvent, type ReactNode } from "react";
import { api } from "../../api/client";
import { Icon } from "../../components/icons";
import { followUps, MODULES, type ModuleCard, type Suggestion } from "./content";
import { Markdown } from "./Markdown";
import { useReveal, webglAvailable } from "./motion";
import type { AnswerMeta, ChatTurn, Mode, Step } from "./store";

const HiveOrb = lazy(() => import("./HiveOrb"));

export interface AiStatus {
  enabled: boolean;
  providers: { name: string; label: string; model: string; configured: boolean }[];
  data_access?: boolean;
  daily_limit: number;
  used_today: number;
}

export const MODES: { key: Mode; label: string; hint: string }[] = [
  { key: "auto", label: "Auto", hint: "Picks for you: questions about portal data go to Quick Assist, drafting to Deep Analyst." },
  { key: "quick", label: "Quick Assist", hint: "Fast, exact answers from live portal data in every module. Read-only." },
  { key: "deep", label: "Deep Analyst", hint: "Careful drafting and analysis: letters, policies, appraisals. Does not see portal data." },
];

const MASK_LABEL: Record<string, string> = {
  EMAIL: "email", PAN: "PAN", AADHAAR: "Aadhaar", IFSC: "IFSC", PHONE: "phone number", ACCOUNT_NO: "account number", EMPLOYEE_CODE: "employee code",
};

export function maskedNote(masked: Record<string, number> | undefined): string | null {
  const parts = Object.entries(masked ?? {}).map(([k, n]) => `${n} ${MASK_LABEL[k] ?? k}${n > 1 ? "s" : ""}`);
  return parts.length ? `Masked before sending: ${parts.join(", ")}.` : null;
}

export function greeting(name: string): string {
  const h = new Date().getHours();
  const first = name.split(/\s+/)[0] || "";
  return `${h < 12 ? "Good morning" : h < 17 ? "Good afternoon" : "Good evening"}${first ? `, ${first}` : ""}`;
}

export function time(d: Date): string {
  return d.toLocaleTimeString("en-IN", { hour: "numeric", minute: "2-digit" });
}

export function HiveMark({ className = "ai-mark" }: { className?: string }) {
  return (
    <svg className={className} viewBox="0 0 24 24" aria-hidden="true">
      <ellipse cx="12" cy="6" rx="3.2" ry="1.8" fill="#f2a72b" />
      <ellipse cx="12" cy="9.4" rx="5.6" ry="2.3" fill="#f7b733" />
      <ellipse cx="12" cy="13.3" rx="7" ry="2.6" fill="#f2a72b" />
      <ellipse cx="12" cy="17.2" rx="5.4" ry="2.3" fill="#e59a1f" />
      <ellipse cx="12" cy="14" rx="1.9" ry="1.6" fill="#5a3008" />
    </svg>
  );
}

/** The 3D hive where WebGL and motion are available; the flat mark otherwise (and while it loads). */
export function Orb({ thinking, size }: { thinking?: boolean; size: number }) {
  const [live] = useState(webglAvailable);
  const flat = <span className="ai-orb-flat" style={{ width: size, height: size }}><HiveMark className="ai-orb-mark" /></span>;
  return (
    <div className={`ai-orb${thinking ? " ai-orb-thinking" : ""}`} style={{ width: size, height: size }}>
      {live ? <Suspense fallback={flat}>{flat}<HiveOrb thinking={thinking} size={size} /></Suspense> : flat}
    </div>
  );
}

const KIND_ICON: Record<string, string> = { tool: "check", query: "database", read: "reports", wait: "automation" };

/** The lookups behind an answer, as a timeline: what was looked up, its source and how current it is. */
export function Steps({ steps, streaming, detailed = false }: { steps: ChatTurn["steps"]; streaming?: boolean; detailed?: boolean }) {
  if (!steps?.length) return null;
  const done = steps.filter((s) => s.status === "done" && s.kind !== "wait").length;
  const failed = steps.filter((s) => s.status === "failed").length;
  const running = steps.some((s) => s.status === "running");
  return (
    <details className="ai-steps" open={running || streaming || detailed}>
      <summary>
        {running ? <span className="ai-spinner" aria-hidden="true" /> : <Icon name="check" className="ai-steps-icon" />}
        {running ? "Looking it up…" : `${done} lookup${done === 1 ? "" : "s"}`}
        {failed ? <span className="ai-steps-failed"> · {failed} not available</span> : null}
      </summary>
      <ol className="ai-timeline">
        {steps.map((s) => <StepRow key={s.id} step={s} />)}
      </ol>
    </details>
  );
}

function StepRow({ step: s }: { step: Step }) {
  return (
    <li className={`ai-step ai-step-${s.status}`}>
      <span className="ai-step-dot" aria-hidden="true"><Icon name={KIND_ICON[s.kind ?? "tool"] ?? "check"} /></span>
      <span className="ai-step-body">
        <span className={s.kind === "query" ? "ai-step-label ai-mono" : "ai-step-label"}>{s.label}</span>
        {(s.source || s.as_of || s.rows != null) && (
          <span className="ai-step-meta">
            {s.source && <span>{s.source}</span>}
            {s.as_of && <span className="ai-asof">as of {s.as_of}</span>}
            {s.rows != null && <span>{s.rows} row{s.rows === 1 ? "" : "s"}</span>}
          </span>
        )}
      </span>
      <span className="sr-only"> ({s.status})</span>
    </li>
  );
}

/** How well the answer's figures are backed by what was looked up (checked on the server, ai/grounding.py). */
export function GroundingNote({ meta }: { meta: AnswerMeta }) {
  const g = meta.grounding;
  if (!meta.data || !g || !g.figures) return null;
  if (g.untraced > 0) {
    return (
      <span className="ai-note ai-untraced" role="note">
        {g.untraced} of {g.figures} figure{g.figures === 1 ? "" : "s"} could not be traced to a lookup
        {g.examples.length ? ` (${g.examples.join(", ")})` : ""}. Check before you use them.
      </span>
    );
  }
  return <span className="ai-note ai-traced">All {g.figures} figure{g.figures === 1 ? "" : "s"} traced to live data</span>;
}

/** A ring showing the share of figures traced to a lookup (Evidence panel). */
export function GroundingRing({ meta }: { meta: AnswerMeta | undefined }) {
  const g = meta?.grounding;
  const traced = g ? g.figures - g.untraced : 0;
  const pct = g && g.figures ? traced / g.figures : 1;
  const r = 30, c = 2 * Math.PI * r;
  const tone = !g || !g.figures ? "none" : g.untraced ? "warn" : "ok";
  return (
    <div className={`ai-ring ai-ring-${tone}`}>
      <svg viewBox="0 0 80 80" aria-hidden="true">
        <circle cx="40" cy="40" r={r} className="ai-ring-track" />
        <circle cx="40" cy="40" r={r} className="ai-ring-fill" strokeDasharray={`${c * pct} ${c}`} transform="rotate(-90 40 40)" />
      </svg>
      <div className="ai-ring-text">
        {g && g.figures ? <><strong>{traced}/{g.figures}</strong><span>figures traced</span></> : <span>{meta?.data ? "no figures" : "no data used"}</span>}
      </div>
    </div>
  );
}

export function Answer({ turn, question, last, busy, onRegenerate, onFollow, onSelect, selected }: {
  turn: ChatTurn; question: string; last: boolean; busy: boolean; onRegenerate: () => void;
  onFollow?: (s: Suggestion) => void; onSelect?: () => void; selected?: boolean;
}) {
  const [copied, setCopied] = useState(false);
  const [reported, setReported] = useState<"no" | "sending" | "sent" | "failed">("no");
  /** "Wrong answer": the question (masked on the server) goes to HR for review; the answer text is not sent. */
  const report = async () => {
    setReported("sending");
    try {
      await api.post("/v1/ai/feedback", { question, route: turn.meta?.route ?? null,
        provider: turn.meta?.provider ?? null, model: turn.meta?.model ?? null });
      setReported("sent");
    } catch {
      setReported("failed");
    }
  };
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(turn.content);
      setCopied(true);
      setTimeout(() => setCopied(false), 1500);
    } catch { /* clipboard blocked: nothing to do */ }
  };
  const m = turn.meta;
  const masked = m ? maskedNote(m.masked) : null;
  const who = m ? (m.auto ? `Auto · ${m.label}` : m.label) : null;
  const next = !turn.streaming && last && onFollow ? followUps(turn.steps) : [];
  return (
    <div className={`ai-row ai-row-assistant${selected ? " ai-selected" : ""}`}>
      <span className="ai-avatar" aria-hidden="true"><HiveMark /></span>
      <div className="ai-msg ai-msg-assistant">
        <Steps steps={turn.steps} streaming={turn.streaming} />
        {turn.streaming && !turn.content && !turn.error && !(turn.steps ?? []).some((s) => s.status === "running") && (
          <div className="ai-typing" role="status" aria-label="APISIQ is writing"><span /><span /><span /></div>
        )}
        {turn.content && <Markdown text={turn.content} />}
        {turn.streaming && turn.content && <span className="ai-caret" aria-hidden="true" />}
        {turn.stopped && <p className="ai-note">Stopped.</p>}
        {turn.error && <p className="ai-error" role="alert">{turn.error}</p>}
        {!turn.streaming && (m || turn.content || turn.error) && (
          <div className="ai-msg-foot">
            {who && <span className="ai-note" title={m?.model}>{who}{m?.data ? " · from live portal data" : ""}{m?.cached ? " · cached" : ""} · {time(turn.at)}</span>}
            {m && <GroundingNote meta={m} />}
            {m?.fallback && <span className="ai-note">{m.fallback.from} was unavailable, so {m.label} answered</span>}
            {masked && <span className="ai-note">{masked}</span>}
            <span className="ai-foot-actions">
              {onSelect && m?.data && (
                <button type="button" className="ai-icon-btn" aria-pressed={!!selected} onClick={onSelect}>Evidence</button>
              )}
              {turn.content && (
                <button type="button" className="ai-icon-btn" onClick={() => void copy()}>{copied ? "Copied" : "Copy"}</button>
              )}
              {last && !busy && <button type="button" className="ai-icon-btn" onClick={onRegenerate}>Regenerate</button>}
              {turn.content && question && (reported === "sent"
                ? <span className="ai-note" role="status">Sent to HR for review</span>
                : <button type="button" className="ai-icon-btn" disabled={reported === "sending"} onClick={() => void report()}
                    title="Tell HR this answer is wrong (your question is sent with personal details masked)">
                    {reported === "failed" ? "Could not send - retry" : "Wrong answer"}</button>)}
            </span>
          </div>
        )}
        {next.length > 0 && !busy && (
          <div className="ai-followups" aria-label="Ask next">
            {next.map((s) => <button key={s.label} type="button" className="ai-chip ai-chip-soft" onClick={() => onFollow!(s)}>{s.label}</button>)}
          </div>
        )}
      </div>
    </div>
  );
}

/** The conversation: user bubbles and answers, newest at the bottom, entrance animated (GSAP). */
export function Conversation({ turns, busy, onRegenerate, onFollow, selectedId, onSelect }: {
  turns: ChatTurn[]; busy: boolean; onRegenerate: () => void; onFollow: (s: Suggestion) => void;
  selectedId?: number | null; onSelect?: (id: number) => void;
}) {
  const log = useRef<HTMLDivElement>(null);
  useReveal(log, ".ai-row", [turns.length]);
  const lastAnswer = [...turns].reverse().find((t) => t.role === "assistant");
  return (
    <div className="ai-log" ref={log} aria-live="polite" aria-busy={busy}>
      {turns.map((t, i) => (t.role === "user"
        ? <div key={t.id} className="ai-row ai-row-user"><div className="ai-msg ai-msg-user">{t.content}</div></div>
        : <Answer key={t.id} turn={t} last={t === lastAnswer} busy={busy}
            question={turns.slice(0, i).reverse().find((u) => u.role === "user")?.content ?? ""}
            onRegenerate={onRegenerate} onFollow={onFollow}
            selected={selectedId === t.id} onSelect={onSelect ? () => onSelect(t.id) : undefined} />))}
    </div>
  );
}

/** The empty state: greeting, the hive, and one card per module with ready questions. */
export function Welcome({ name, dataOn, modules, extra, onPick, compact = false, thinking }: {
  name: string; dataOn: boolean; modules: ModuleCard[]; extra: Suggestion[]; onPick: (s: Suggestion) => void;
  compact?: boolean; thinking?: boolean;
}) {
  const root = useRef<HTMLDivElement>(null);
  useReveal(root, ".ai-card, .ai-welcome-head", [modules.length]);
  return (
    <div className={`ai-welcome${compact ? " ai-welcome-compact" : ""}`} ref={root}>
      <div className="ai-welcome-head">
        <Orb size={compact ? 88 : 200} thinking={thinking} />
        <div>
          <h3>{greeting(name)}</h3>
          <p>{dataOn
            ? "Ask anything about Head Office and Plant attendance, Field Sales, employees and routing, Pocket HRMS, emails, month-end or settings. I look it up live and show where each figure comes from. Or ask me to draft something."
            : "Ask an HR question or ask me to draft something."}</p>
          {dataOn && <p className="ai-tip">Tip: type <kbd>/</kbd> for ready questions by module.</p>}
        </div>
      </div>
      {extra.length > 0 && (
        <div className="ai-chips" aria-label="For this page">
          {extra.map((s) => <button key={s.label} type="button" className="ai-chip" onClick={() => onPick(s)}>{s.label}</button>)}
        </div>
      )}
      <div className="ai-cards">
        {modules.map((m) => (
          <section key={m.key} className="ai-card" style={{ ["--card-accent" as string]: m.accent }} aria-label={m.title}>
            <header>
              <span className="ai-card-icon" aria-hidden="true"><Icon name={m.icon} /></span>
              <div><h4>{m.title}</h4><p>{m.blurb}</p></div>
            </header>
            <div className="ai-card-qs">
              {(compact ? m.questions.slice(0, 1) : m.questions).map((q) => (
                <button key={q.label} type="button" className="ai-card-q" onClick={() => onPick(q)}>
                  {q.label}<Icon name="arrow" />
                </button>
              ))}
            </div>
          </section>
        ))}
      </div>
    </div>
  );
}

interface SlashItem { module: ModuleCard; q: Suggestion }

/** The message box: grows with the text, Enter sends, "/" opens ready questions by module, the mode switch above. */
export function Composer({ busy, left, limit, mode, setMode, onSend, onStop, dataOn, modules, inputRef, initial, wide }: {
  busy: boolean; left: number; limit: number; mode: Mode; setMode: (m: Mode) => void;
  onSend: (text: string, mode?: Mode) => void; onStop: () => void; dataOn: boolean; modules: ModuleCard[];
  inputRef: React.RefObject<HTMLTextAreaElement | null>; initial?: { text: string; n: number } | null; wide?: boolean;
}) {
  const [text, setText] = useState("");
  const [cursor, setCursor] = useState(0);
  useEffect(() => {
    if (initial) { setText(initial.text); inputRef.current?.focus(); }
  }, [initial, inputRef]);
  useLayoutEffect(() => {                                  // the box grows with the text, up to six lines
    const el = inputRef.current;
    if (!el) return;
    el.style.height = "auto";
    el.style.height = `${Math.min(el.scrollHeight, 168)}px`;
  }, [text, inputRef]);

  const slash = text.startsWith("/") && !text.includes("\n") ? text.slice(1).toLowerCase().trim() : null;
  const items: SlashItem[] = useMemo(() => {
    if (slash === null) return [];
    return modules.filter((m) => !slash || m.key.startsWith(slash) || m.title.toLowerCase().includes(slash))
      .flatMap((m) => m.questions.map((q) => ({ module: m, q }))).slice(0, 12);
  }, [slash, modules]);
  useEffect(() => setCursor(0), [slash]);

  const pick = (s: Suggestion) => {
    if (s.prompt.endsWith(" ")) { setText(s.prompt); inputRef.current?.focus(); return; }   // needs a name: let the user finish it
    setText("");
    onSend(s.prompt, s.mode);
  };
  const submit = () => {
    if (busy || !text.trim() || !left) return;
    if (items.length) { pick(items[cursor]!.q); return; }
    const t = text;
    setText("");
    onSend(t);
  };
  const onKey = (e: KeyboardEvent<HTMLTextAreaElement>) => {
    if (items.length) {
      if (e.key === "ArrowDown") { e.preventDefault(); setCursor((c) => (c + 1) % items.length); return; }
      if (e.key === "ArrowUp") { e.preventDefault(); setCursor((c) => (c - 1 + items.length) % items.length); return; }
      if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); setText(""); return; }
    }
    if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); submit(); }
  };

  return (
    <div className={`ai-compose${wide ? " ai-compose-wide" : ""}`}>
      <div className="ai-modes" role="radiogroup" aria-label="Assistant mode">
        {MODES.map((m) => (
          <button key={m.key} type="button" role="radio" aria-checked={mode === m.key} className={mode === m.key ? "on" : undefined}
            onClick={() => setMode(m.key)} title={m.hint}>
            {m.label}
          </button>
        ))}
        <span className="ai-hint">{MODES.find((m) => m.key === mode)!.hint}</span>
      </div>
      <div className="ai-input-wrap">
        {items.length > 0 && (
          <ul className="ai-slash" role="listbox" id="ai-slash" aria-label="Ready questions">
            {items.map((it, i) => (
              <li key={`${it.module.key}-${it.q.label}`} role="option" aria-selected={i === cursor}
                className={i === cursor ? "on" : undefined} onMouseDown={(e) => { e.preventDefault(); pick(it.q); }}
                onMouseEnter={() => setCursor(i)}>
                <span className="ai-slash-mod" style={{ color: it.module.accent }}>/{it.module.key}</span>
                <span>{it.q.label}</span>
              </li>
            ))}
          </ul>
        )}
        <label className="sr-only" htmlFor="ai-input">Your question</label>
        <textarea id="ai-input" ref={inputRef} rows={1} value={text} onChange={(e) => setText(e.target.value)} onKeyDown={onKey}
          aria-controls={items.length ? "ai-slash" : undefined} aria-autocomplete="list"
          placeholder={left ? (dataOn ? "Ask about any module, or type / for ready questions…" : "Ask an HR question, or ask for a draft…") : "Today's limit is reached."}
          disabled={!left && !busy} />
        {busy
          ? <button type="button" className="ai-send ai-stop" onClick={onStop} aria-label="Stop generating"><span className="ai-stop-square" /></button>
          : <button type="button" className="ai-send" onClick={submit} disabled={!text.trim() || !left} aria-label="Send">
              <Icon name="arrow" />
            </button>}
      </div>
      <p className="ai-compose-foot">
        <span>Enter to send · Shift+Enter for a new line · / for ready questions</span>
        <span className={left < 10 ? "ai-low" : undefined}>{left} of {limit} questions left today</span>
      </p>
      <p className="ai-privacy">
        {dataOn ? "Read-only: reads only what you can see, never runs jobs, changes data or sends emails. " : ""}
        PAN, Aadhaar, phone and bank numbers are masked before sending. Check answers before you use them.
      </p>
    </div>
  );
}

export function EmptyNote({ children }: { children: ReactNode }) {
  return <p className="ai-note ai-empty-note">{children}</p>;
}

export { MODULES };
