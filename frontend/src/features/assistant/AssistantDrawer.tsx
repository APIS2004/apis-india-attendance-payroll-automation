import { useEffect, useRef, useState, type KeyboardEvent } from "react";
import { Icon } from "../../components/icons";
import { Markdown } from "./Markdown";
import { useAssistant, type ChatTurn, type Mode } from "./useAssistant";
import "./assistant.css";

export interface AiStatus {
  enabled: boolean;
  providers: { name: string; label: string; model: string; configured: boolean }[];
  daily_limit: number;
  used_today: number;
}

const MODES: { key: Mode; icon: string; label: string; hint: string }[] = [
  { key: "quick", icon: "⚡", label: "Quick Assist", hint: "Fast, short answers: leave rules, holidays, quick replies." },
  { key: "deep", icon: "🧠", label: "Deep Analyst", hint: "Careful drafting: letters, policy summaries, appraisals, onboarding plans." },
];

const STARTERS: { label: string; mode: Mode; prompt: string }[] = [
  { label: "Draft a leave application", mode: "quick",
    prompt: "Draft a short, formal leave application email from an employee to their reporting manager. Leave placeholders for name, dates, leave type and reason." },
  { label: "Appraisal self-review template", mode: "deep",
    prompt: "Create an annual appraisal self-review template for APIS India employees: sections, guiding questions, a rating scale and space for goals for next year. Present it as a table where useful." },
  { label: "HR policy overview", mode: "deep",
    prompt: "Give an overview of the HR policies a mid-sized Indian manufacturing and FMCG company like APIS India usually has, with one line on what each covers. Say clearly which parts are common practice rather than APIS India's own policy." },
  { label: "New joiner onboarding guide", mode: "deep",
    prompt: "Prepare a new joiner onboarding guide for APIS India: a checklist for day 1, week 1 and month 1, documents to collect, and who is responsible for each step (HR, manager, IT, admin)." },
  { label: "Upcoming holidays", mode: "quick", prompt: "Which company holidays fall in the rest of this month and next month?" },
];

const MASK_LABEL: Record<string, string> = {
  EMAIL: "email", PAN: "PAN", AADHAAR: "Aadhaar", IFSC: "IFSC", PHONE: "phone number", ACCOUNT_NO: "account number", EMPLOYEE_CODE: "employee code",
};

function maskedNote(masked: Record<string, number>): string | null {
  const parts = Object.entries(masked).map(([k, n]) => `${n} ${MASK_LABEL[k] ?? k}${n > 1 ? "s" : ""}`);
  return parts.length ? `Masked before sending: ${parts.join(", ")}.` : null;
}

function Answer({ turn }: { turn: ChatTurn }) {
  const [copied, setCopied] = useState(false);
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(turn.content);
      setCopied(true);
      setTimeout(() => setCopied(false), 1500);
    } catch { /* clipboard blocked: nothing to do */ }
  };
  const m = turn.meta;
  const masked = m ? maskedNote(m.masked) : null;
  return (
    <div className="ai-msg ai-msg-assistant">
      {turn.streaming && !turn.content && !turn.error && (
        <div className="ai-typing" role="status" aria-label="The assistant is writing"><span /><span /><span /></div>
      )}
      {turn.content && <Markdown text={turn.content} />}
      {turn.stopped && <p className="ai-note">Stopped.</p>}
      {turn.error && <p className="ai-error" role="alert">{turn.error}</p>}
      {(m || (turn.content && !turn.streaming)) && (
        <div className="ai-msg-foot">
          {m && <span className="ai-note">{m.label}{m.fallback ? ` · ${m.fallback.from} was unavailable, so ${m.label} answered` : ""}</span>}
          {masked && <span className="ai-note">{masked}</span>}
          {turn.content && !turn.streaming && (
            <button type="button" className="btn btn-ghost btn-small" onClick={() => void copy()}>{copied ? "Copied" : "Copy"}</button>
          )}
        </div>
      )}
    </div>
  );
}

export function AssistantDrawer({ open, onClose, status, onAsked, page }: {
  open: boolean; onClose: () => void; status: AiStatus; onAsked: () => void;
  /** slug of the page the user has open: the assistant can explain that page */
  page?: string;
}) {
  const [mode, setMode] = useState<Mode>("quick");
  const [text, setText] = useState("");
  const { turns, busy, send, stop, clear } = useAssistant(onAsked);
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

  if (!open) return null;
  const left = Math.max(0, status.daily_limit - status.used_today);
  const ask = (prompt: string, m: Mode = mode) => {
    if (busy || !prompt.trim()) return;
    setMode(m);
    setText("");
    void send(prompt, m, page);
  };
  const onKey = (e: KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); ask(text); }
  };

  return (
    <>
      <div className="ai-scrim" onClick={onClose} aria-hidden="true" />
      <aside className="ai-drawer" role="dialog" aria-modal="true" aria-labelledby="ai-title"
        onKeyDown={(e) => { if (e.key === "Escape") onClose(); }}>
        <header className="ai-head">
          <h2 id="ai-title">HR Assistant</h2>
          {turns.length > 0 && <button type="button" className="btn btn-ghost btn-small" onClick={clear}>New chat</button>}
          <button type="button" className="ai-close" onClick={onClose} aria-label="Close HR Assistant"><Icon name="close" /></button>
        </header>

        <div className="ai-modes" role="radiogroup" aria-label="Assistant mode">
          {MODES.map((m) => (
            <button key={m.key} type="button" role="radio" aria-checked={mode === m.key} className={mode === m.key ? "on" : undefined}
              onClick={() => setMode(m.key)}>
              <span aria-hidden="true">{m.icon}</span> {m.label}
            </button>
          ))}
        </div>
        <p className="ai-hint">{MODES.find((m) => m.key === mode)!.hint}</p>

        <div className="ai-body">
          {turns.length === 0 ? (
            <div className="ai-empty">
              <p>Ask about HR work, or start with one of these:</p>
              <div className="ai-chips">
                {STARTERS.map((s) => (
                  <button key={s.label} type="button" className="ai-chip" onClick={() => ask(s.prompt, s.mode)}>{s.label}</button>
                ))}
              </div>
            </div>
          ) : (
            <div className="ai-log" aria-live="polite" aria-busy={busy}>
              {turns.map((t) => (t.role === "user"
                ? <div key={t.id} className="ai-msg ai-msg-user">{t.content}</div>
                : <Answer key={t.id} turn={t} />))}
              <div ref={end} />
            </div>
          )}
        </div>

        <div className="ai-compose">
          <p className="ai-privacy">
            Don't paste personal details. PAN, Aadhaar, phone numbers, emails and employee codes are masked automatically, and
            the assistant cannot see portal data. Check answers before you use them.
          </p>
          <label className="sr-only" htmlFor="ai-input">Your question</label>
          <textarea id="ai-input" ref={input} rows={3} value={text} onChange={(e) => setText(e.target.value)} onKeyDown={onKey}
            placeholder={left ? "Ask a question… (Enter to send, Shift+Enter for a new line)" : "Today's limit is reached."} disabled={!left && !busy} />
          <div className="ai-compose-row">
            <span className="ai-note">{left} of {status.daily_limit} questions left today</span>
            {busy
              ? <button type="button" className="btn" onClick={stop}>Stop generating</button>
              : <button type="button" className="btn" onClick={() => ask(text)} disabled={!text.trim() || !left}>Send</button>}
          </div>
        </div>
      </aside>
    </>
  );
}
