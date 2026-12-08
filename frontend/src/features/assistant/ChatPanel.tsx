/** The conversation and the message box. Empty: greeting with the box in the middle (ChatGPT-style). */
import { useEffect, useRef, useState } from "react";
import { modulesFor, pageSuggestions, type ModuleCard, type Suggestion } from "./content";
import { useSmoothScroll } from "./motion";
import { Composer, Conversation, Welcome, type AiStatus } from "./parts";
import { useAssistant, type Mode } from "./useAssistant";

/** A few starting points: the open page's, then one per main module; the rest are behind "/". */
function starters(modules: ModuleCard[], page?: string): Suggestion[] {
  const pick = ["ho", "sales", "fresh", "draft"]
    .map((k) => modules.find((m) => m.key === k)?.questions[0])
    .filter((q): q is Suggestion => !!q && !q.prompt.endsWith(" "));
  const all = [...pageSuggestions(page), ...pick];
  return all.filter((s, i) => all.findIndex((x) => x.label === s.label) === i).slice(0, 5);
}

export function ChatPanel({ status, page, userName, permissions, onAsked, selectedId, onSelect }: {
  status: AiStatus; page?: string; userName: string; permissions?: string[]; onAsked: () => void;
  selectedId?: number | null; onSelect?: (id: number) => void;
}) {
  const [mode, setMode] = useState<Mode>("auto");
  const [prefill, setPrefill] = useState<{ text: string; n: number } | null>(null);
  const { turns, busy, send, regenerate, stop } = useAssistant(onAsked);
  const input = useRef<HTMLTextAreaElement>(null);
  const body = useRef<HTMLDivElement>(null);
  const inner = useRef<HTMLDivElement>(null);
  const count = turns.length;
  const empty = count === 0;
  const scrollToEnd = useSmoothScroll(body, inner, !empty);   // the scroll area exists once there is a conversation
  const near = useRef(true);                         // follow the answer only while the reader is at the bottom
  useEffect(() => { near.current = true; }, [count]);
  useEffect(() => {
    if (turns.length && near.current) scrollToEnd();
  }, [turns, scrollToEnd]);
  useEffect(() => { setTimeout(() => input.current?.focus(), 0); }, [empty]);   // the box moves: keep the focus in it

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
  const composer = (
    <Composer busy={busy} left={left} limit={status.daily_limit} mode={mode} setMode={setMode} dataOn={dataOn} modules={modules}
      onSend={(text, m) => { if (m) setMode(m); ask(text, m ?? mode); }} onStop={stop} inputRef={input} initial={prefill} />
  );

  if (empty) {
    return (
      <div className="ai-panel ai-panel-empty">
        <Welcome name={userName} suggestions={starters(modules, page)} onPick={pick}>{composer}</Welcome>
      </div>
    );
  }
  return (
    <div className="ai-panel">
      <div className="ai-body" ref={body}
        onScroll={(e) => { const el = e.currentTarget; near.current = el.scrollHeight - el.scrollTop - el.clientHeight < 96; }}>
        <div ref={inner} className="ai-body-inner">
          <Conversation turns={turns} busy={busy} onRegenerate={() => void regenerate(mode, page)} onFollow={pick}
            selectedId={selectedId} onSelect={onSelect} />
        </div>
      </div>
      {composer}
    </div>
  );
}
