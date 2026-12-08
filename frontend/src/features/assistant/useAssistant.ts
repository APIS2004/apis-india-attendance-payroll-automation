import { useEffect } from "react";
import { useAssistantState, useAssistantStore } from "./store";

export type { AnswerMeta, ChatTurn, Grounding, Mode, Step, Thread } from "./store";

/** The open conversation and its controls (the store is shared by the drawer and the full page; memory only). */
export function useAssistant(onAsked?: () => void) {
  const store = useAssistantStore();
  const state = useAssistantState(store);
  useEffect(() => {
    if (!onAsked) return;
    store.onAsked = onAsked;
    return () => { if (store.onAsked === onAsked) store.onAsked = undefined; };
  }, [store, onAsked]);
  const active = state.threads.find((t) => t.id === state.activeId) ?? null;
  return {
    turns: active?.turns ?? [],
    threads: state.threads,
    activeId: state.activeId,
    busy: state.busy,
    send: store.send,
    regenerate: store.regenerate,
    stop: store.stop,
    clear: store.clear,
    select: store.select,
    remove: store.remove,
  };
}
