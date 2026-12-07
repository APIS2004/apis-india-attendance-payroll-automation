import { useEffect, useLayoutEffect, useRef, useState, type KeyboardEvent } from "react";
import { api } from "../../api/client";
import { Icon } from "../../components/icons";
import { Markdown } from "./Markdown";
import { useAssistant, type ActionCard, type ChatTurn, type Mode } from "./useAssistant";
import "./assistant.css";

export interface AiStatus {
  enabled: boolean;
  providers: { name: string; label: string; model: string; configured: boolean }[];
  data_access?: boolean;
  daily_limit: number;
  used_today: number;
}

const MODES: { key: Mode; label: string; hint: string }[] = [
  { key: "auto", label: "Auto", hint: "Picks for you: portal data and actions go to Quick Assist, drafting to Deep Analyst." },
  { key: "quick", label: "Quick Assist", hint: "Fast answers. Reads portal data and can prepare syncs and jobs for you to confirm." },
  { key: "deep", label: "Deep Analyst", hint: "Careful drafting and analysis: letters, policies, appraisals. Does not see portal data." },
];

interface Suggestion { label: string; prompt: string; mode?: Mode }

// suggestions for the page the user has open (by page slug), then general ones
const PAGE_SUGGESTIONS: [RegExp, Suggestion[]][] = [
  [/^command-centre$/, [{ label: "What needs my attention today?", prompt: "What needs HR's attention today? Use the Command Centre." },
                       { label: "Today's Head Office attendance", prompt: "Summarise the latest Head Office attendance day by HOD." }]],
  [/^(home|insights|reports|employee-report)$/, [{ label: "Summarise the latest day", prompt: "Summarise the latest Head Office attendance day: totals, absent, late, and the HODs with the lowest attendance." },
                                                 { label: "Who was late?", prompt: "Who was late on the latest Head Office day? Group by HOD." }]],
  [/^(mail|sales-mail|emails|sales-emails)$/, [{ label: "Emails waiting for approval", prompt: "Which daily emails are still waiting for approval, and for which days?" }]],
  [/^(upload|api-mode|api-mode-settings|sales-upload)$/, [{ label: "What still needs uploading?", prompt: "What does Pocket HRMS cover today and what is still manual? Use the API coverage." }]],
  [/^sync-centre$/, [{ label: "Did the last sync work?", prompt: "When did each Pocket HRMS sync last run, and did any fail?" },
                     { label: "Sync Pocket HRMS now", prompt: "Sync Pocket HRMS now (employees and attendance)." }]],
  [/^(automation|sales-automation)$/, [{ label: "Job schedule and last runs", prompt: "When do the scheduled jobs run, and how did the last runs go?" },
                                       { label: "Run yesterday's daily job", prompt: "Run yesterday's Head Office daily job, emails waiting for approval." }]],
  [/^sales/, [{ label: "Latest Field Sales day", prompt: "Summarise the latest Field Sales day: attendance and teams with the lowest attendance." },
              { label: "Warning signs to check", prompt: "Which Field Sales warning signs still need checking?" }]],
  [/^(staff-management|employees)$/, [{ label: "Find a person", prompt: "Find employee " }]],
  [/^payroll/, [{ label: "Latest payroll run", prompt: "Summarise the latest payroll run and anything waiting for approval." }]],
];
const GENERAL: Suggestion[] = [
  { label: "Draft a leave application", mode: "quick",
    prompt: "Draft a short, formal leave application email from an employee to their reporting manager. Leave placeholders for name, dates, leave type and reason." },
  { label: "Appraisal self-review template", mode: "deep",
    prompt: "Create an annual appraisal self-review template for APIS India employees: sections, guiding questions, a rating scale and space for goals for next year. Present it as a table where useful." },
  { label: "New joiner onboarding guide", mode: "deep",
    prompt: "Prepare a new joiner onboarding guide for APIS India: a checklist for day 1, week 1 and month 1, documents to collect, and who is responsible for each step (HR, manager, IT, admin)." },
];

