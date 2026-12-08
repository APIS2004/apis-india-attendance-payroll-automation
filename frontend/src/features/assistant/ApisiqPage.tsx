/**
 * APISIQ full page: conversations on the left, the chat in the middle, the evidence behind the selected answer on the
 * right. Shares its conversations with the drawer (one store under Layout), kept in memory only. Read-only.
 */
import { useState } from "react";
import { useApi } from "../../api/useApi";
import { useAuth } from "../../auth/AuthContext";
import { Icon } from "../../components/icons";
import { Loading, Notice } from "../../components/ui";
import { ChatPanel } from "./ChatPanel";
import { GroundingRing, maskedNote, Orb, Steps, time, type AiStatus } from "./parts";
import { AssistantContext, useAssistantState, useAssistantStore, type ChatTurn } from "./store";
import "./assistant.css";

function ago(d: Date): string {
  const mins = Math.round((Date.now() - d.getTime()) / 60000);
  return mins < 1 ? "just now" : mins < 60 ? `${mins} min ago` : time(d);
}

/** Where the selected answer came from: lookups with source and date, the figure check, the model and what was masked. */
export function EvidencePanel({ turn }: { turn: ChatTurn | undefined }) {
  if (!turn) {
    return (
      <div className="ai-evidence-empty">
        <Icon name="check" />
        <p>Ask a question about portal data. Each lookup, its source and how current it is shows here, with a check of every figure.</p>
      </div>
    );
  }
  const m = turn.meta;
  const masked = m ? maskedNote(m.masked) : null;
  const sources = [...new Set((turn.steps ?? []).filter((s) => s.status === "done" && s.source).map((s) => `${s.source}${s.as_of ? ` · ${s.as_of}` : ""}`))];
  return (
    <div className="ai-evidence-body">
      <GroundingRing meta={m} />
      {m?.grounding && m.grounding.untraced > 0 && m.grounding.examples.length > 0 && (
        <p className="ai-note ai-untraced" role="note">Not traced: {m.grounding.examples.join(", ")}</p>
      )}
      <dl className="ai-facts">
        {m && <><dt>Answered by</dt><dd title={m.model}>{m.auto ? `Auto · ${m.label}` : m.label}</dd></>}
        {m && <><dt>Model</dt><dd className="ai-mono">{m.model}</dd></>}
        <dt>Data</dt><dd>{m?.data ? "Live portal data (read-only)" : "No portal data"}</dd>
        {turn.ms != null && <><dt>Time</dt><dd>{(turn.ms / 1000).toFixed(1)} s{m?.cached ? " · cached" : ""}</dd></>}
        {m?.fallback && <><dt>Fallback</dt><dd>{m.fallback.from} was unavailable</dd></>}
        {masked && <><dt>Masked</dt><dd>{masked.replace("Masked before sending: ", "")}</dd></>}
      </dl>
      {sources.length > 0 && (
        <section className="ai-sources" aria-label="Sources">
          <h4>Sources</h4>
          <ul>{sources.map((s) => <li key={s}>{s}</li>)}</ul>
        </section>
      )}
      {(turn.steps?.length ?? 0) > 0 && (
        <section aria-label="Lookups"><h4>Lookups</h4><Steps steps={turn.steps} streaming={turn.streaming} detailed /></section>
      )}
      {(m?.references?.length ?? 0) > 0 && (
        <section className="ai-sources" aria-label="References"><h4>References</h4><ul>{m!.references!.map((r) => <li key={r}>{r}</li>)}</ul></section>
      )}
    </div>
  );
}

