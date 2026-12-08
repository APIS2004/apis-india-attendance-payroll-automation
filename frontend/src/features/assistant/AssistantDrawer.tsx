/** APISIQ as a side drawer over any page: the open page goes with each question. */
import { useEffect, useRef, useState } from "react";
import { Icon } from "../../components/icons";
import { ChatPanel } from "./ChatPanel";
import { HiveMark, type AiStatus } from "./parts";
import { AssistantContext, useAssistantState, useAssistantStore } from "./store";
import "./assistant.css";

export type { AiStatus } from "./parts";

export function AssistantDrawer({ open, onClose, status, onAsked, page, userName = "", permissions, onOpenPage }: {
  open: boolean; onClose: () => void; status: AiStatus; onAsked: () => void;
  /** slug of the page the user has open: the assistant can explain that page */
  page?: string;
  userName?: string;
  permissions?: string[];
  /** open the full APISIQ page (the conversation continues there) */
  onOpenPage?: () => void;
}) {
  const store = useAssistantStore();               // the shared one under Layout; kept while the drawer is closed
  const state = useAssistantState(store);
  const [wide, setWide] = useState(false);
  const opener = useRef<Element | null>(null);
  useEffect(() => {
    if (open) opener.current = document.activeElement;
    else if (opener.current instanceof HTMLElement) opener.current.focus();   // back to the button that opened it
  }, [open]);

  if (!open) return null;
  const dataOn = status.data_access !== false;
  const hasChat = state.activeId !== null;
  return (
    <AssistantContext.Provider value={store}>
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
          {hasChat && (
            <button type="button" className="ai-icon-btn" onClick={store.clear} disabled={state.busy}>
              <Icon name="plus" /> New chat
            </button>
          )}
          {onOpenPage && (
            <button type="button" className="ai-close" onClick={onOpenPage} aria-label="Open APISIQ full page" title="Open full page">
              <Icon name="expand" />
            </button>
          )}
          <button type="button" className="ai-close hide-sm" onClick={() => setWide((w) => !w)} aria-pressed={wide}
            aria-label={wide ? "Narrow APISIQ" : "Widen APISIQ"}>
            <Icon name="panel-right" />
          </button>
          <button type="button" className="ai-close" onClick={onClose} aria-label="Close APISIQ"><Icon name="close" /></button>
        </header>
        <ChatPanel status={status} page={page} userName={userName} permissions={permissions} onAsked={onAsked} compact />
      </aside>
    </AssistantContext.Provider>
  );
}