const MASK_LABEL: Record<string, string> = {
  EMAIL: "email", PAN: "PAN", AADHAAR: "Aadhaar", IFSC: "IFSC", PHONE: "phone number", ACCOUNT_NO: "account number", EMPLOYEE_CODE: "employee code",
};

function maskedNote(masked: Record<string, number> | undefined): string | null {
  const parts = Object.entries(masked ?? {}).map(([k, n]) => `${n} ${MASK_LABEL[k] ?? k}${n > 1 ? "s" : ""}`);
  return parts.length ? `Masked before sending: ${parts.join(", ")}.` : null;
}

function greeting(name: string): string {
  const h = new Date().getHours();
  const first = name.split(/\s+/)[0] || "";
  return `${h < 12 ? "Good morning" : h < 17 ? "Good afternoon" : "Good evening"}${first ? `, ${first}` : ""}`;
}

function time(d: Date): string {
  return d.toLocaleTimeString("en-IN", { hour: "numeric", minute: "2-digit" });
}

function HiveMark() {
  return (
    <svg className="ai-mark" viewBox="0 0 24 24" aria-hidden="true">
      <ellipse cx="12" cy="6" rx="3.2" ry="1.8" fill="#f2a72b" />
      <ellipse cx="12" cy="9.4" rx="5.6" ry="2.3" fill="#f7b733" />
      <ellipse cx="12" cy="13.3" rx="7" ry="2.6" fill="#f2a72b" />
      <ellipse cx="12" cy="17.2" rx="5.4" ry="2.3" fill="#e59a1f" />
      <ellipse cx="12" cy="14" rx="1.9" ry="1.6" fill="#5a3008" />
    </svg>
  );
}

function Steps({ steps, streaming }: { steps: ChatTurn["steps"]; streaming?: boolean }) {
  if (!steps?.length) return null;
  const done = steps.filter((s) => s.status === "done").length;
  const failed = steps.filter((s) => s.status === "failed").length;
  const running = steps.some((s) => s.status === "running");
  return (
    <details className="ai-steps" open={running || streaming}>
      <summary>
        {running ? <span className="ai-spinner" aria-hidden="true" /> : <Icon name="check" className="ai-steps-icon" />}
        {running ? "Reading the portal…" : `Read ${done} portal page${done === 1 ? "" : "s"}`}
        {failed ? <span className="ai-steps-failed"> · {failed} not available</span> : null}
      </summary>
      <ul>
        {steps.map((s) => (
          <li key={s.id} className={`ai-step ai-step-${s.status}`}>
            <span className="ai-step-dot" aria-hidden="true" />{s.label}
            <span className="sr-only"> ({s.status})</span>
          </li>
        ))}
      </ul>
    </details>
  );
}

function ActionCardView({ card, onConfirm, onDismiss }: { card: ActionCard; onConfirm: () => void; onDismiss: () => void }) {
  return (
    <div className={`ai-action ai-action-${card.state ?? "proposed"}`} role="group" aria-label={card.label}>
      <div className="ai-action-head">
        <Icon name="flag" className="ai-action-icon" />
        <strong>{card.label}</strong>
      </div>
      <p className="ai-action-effect">{card.effect}</p>
      {card.details.length > 0 && <ul className="ai-action-details">{card.details.map((d) => <li key={d}>{d}</li>)}</ul>}
      {!card.allowed && <p className="ai-action-warn">You do not have the permission this needs ({card.permission}).</p>}
      {card.state === "proposed" && (
        <div className="ai-action-buttons">
          <button type="button" className="btn btn-primary btn-small" onClick={onConfirm} disabled={!card.allowed}>Confirm and run</button>
          <button type="button" className="btn btn-ghost btn-small" onClick={onDismiss}>Not now</button>
        </div>
      )}
      {card.state === "running" && <p className="ai-action-status" role="status"><span className="ai-spinner" aria-hidden="true" /> Running…</p>}
      {card.state === "done" && <p className="ai-action-status ai-ok" role="status">Done. {card.result}</p>}
      {card.state === "failed" && <p className="ai-action-status ai-error" role="alert">Not done: {card.result}</p>}
      {card.state === "dismissed" && <p className="ai-action-status ai-note">Not run.</p>}
    </div>
  );
}

