/** The conversation and the message box: the same in the drawer and on the full page. */
import { useEffect, useRef, useState } from "react";
import { modulesFor, pageSuggestions, type Suggestion } from "./content";
import { useSmoothScroll } from "./motion";
import { Composer, Conversation, Welcome, type AiStatus } from "./parts";
import { useAssistant, type Mode } from "./useAssistant";

export function ChatPanel({ status, page, userName, permissions, onAsked, compact = false, wide = false, selectedId, onSelect }: {
  status: AiStatus; page?: string; userName: string; permissions?: string[]; onAsked: () => void;
  compact?: boolean; wide?: boolean; selectedId?: number | null; onSelect?: (id: number) => void;
}) {
  const [mode, setMode] = useState<Mode>("auto");
  const [prefill, setPrefill] = useState<{ text: string; n: number } | null>(null);
  const { turns, busy, send, regenerate, stop } = useAssistant(onAsked);
  const input = useRef<HTMLTextAreaElement>(null);
  const body = useRef<HTMLDivElement>(null);
  const inner = useRef<HTMLDivElement>(null);
  const scrollToEnd = useSmoothScroll(body, inner);
  const near = useRef(true);                         // follow the answer only while the reader is at the bottom
  const count = turns.length;
  useEffect(() => { near.current = true; }, [count]);
  useEffect(() => {                                  // the welcome screen starts at the top; a conversation follows the answer
    if (!turns.length) body.current?.scrollTo?.({ top: 0 });
    else if (near.current) scrollToEnd();
  }, [turns, scrollToEnd]);
  useEffect(() => { setTimeout(() => input.current?.focus(), 0); }, []);

  const left = Math.max(0, status.daily_limit - status.used_today);
  const dataOn = status.data_access !== false;
  const modules = modulesFor(permissions, dataOn);
  const ask = (text: string, m: Mode = mode) => {
    if (busy || !text.trim() || !left) return;
    void send(text, m, page);
  };
  const pick = (s: Suggestion) => {
    if (s.prompt.endsWith(" ")) { setPrefill({ text: s.prompt, n: Date.now() }); return; }   // needs a name: the user finishes it
    if (s.mode) setMode(s.mode);
    ask(s.prompt, s.mode ?? mode);
  };

  return (
    <div className="ai-panel">
      <div className="ai-body" ref={body}
        onScroll={(e) => { const el = e.currentTarget; near.current = el.scrollHeight - el.scrollTop - el.clientHeight < 96; }}>
        <div ref={inner} className="ai-body-inner">
          {turns.length === 0
            ? <Welcome name={userName} dataOn={dataOn} modules={modules} extra={pageSuggestions(page)} onPick={pick} compact={compact} />
            : <Conversation turns={turns} busy={busy} onRegenerate={() => void regenerate(mode, page)} onFollow={pick}
                selectedId={selectedId} onSelect={onSelect} />}
        </div>
      </div>
      <Composer busy={busy} left={left} limit={status.daily_limit} mode={mode} setMode={setMode} dataOn={dataOn} modules={modules}
        onSend={(text, m) => { if (m) setMode(m); ask(text, m ?? mode); }} onStop={stop} inputRef={input} initial={prefill} wide={wide} />
    </div>
  );
}