export function ApisiqPage() {
  const { me } = useAuth();
  const status = useApi<AiStatus>("/v1/ai/status");
  const store = useAssistantStore();
  const state = useAssistantState(store);
  const [picked, setPicked] = useState<number | null>(null);
  const [showThreads, setShowThreads] = useState(false);
  const [showEvidence, setShowEvidence] = useState(false);

  if (status.loading && !status.data) return <Loading />;
  if (status.error) return <Notice kind="fail">APISIQ is not reachable right now: {status.error.message}</Notice>;
  if (!status.data?.enabled) {
    return (
      <div className="ai-off">
        <Orb size={120} />
        <h1>APISIQ is switched off</h1>
        <p>An administrator can switch it on in Settings once an AI provider is configured.</p>
      </div>
    );
  }
  const s = status.data;
  const dataOn = s.data_access !== false;
  const active = state.threads.find((t) => t.id === state.activeId);
  const answers = (active?.turns ?? []).filter((t) => t.role === "assistant");
  const selected = answers.find((t) => t.id === picked) ?? [...answers].reverse().find((t) => t.meta?.data || t.steps?.length) ?? answers.at(-1);
  const select = (id: number) => { setPicked(id); setShowEvidence(true); };

  return (
    <AssistantContext.Provider value={store}>
    <div className={`ai-page${showThreads ? " show-threads" : ""}${showEvidence ? " show-evidence" : ""}`}>
      <aside className="ai-threads" aria-label="Conversations">
        <button type="button" className="ai-new" onClick={() => { store.newThread(); setPicked(null); setShowThreads(false); }} disabled={state.busy}>
          <Icon name="plus" /> New chat
        </button>
        <h3>Conversations</h3>
        {state.threads.length === 0
          ? <p className="ai-note">Your conversations show here until you close or reload the tab. Nothing is saved.</p>
          : (
            <ul>
              {state.threads.map((t) => (
                <li key={t.id} className={t.id === state.activeId ? "on" : undefined}>
                  <button type="button" className="ai-thread" aria-current={t.id === state.activeId ? "true" : undefined}
                    onClick={() => { store.select(t.id); setPicked(null); setShowThreads(false); }} disabled={state.busy}>
                    <span className="ai-thread-title">{t.title}</span>
                    <span className="ai-thread-meta">{Math.ceil(t.turns.length / 2)} question{t.turns.length > 2 ? "s" : ""} · {ago(t.at)}</span>
                  </button>
                  <button type="button" className="ai-thread-del" aria-label={`Delete conversation: ${t.title}`}
                    onClick={() => store.remove(t.id)} disabled={state.busy && t.id === state.activeId}><Icon name="trash" /></button>
                </li>
              ))}
            </ul>
          )}
        <div className="ai-threads-foot">
          <span className={`ai-dot${dataOn ? " on" : ""}`} aria-hidden="true" />
          {dataOn ? "Live portal data, read-only, as you" : "General HR help, no portal data"}
        </div>
      </aside>

      <section className="ai-main" aria-labelledby="ai-page-title">
        <header className="ai-main-head">
          <button type="button" className="ai-close ai-only-narrow" onClick={() => setShowThreads((v) => !v)}
            aria-expanded={showThreads} aria-label="Conversations"><Icon name="panel-left" /></button>
          <h1 id="ai-page-title">APISIQ</h1>
          <span className="ai-head-sub">{active ? active.title : "Ask about any module, or ask for a draft"}</span>
          <button type="button" className="ai-close ai-only-narrow" onClick={() => setShowEvidence((v) => !v)}
            aria-expanded={showEvidence} aria-label="Evidence"><Icon name="panel-right" /></button>
        </header>
        <ChatPanel status={s} userName={me?.display_name ?? ""} permissions={me?.permissions} onAsked={status.reload} wide
          selectedId={selected?.id ?? null} onSelect={select} />
      </section>

      <aside className="ai-evidence" aria-label="Evidence">
        <header><h3>Evidence</h3>{selected && <span className="ai-note">answer at {time(selected.at)}</span>}</header>
        <EvidencePanel turn={selected} />
      </aside>
      <div className="ai-page-scrim" onClick={() => { setShowThreads(false); setShowEvidence(false); }} aria-hidden="true" />
    </div>
    </AssistantContext.Provider>
  );
}
