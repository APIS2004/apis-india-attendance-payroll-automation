import { useCallback, useRef, useState } from "react";
import { ApiError, api, apiUrl } from "../../api/client";
import { SseParser } from "./sse";

export type Mode = "auto" | "quick" | "deep";

export interface AnswerMeta {
  provider: string; label: string; model: string;
  fallback: { from: string; reason: string } | null;
  masked?: Record<string, number>;
  references?: string[];
  route?: "quick" | "deep";
  auto?: boolean;
  data?: boolean;              // the answer was built from portal data
  data_access?: boolean;
}

export interface Step { id: string; label: string; status: "running" | "done" | "failed" }

export interface ActionCard {
  id: string; action: string; label: string; effect: string; details: string[];
  method: string; path: string; body: Record<string, unknown>; allowed: boolean; permission: string;
  state?: "proposed" | "running" | "done" | "failed" | "dismissed";
  result?: string;
}

export interface ChatTurn {
  id: number;
  role: "user" | "assistant";
  content: string;
  at: Date;
  meta?: AnswerMeta;
  steps?: Step[];
  actions?: ActionCard[];
  error?: string;
  streaming?: boolean;
  stopped?: boolean;
}

let nextId = 1;

function summarise(result: unknown): string {
  if (!result || typeof result !== "object") return "Done.";
  const r = result as Record<string, unknown>;
  for (const key of ["note", "message", "send_note", "status", "outcome"]) {
    if (typeof r[key] === "string" && r[key]) return String(r[key]);
  }
  return "Done.";
}

/** The conversation lives in memory only (never saved): closing the browser tab forgets it. */
export function useAssistant(onAsked?: () => void) {
  const [turns, setTurns] = useState<ChatTurn[]>([]);
  const [busy, setBusy] = useState(false);
  const abort = useRef<AbortController | null>(null);

  const update = useCallback((id: number, patch: (t: ChatTurn) => Partial<ChatTurn>) =>
    setTurns((all) => all.map((t) => (t.id === id ? { ...t, ...patch(t) } : t))), []);

  const ask = useCallback(async (question: string, mode: Mode, page: string | undefined, base: ChatTurn[]) => {
    // earlier answers built from portal data are marked, so the server can keep them away from Deep Analyst
    const history = base.filter((t) => t.content && !t.error)
      .map((t) => (t.role === "assistant" && t.meta?.data ? { role: t.role, content: t.content, data: true } : { role: t.role, content: t.content }));
    const q: ChatTurn = { id: nextId++, role: "user", content: question, at: new Date() };
    const a: ChatTurn = { id: nextId++, role: "assistant", content: "", at: new Date(), streaming: true, steps: [], actions: [] };
    setTurns([...base, q, a]);
    setBusy(true);
    const controller = new AbortController();
    abort.current = controller;
    try {
      const response = await fetch(apiUrl("/v1/ai/chat"), {
        method: "POST",
        credentials: "include",
        headers: { "Content-Type": "application/json", "X-APIS-Request": "1" },
        body: JSON.stringify({ mode, page, messages: [...history, { role: "user", content: question }] }),
        signal: controller.signal,
      });
      if (!response.ok || !response.body) {
        let message = response.status === 401 ? "Your session has ended. Sign in again." : `The assistant could not answer (${response.status}).`;
        try {
          const body = await response.json();
          if (typeof body?.detail === "string") message = body.detail;
        } catch { /* not JSON */ }
        update(a.id, () => ({ error: message, streaming: false }));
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
          if (ev.event === "meta") update(a.id, () => ({ meta: data as unknown as AnswerMeta }));
          else if (ev.event === "delta") update(a.id, (t) => ({ content: t.content + String(data.text ?? "") }));
          else if (ev.event === "error") update(a.id, () => ({ error: String(data.message ?? "The assistant could not answer.") }));
          else if (ev.event === "activity") {
            const step = data as unknown as Step;
            update(a.id, (t) => {
              const steps = [...(t.steps ?? [])];
              const i = steps.findIndex((s) => s.id === step.id);
              if (i >= 0) steps[i] = step; else steps.push(step);
              return { steps };
            });
          } else if (ev.event === "action") {
            update(a.id, (t) => ({ actions: [...(t.actions ?? []), { ...(data as unknown as ActionCard), state: "proposed" }] }));
          }
        }
      }
      update(a.id, () => ({ streaming: false }));
    } catch {
      if (controller.signal.aborted) update(a.id, () => ({ streaming: false, stopped: true }));
      else update(a.id, () => ({ streaming: false, error: "Could not reach the server. Check the connection and try again." }));
    } finally {
      abort.current = null;
      setBusy(false);
      onAsked?.();
    }
  }, [onAsked, update]);

  const send = useCallback(async (text: string, mode: Mode, page?: string) => {
    const question = text.trim();
    if (!question || abort.current) return;
    await ask(question, mode, page, turns);
  }, [ask, turns]);

  /** Ask the last question again (drops the last answer). */
  const regenerate = useCallback(async (mode: Mode, page?: string) => {
    if (abort.current) return;
    const lastQ = [...turns].reverse().find((t) => t.role === "user");
    if (!lastQ) return;
    await ask(lastQ.content, mode, page, turns.slice(0, turns.indexOf(lastQ)));
  }, [ask, turns]);

  /** The user confirmed a proposed action: the browser calls the normal endpoint, with the user's own permissions. */
  const runAction = useCallback(async (turnId: number, card: ActionCard) => {
    const set = (patch: Partial<ActionCard>) => update(turnId, (t) => ({
      actions: (t.actions ?? []).map((c) => (c.id === card.id ? { ...c, ...patch } : c)) }));
    set({ state: "running" });
    try {
      const result = await api.post<unknown>(`/v1${card.path}`, card.body);
      set({ state: "done", result: summarise(result) });
    } catch (e) {
      set({ state: "failed", result: e instanceof ApiError ? e.message : "Could not reach the server." });
    }
  }, [update]);

  const dismissAction = useCallback((turnId: number, cardId: string) => update(turnId, (t) => ({
    actions: (t.actions ?? []).map((c) => (c.id === cardId ? { ...c, state: "dismissed" as const } : c)) })), [update]);

  const stop = useCallback(() => abort.current?.abort(), []);
  const clear = useCallback(() => { abort.current?.abort(); setTurns([]); }, []);
  return { turns, busy, send, regenerate, runAction, dismissAction, stop, clear };
}