function Answer({ turn, question, last, busy, onRegenerate, onConfirm, onDismiss }: {
  turn: ChatTurn; question: string; last: boolean; busy: boolean; onRegenerate: () => void;
  onConfirm: (c: ActionCard) => void; onDismiss: (c: ActionCard) => void;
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
  return (
    <div className="ai-row ai-row-assistant">
      <span className="ai-avatar" aria-hidden="true"><HiveMark /></span>
      <div className="ai-msg ai-msg-assistant">
        <Steps steps={turn.steps} streaming={turn.streaming} />
        {turn.streaming && !turn.content && !turn.error && !(turn.steps ?? []).some((s) => s.status === "running") && (
          <div className="ai-typing" role="status" aria-label="The assistant is writing"><span /><span /><span /></div>
        )}
        {turn.content && <Markdown text={turn.content} />}
        {(turn.actions ?? []).map((c) => (
          <ActionCardView key={c.id} card={c} onConfirm={() => onConfirm(c)} onDismiss={() => onDismiss(c)} />
        ))}
        {turn.stopped && <p className="ai-note">Stopped.</p>}
        {turn.error && <p className="ai-error" role="alert">{turn.error}</p>}
        {!turn.streaming && (m || turn.content || turn.error) && (
          <div className="ai-msg-foot">
            {who && <span className="ai-note" title={m?.model}>{who}{m?.data ? " · from portal data" : ""} · {time(turn.at)}</span>}
            {m?.fallback && <span className="ai-note">{m.fallback.from} was unavailable, so {m.label} answered</span>}
            {masked && <span className="ai-note">{masked}</span>}
            <span className="ai-foot-actions">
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
      </div>
    </div>
  );
}

export function AssistantDrawer({ open, onClose, status, onAsked, page, userName = "" }: {
  open: boolean; onClose: () => void; status: AiStatus; onAsked: () => void;
  /** slug of the page the user has open: the assistant can explain that page */
  page?: string;
  userName?: string;
}) {
  const [mode, setMode] = useState<Mode>("auto");
  const [text, setText] = useState("");
  const [wide, setWide] = useState(false);
  const { turns, busy, send, regenerate, runAction, dismissAction, stop, clear } = useAssistant(onAsked);
  const input = useRef<HTMLTextAreaElement>(null);
  const end = useRef<HTMLDivElement>(null);
  const opener = useRef<Element | null>(null);

  useEffect(() => {
    if (open) {
      opener.current = document.activeElement;
      setTimeout(() => input.current?.focus(), 0);
    } else if (opener.current instanceof HTMLElement) {
      opener.current.focus();                              // back to the button that opened it
    }
  }, [open]);
  useEffect(() => { end.current?.scrollIntoView?.({ block: "end" }); }, [turns]);
  useLayoutEffect(() => {                                  // the composer grows with the text, up to six lines
    const el = input.current;
    if (!el) return;
    el.style.height = "auto";
    el.style.height = `${Math.min(el.scrollHeight, 168)}px`;
  }, [text, open]);

  if (!open) return null;
  const left = Math.max(0, status.daily_limit - status.used_today);
  const dataOn = status.data_access !== false;
  const ask = (prompt: string, m: Mode = mode) => {
    if (busy || !prompt.trim()) return;
    setText("");
    void send(prompt, m, page);
  };
  const pick = (s: Suggestion) => {
    if (s.prompt.endsWith(" ")) { setText(s.prompt); input.current?.focus(); return; }   // needs a name: let the user finish it
    if (s.mode) setMode(s.mode);
    ask(s.prompt, s.mode ?? mode);
  };
  const onKey = (e: KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); ask(text); }
  };
  const suggestions = [...(PAGE_SUGGESTIONS.find(([re]) => page && re.test(page))?.[1] ?? []), ...GENERAL].slice(0, 5);
  const lastAnswer = [...turns].reverse().find((t) => t.role === "assistant");

  return (
    <>
      <div className="ai-scrim" onClick={onClose} aria-hidden="true" />
      <aside className={`ai-drawer${wide ? " ai-wide" : ""}`} role="dialog" aria-modal="true" aria-labelledby="ai-title"
        onKeyDown={(e) => { if (e.key === "Escape") onClose(); }}>
        <header className="ai-head">
          <span className="ai-head-mark" aria-hidden="true"><HiveMark /></span>
          <div className="ai-head-text">
            <h2 id="ai-title">APISIQ</h2>
            <span className="ai-head-sub">
              <span className={`ai-dot${dataOn ? " on" : ""}`} aria-hidden="true" />
              {dataOn ? "Connected to portal data · read-only, as you" : "General HR help · no portal data"}
            </span>
          </div>
          {turns.length > 0 && <button type="button" className="ai-icon-btn" onClick={clear}>New chat</button>}
          <button type="button" className="ai-close" onClick={() => setWide((w) => !w)} aria-pressed={wide}
            aria-label={wide ? "Narrow APISIQ" : "Widen APISIQ"}>
            <Icon name={wide ? "arrow" : "switch"} />
          </button>
          <button type="button" className="ai-close" onClick={onClose} aria-label="Close APISIQ"><Icon name="close" /></button>
        </header>

        <div className="ai-modebar">
          <div className="ai-modes" role="radiogroup" aria-label="Assistant mode">
            {MODES.map((m) => (
              <button key={m.key} type="button" role="radio" aria-checked={mode === m.key} className={mode === m.key ? "on" : undefined}
                onClick={() => setMode(m.key)} title={m.hint}>
                {m.label}
              </button>
            ))}
          </div>
          <p className="ai-hint">{MODES.find((m) => m.key === mode)!.hint}</p>
        </div>

        <div className="ai-body">
          {turns.length === 0 ? (
            <div className="ai-empty">
              <h3>{greeting(userName)}</h3>
              <p>{dataOn
                ? "Ask about attendance, staff, emails, syncs, Field Sales or payroll - I read the portal for you. Or ask me to draft something."
                : "Ask an HR question or ask me to draft something."}</p>
              <div className="ai-chips">
                {suggestions.map((s) => (
                  <button key={s.label} type="button" className="ai-chip" onClick={() => pick(s)}>{s.label}</button>
                ))}
              </div>
            </div>
          ) : (
            <div className="ai-log" aria-live="polite" aria-busy={busy}>
              {turns.map((t, i) => (t.role === "user"
                ? <div key={t.id} className="ai-row ai-row-user"><div className="ai-msg ai-msg-user">{t.content}</div></div>
                : <Answer key={t.id} turn={t} last={t === lastAnswer} busy={busy}
                    question={turns.slice(0, i).reverse().find((u) => u.role === "user")?.content ?? ""}
                    onRegenerate={() => void regenerate(mode, page)}
                    onConfirm={(c) => void runAction(t.id, c)} onDismiss={(c) => dismissAction(t.id, c.id)} />))}
              <div ref={end} />
            </div>
          )}
        </div>

        <div className="ai-compose">
          <div className="ai-input-wrap">
            <label className="sr-only" htmlFor="ai-input">Your question</label>
            <textarea id="ai-input" ref={input} rows={1} value={text} onChange={(e) => setText(e.target.value)} onKeyDown={onKey}
              placeholder={left ? "Ask about the portal, or ask for a draft…" : "Today's limit is reached."} disabled={!left && !busy} />
            {busy
              ? <button type="button" className="ai-send ai-stop" onClick={stop} aria-label="Stop generating"><span className="ai-stop-square" /></button>
              : <button type="button" className="ai-send" onClick={() => ask(text)} disabled={!text.trim() || !left} aria-label="Send">
                  <Icon name="arrow" />
                </button>}
          </div>
          <p className="ai-compose-foot">
            <span>Enter to send · Shift+Enter for a new line</span>
            <span>{left} of {status.daily_limit} questions left today</span>
          </p>
          <p className="ai-privacy">
            {dataOn ? "Reads only what you can see. Actions run only after you confirm. " : ""}
            PAN, Aadhaar, phone and bank numbers are masked before sending. Check answers before you use them.
          </p>
        </div>
      </aside>
    </>
  );
}
