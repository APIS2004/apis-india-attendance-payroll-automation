import { useCallback, useRef, useState } from "react";
import { apiUrl } from "../../api/client";
import { SseParser } from "./sse";

export type Mode = "quick" | "deep";

export interface AnswerMeta {
  provider: string; label: string; model: string;
  fallback: { from: string; reason: string } | null;
  masked: Record<string, number>;
  references: string[];
}

export interface ChatTurn {
  id: number;
  role: "user" | "assistant";
  content: string;
  meta?: AnswerMeta;
  error?: string;
  streaming?: boolean;
  stopped?: boolean;
}

let nextId = 1;

/** The conversation lives in memory only (never saved): closing the browser tab forgets it. */
export function useAssistant(onAsked?: () => void) {
  const [turns, setTurns] = useState<ChatTurn[]>([]);
  const [busy, setBusy] = useState(false);
  const abort = useRef<AbortController | null>(null);

  const update = (id: number, patch: (t: ChatTurn) => Partial<ChatTurn>) =>
    setTurns((all) => all.map((t) => (t.id === id ? { ...t, ...patch(t) } : t)));

  const send = useCallback(async (text: string, mode: Mode, page?: string) => {
    const question = text.trim();
    if (!question || abort.current) return;
    const history = turns.filter((t) => t.content && !t.error).map((t) => ({ role: t.role, content: t.content }));
    const q: ChatTurn = { id: nextId++, role: "user", content: question };
    const a: ChatTurn = { id: nextId++, role: "assistant", content: "", streaming: true };
    setTurns((all) => [...all, q, a]);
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
  }, [turns, onAsked]);

  const stop = useCallback(() => abort.current?.abort(), []);
  const clear = useCallback(() => { abort.current?.abort(); setTurns([]); }, []);
  return { turns, busy, send, stop, clear };
}
