/**
 * APISIQ conversations, shared by the drawer and the full page (so a chat started in one continues in the other).
 * Kept in memory only, never saved: closing or reloading the tab forgets them. APISIQ only reads; nothing here runs a
 * job or sends an email.
 */
import { createContext, useContext, useRef, useSyncExternalStore } from "react";
import { apiUrl } from "../../api/client";
import { SseParser } from "./sse";

export type Mode = "auto" | "quick" | "deep";

export interface Grounding { figures: number; untraced: number; examples: string[] }

export interface AnswerMeta {
  provider: string; label: string; model: string;
  fallback: { from: string; reason: string } | null;
  masked?: Record<string, number>;
  references?: string[];
  route?: "quick" | "deep";
  auto?: boolean;
  data?: boolean;              // the answer was built from portal data
  data_access?: boolean;
  cached?: boolean;
  /** figures in the answer checked against what was looked up (ai/grounding.py) */
  grounding?: Grounding;
}

/** One lookup APISIQ made for an answer ("activity" events). source / as_of come from the module lookups. */
export interface Step {
  id: string; label: string; status: "running" | "done" | "failed";
  kind?: "tool" | "query" | "read" | "wait"; tool?: string; source?: string; as_of?: string; rows?: number | null;
}

export interface ChatTurn {
  id: number;
  role: "user" | "assistant";
  content: string;
  at: Date;
  meta?: AnswerMeta;
  steps?: Step[];
  error?: string;
  streaming?: boolean;
  stopped?: boolean;
  ms?: number;                 // time to the complete answer
}

export interface Thread { id: number; title: string; turns: ChatTurn[]; at: Date }

export interface AssistantState { threads: Thread[]; activeId: number | null; busy: boolean }

let nextId = 1;

function titleOf(question: string): string {
  const t = question.replace(/\s+/g, " ").trim();
  return t.length > 60 ? `${t.slice(0, 57)}...` : t;
}

export class AssistantStore {
  private state: AssistantState = { threads: [], activeId: null, busy: false };
  private listeners = new Set<() => void>();
  private abort: AbortController | null = null;
  /** called after each question (the drawer refreshes "questions left today") */
  onAsked?: () => void;

  subscribe = (fn: () => void) => { this.listeners.add(fn); return () => { this.listeners.delete(fn); }; };
  get = () => this.state;

  private set(patch: Partial<AssistantState>) {
    this.state = { ...this.state, ...patch };
    this.listeners.forEach((fn) => fn());
  }

  active(): Thread | null {
    return this.state.threads.find((t) => t.id === this.state.activeId) ?? null;
  }

  private updateTurn(threadId: number, turnId: number, patch: (t: ChatTurn) => Partial<ChatTurn>) {
    this.set({ threads: this.state.threads.map((th) => (th.id !== threadId ? th
      : { ...th, turns: th.turns.map((t) => (t.id === turnId ? { ...t, ...patch(t) } : t)) })) });
  }

  private setTurns(threadId: number, turns: ChatTurn[]) {
    this.set({ threads: this.state.threads.map((th) => (th.id === threadId ? { ...th, turns } : th)) });
  }

  newThread = () => {
    if (this.abort) return;
    this.set({ activeId: null });
  };

  select = (id: number) => {
    if (this.abort) return;
    this.set({ activeId: id });
  };

  remove = (id: number) => {
    if (this.abort && this.state.activeId === id) return;
    this.set({ threads: this.state.threads.filter((t) => t.id !== id),
      activeId: this.state.activeId === id ? null : this.state.activeId });
  };

  stop = () => this.abort?.abort();

  /** Clear the open conversation (start a new one; the old one stays in the list). */
  clear = () => { this.abort?.abort(); this.set({ activeId: null }); };

  send = async (text: string, mode: Mode, page?: string) => {
    const question = text.trim();
    if (!question || this.abort) return;
    let thread = this.active();
    if (!thread) {
      thread = { id: nextId++, title: titleOf(question), turns: [], at: new Date() };
      this.set({ threads: [thread, ...this.state.threads], activeId: thread.id });
    }
    await this.ask(thread.id, question, mode, page, thread.turns);
  };

