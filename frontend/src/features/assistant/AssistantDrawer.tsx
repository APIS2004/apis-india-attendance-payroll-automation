/** APISIQ as a side drawer over any page (opened from the bee): the open page goes with each question. */
import { useEffect, useRef, useState } from "react";
import { Icon } from "../../components/icons";
import { Bee } from "./AssistantLauncher";
import { ChatPanel } from "./ChatPanel";
import { EvidencePanel } from "./Evidence";
import { motionAllowed } from "./motion";
import { HiveMark, time, type AiStatus } from "./parts";
import { AssistantContext, useAssistantState, useAssistantStore } from "./store";
import "./assistant.css";

export type { AiStatus } from "./parts";

export function AssistantDrawer({ open, onClose, status, onAsked, page, userName = "", permissions }: {
  open: boolean; onClose: () => void; status: AiStatus; onAsked: () => void;
  /** slug of the page the user has open: the assistant can explain that page */
  page?: string;
  userName?: string;
  permissions?: string[];
}) {
  const store = useAssistantStore();               // the shared one under Layout; kept while the drawer is closed
  const state = useAssistantState(store);
  const [wide, setWide] = useState(false);
  const [picked, setPicked] = useState<number | null>(null);
  const [flying, setFlying] = useState(false);     // the bee that flies from the launcher into the header
  const opener = useRef<Element | null>(null);
  useEffect(() => {
    if (open) {
      opener.current = document.activeElement;
      if (motionAllowed()) {
        setFlying(true);
        const t = window.setTimeout(() => setFlying(false), 1100);
        return () => window.clearTimeout(t);
      }
    } else if (opener.current instanceof HTMLElement) {
      opener.current.focus();                      // back to the button that opened it
    }
  }, [open]);

  if (!open) return null;
  const dataOn = status.data_access !== false;
  const active = state.threads.find((t) => t.id === state.activeId);
  const answers = (active?.turns ?? []).filter((t) => t.role === "assistant");
  // the answer the evidence column shows: the one picked, else the latest built from lookups
  const selected = answers.find((t) => t.id === picked) ?? [...answers].reverse().find((t) => t.meta?.data || t.steps?.length);
  const about = dataOn
    ? "Connected to portal data · read-only, as you. Never runs jobs, changes data or sends emails."
    : "General HR help · no portal data.";
  return (
    <AssistantContext.Provider value={store}>
      <div className="ai-scrim" onClick={onClose} aria-hidden="true" />
      <aside className={`ai-drawer${wide ? " ai-wide" : ""}`} role="dialog" aria-modal="true" aria-labelledby="ai-title"
        onKeyDown={(e) => { if (e.key === "Escape") onClose(); }}>
        {flying && (
          <svg className="ai-fly-bee" viewBox="-14 -16 28 26" aria-hidden="true"><Bee x={0} y={0} /></svg>
        )}
        <header className="ai-head">
          <span className="ai-head-mark" aria-hidden="true"><HiveMark /></span>
          <h2 id="ai-title">APISIQ</h2>
          <span className={`ai-dot${dataOn ? " on" : ""}`} title={about} aria-hidden="true" />
          <span className="sr-only">{about}</span>
          <span className="ai-head-gap" />
          {state.activeId !== null && (
            <button type="button" className="ai-close" onClick={() => { store.clear(); setPicked(null); }} disabled={state.busy}
              aria-label="New chat" title="New chat">
              <Icon name="plus" />
            </button>
          )}
          <button type="button" className="ai-close hide-sm" onClick={() => setWide((w) => !w)} aria-pressed={wide}
            aria-label={wide ? "Narrow APISIQ" : "Widen APISIQ"} title={wide ? "Narrow" : "Widen, with the evidence beside the chat"}>
            <Icon name="panel-right" />
          </button>
          <button type="button" className="ai-close" onClick={onClose} aria-label="Close APISIQ" title="Close"><Icon name="close" /></button>
        </header>
        <div className="ai-drawer-main">
          <ChatPanel status={status} page={page} userName={userName} permissions={permissions} onAsked={onAsked}
            selectedId={wide ? selected?.id ?? null : null}
            onSelect={(id) => { setPicked(id); setWide(true); }} />
          {wide && (
            <aside className="ai-evidence" aria-label="Evidence">
              <header><h3>Evidence</h3>{selected && <span className="ai-note">answer at {time(selected.at)}</span>}</header>
              <EvidencePanel turn={selected} />
            </aside>
          )}
        </div>
      </aside>
    </AssistantContext.Provider>
  );
}