  /** Ask the last question again (drops the last answer). */
  regenerate = async (mode: Mode, page?: string) => {
    const thread = this.active();
    if (!thread || this.abort) return;
    const lastQ = [...thread.turns].reverse().find((t) => t.role === "user");
    if (!lastQ) return;
    await this.ask(thread.id, lastQ.content, mode, page, thread.turns.slice(0, thread.turns.indexOf(lastQ)));
  };

  private async ask(threadId: number, question: string, mode: Mode, page: string | undefined, base: ChatTurn[]) {
    // earlier answers built from portal data are marked, so the server can keep them away from Deep Analyst
    const history = base.filter((t) => t.content && !t.error)
      .map((t) => (t.role === "assistant" && t.meta?.data ? { role: t.role, content: t.content, data: true } : { role: t.role, content: t.content }));
    const q: ChatTurn = { id: nextId++, role: "user", content: question, at: new Date() };
    const a: ChatTurn = { id: nextId++, role: "assistant", content: "", at: new Date(), streaming: true, steps: [] };
    this.setTurns(threadId, [...base, q, a]);
    const controller = new AbortController();
    this.abort = controller;
    this.set({ busy: true });
    const started = performance.now();
    const update = (patch: (t: ChatTurn) => Partial<ChatTurn>) => this.updateTurn(threadId, a.id, patch);
    try {
      const response = await fetch(apiUrl("/v1/ai/chat"), {
        method: "POST",
        credentials: "include",
        headers: { "Content-Type": "application/json", "X-APIS-Request": "1" },
        body: JSON.stringify({ mode, page, messages: [...history, { role: "user", content: question }] }),
        signal: controller.signal,
      });
      if (!response.ok || !response.body) {
        let message = response.status === 401 ? "Your session has ended. Sign in again." : `APISIQ could not answer (${response.status}).`;
        try {
          const body = await response.json();
          if (typeof body?.detail === "string") message = body.detail;
        } catch { /* not JSON */ }
        update(() => ({ error: message, streaming: false }));
        return;
      }
      const reader = response.body.getReader();
      const decoder = new TextDecoder();
      const parser = new SseParser();
      for (;;) {
        const { value, done } = await reader.read();
        if (done) break;
        for (const ev of parser.push(decoder.decode(value, { stream: true }))) {
          const data = ev.data as Record<string, unknown>;
          if (ev.event === "meta") update(() => ({ meta: data as unknown as AnswerMeta }));
          else if (ev.event === "delta") update((t) => ({ content: t.content + String(data.text ?? "") }));
          else if (ev.event === "error") update(() => ({ error: String(data.message ?? "APISIQ could not answer.") }));
          else if (ev.event === "activity") {
            const step = data as unknown as Step;
            update((t) => {
              const steps = [...(t.steps ?? [])];
              const i = steps.findIndex((s) => s.id === step.id);
              if (i >= 0) steps[i] = { ...steps[i], ...step }; else steps.push(step);
              return { steps };
            });
          }
          // any other event (an old server's "action" card included) is ignored: APISIQ only reads
        }
      }
      update(() => ({ streaming: false, ms: Math.round(performance.now() - started) }));
    } catch {
      if (controller.signal.aborted) update(() => ({ streaming: false, stopped: true }));
      else update(() => ({ streaming: false, error: "Could not reach the server. Check the connection and try again." }));
    } finally {
      this.abort = null;
      this.set({ busy: false });
      this.onAsked?.();
    }
  }
}

export const AssistantContext = createContext<AssistantStore | null>(null);

/** The shared store when inside <AssistantContext.Provider> (Layout), else one of this component's own. */
export function useAssistantStore(): AssistantStore {
  const shared = useContext(AssistantContext);
  const own = useRef<AssistantStore | null>(null);
  if (shared) return shared;
  own.current ??= new AssistantStore();
  return own.current;
}

export function useAssistantState(store: AssistantStore): AssistantState {
  return useSyncExternalStore(store.subscribe, store.get, store.get);
}
