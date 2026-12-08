import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, vi } from "vitest";
import { Layout } from "../../components/Layout";
import { AssistantDrawer, type AiStatus } from "./AssistantDrawer";
import { SseParser } from "./sse";

const STATUS: AiStatus = {
  enabled: true, daily_limit: 150, used_today: 3,
  providers: [{ name: "groq", label: "Quick Assist", model: "openai/gpt-oss-120b", configured: true },
              { name: "gemini", label: "Deep Analyst", model: "gemini-3.8-flash", configured: true }],
};

const sse = (event: string, data: unknown) => `event: ${event}\ndata: ${JSON.stringify(data)}\n\n`;
const META = { provider: "gemini", label: "Deep Analyst", model: "gemini-3.8-flash", fallback: { from: "Quick Assist", reason: "rate limit" },
  masked: { PAN: 1 }, references: [] };

/** A streamed response whose pieces arrive one by one (split mid-event on purpose). */
function streamed(pieces: string[]) {
  const enc = new TextEncoder();
  return new Response(new ReadableStream({
    start(controller) {
      for (const p of pieces) controller.enqueue(enc.encode(p));
      controller.close();
    },
  }), { status: 200, headers: { "Content-Type": "text/event-stream" } });
}

afterEach(() => vi.restoreAllMocks());

test("the SSE parser joins events split across network pieces", () => {
  const p = new SseParser();
  const whole = sse("meta", { a: 1 }) + sse("delta", { text: "Hi" });
  expect(p.push(whole.slice(0, 10))).toEqual([]);
  expect(p.push(whole.slice(10))).toEqual([{ event: "meta", data: { a: 1 } }, { event: "delta", data: { text: "Hi" } }]);
});

test("a question streams into a Markdown answer with the fallback and masking notes, and can be copied", async () => {
  const body = sse("meta", META) + sse("delta", { text: "| Day | Leave |\n|---|---|\n" }) + sse("delta", { text: "| Mon | **CL** |\n" })
    + sse("done", { provider: "gemini", usage: {} });
  const fetchSpy = vi.spyOn(globalThis, "fetch").mockResolvedValue(streamed([body.slice(0, 40), body.slice(40)]));
  const writeText = vi.fn().mockResolvedValue(undefined);
  Object.assign(navigator, { clipboard: { writeText } });
  const onAsked = vi.fn();
  render(<AssistantDrawer open onClose={() => {}} status={STATUS} onAsked={onAsked} />);

  const dialog = screen.getByRole("dialog", { name: "APISIQ" });
  expect(within(dialog).getByRole("radio", { name: "Auto" })).toHaveAttribute("aria-checked", "true");
  expect(screen.queryByText(/left today/)).not.toBeInTheDocument();                       // shown only when few are left
  await userEvent.click(screen.getByRole("radio", { name: /Deep Analyst/ }));
  await userEvent.type(screen.getByLabelText("Your question"), "Leave table for ABCDE1234F{Enter}");

  expect(await screen.findByRole("cell", { name: "CL" })).toBeInTheDocument();           // Markdown table, bold inside
  expect(screen.getByText(/Quick Assist was unavailable, so Deep Analyst answered/)).toBeInTheDocument();
  expect(screen.getByText("Masked before sending: 1 PAN.")).toBeInTheDocument();
  const [url, init] = fetchSpy.mock.calls[0]!;
  expect(String(url)).toMatch(/\/api\/v1\/ai\/chat$/);
  expect(init?.headers).toMatchObject({ "X-APIS-Request": "1" });
  expect(JSON.parse(String(init?.body))).toEqual({ mode: "deep", messages: [{ role: "user", content: "Leave table for ABCDE1234F" }] });
  await waitFor(() => expect(onAsked).toHaveBeenCalled());

  await userEvent.click(screen.getByRole("button", { name: "Copy" }));
  expect(writeText).toHaveBeenCalledWith("| Day | Leave |\n|---|---|\n| Mon | **CL** |\n");
});

test("Stop generating aborts the request; raw HTML in an answer is not rendered", async () => {
  let aborted = false;
  vi.spyOn(globalThis, "fetch").mockImplementation((_u, init) => new Promise<Response>((resolve, reject) => {
    const enc = new TextEncoder();
    resolve(new Response(new ReadableStream({
      start(controller) {
        controller.enqueue(enc.encode(sse("meta", { ...META, fallback: null, masked: {} }) + sse("delta", { text: "Hello <img src=x onerror=alert(1)>" })));
        init?.signal?.addEventListener("abort", () => { aborted = true; controller.error(new DOMException("Aborted", "AbortError")); });
      },
    })));
    void reject;
  }));
  render(<AssistantDrawer open onClose={() => {}} status={STATUS} onAsked={() => {}} />);
  await userEvent.click(screen.getByRole("button", { name: "Draft a leave application" }));
  expect(await screen.findByText(/Hello/)).toBeInTheDocument();
  expect(document.querySelector(".ai-md img")).toBeNull();
  await userEvent.click(screen.getByRole("button", { name: "Stop generating" }));
  expect(aborted).toBe(true);
  expect(await screen.findByText("Stopped.")).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Send" })).toBeInTheDocument();
});

test("a refused request shows the server's message", async () => {
  vi.spyOn(globalThis, "fetch").mockResolvedValue(new Response(JSON.stringify({ detail: "You have reached today's limit of 150 questions.", code: "too_many_requests" }), { status: 429 }));
  render(<AssistantDrawer open onClose={() => {}} status={STATUS} onAsked={() => {}} />);
  await userEvent.type(screen.getByLabelText("Your question"), "Hi{Enter}");
  expect(await screen.findByRole("alert")).toHaveTextContent("today's limit of 150");
});

const ME = (permissions: string[]) => ({
  me: { user_id: 1, username: "hr", display_name: "HR One", roles: ["HR"], permissions, departments: [], environment: "production",
    app_name: "HR", idle_timeout_minutes: 30, auth_mode: "local",
    navigation: [{ section: "Overview", title: "Command Centre", slug: "command-centre", implemented: true, phase: null }] },
  logout: vi.fn(),
});
const auth = vi.hoisted(() => ({ value: null as unknown }));
vi.mock("../../auth/AuthContext", () => ({ useAuth: () => auth.value }));

function shell() {
  return render(<MemoryRouter initialEntries={["/command-centre"]}><Routes><Route element={<Layout />}>
    <Route path="command-centre" element={<p>page</p>} /></Route></Routes></MemoryRouter>);
}

test("the top bar shows APISIQ only when it is switched on and the user may use it", async () => {
  const json = (b: unknown) => new Response(JSON.stringify(b), { status: 200, headers: { "Content-Type": "application/json" } });
  const spy = vi.spyOn(globalThis, "fetch").mockImplementation(((u: RequestInfo | URL) =>
    Promise.resolve(String(u).includes("/ai/status") ? json(STATUS) : new Response(null, { status: 204 }))) as typeof fetch);
  auth.value = ME(["VIEW_INSIGHTS", "USE_AI"]);
  const { unmount } = shell();
  const launcher = await screen.findByRole("button", { name: "Open APISIQ" });   // the beehive, bottom-right
  expect(launcher).toHaveClass("hive-launcher");
  await userEvent.click(launcher);
  expect(await screen.findByRole("dialog", { name: "APISIQ" })).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Open APISIQ" })).not.toBeInTheDocument();   // hidden while open
  await userEvent.type(screen.getByLabelText("Your question"), "What is this page for?{Enter}");
  await waitFor(() => expect(spy.mock.calls.some(([u]) => String(u).includes("/ai/chat"))).toBe(true));
  const chat = spy.mock.calls.find(([u]) => String(u).includes("/ai/chat"))!;
  expect(JSON.parse(String(chat[1]!.body)).page).toBe("command-centre");          // the open page goes with the question
  await userEvent.keyboard("{Escape}");
  expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Open APISIQ" })).toBeInTheDocument();
  unmount();

  spy.mockClear();
  auth.value = ME(["VIEW_INSIGHTS"]);                                    // Management / HOD: no USE_AI
  shell();
  await screen.findByText("page");
  expect(screen.queryByRole("button", { name: "Open APISIQ" })).not.toBeInTheDocument();
  expect(spy.mock.calls.some(([u]) => String(u).includes("/ai/status"))).toBe(false);
});

test("lookups show as steps, the figure check is shown, and an unexpected action event runs nothing", async () => {
  const body = sse("activity", { id: "c1", kind: "tool", label: "Read the Head Office day", status: "running" })
    + sse("activity", { id: "c1", kind: "tool", label: "Read the Head Office day", status: "done" })
    + sse("action", { id: "c2", action: "ho_daily_job", label: "Run the Head Office daily job", method: "POST",
      path: "/jobs/daily", body: {}, allowed: true })                     // an old server: ignored, never shown
    + sse("meta", { provider: "groq", label: "Quick Assist", model: "openai/gpt-oss-120b", fallback: null, auto: true,
      data: true, route: "quick", grounding: { figures: 2, untraced: 0, examples: [] } })
    + sse("delta", { text: "27 of 312 were absent on 01-Dec-2026.\n\nSource: HO day, as of 2026-12-01" })
    + sse("done", { provider: "groq", usage: {} });
  const spy = vi.spyOn(globalThis, "fetch").mockImplementation((() => Promise.resolve(streamed([body]))) as typeof fetch);
  render(<AssistantDrawer open onClose={() => {}} status={{ ...STATUS, data_access: true }} onAsked={() => {}} userName="Asha Rao" />);
  expect(screen.getByRole("heading", { name: /Asha$/ })).toBeInTheDocument();
  expect(screen.getByText(/Connected to portal data/)).toBeInTheDocument();
  expect(screen.getByText(/never runs jobs, changes data or sends emails/i)).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Latest day by zone" })).toBeInTheDocument();  // a starter per main module
  await userEvent.type(screen.getByLabelText("Your question"), "How many were absent?{Enter}");

  expect(await screen.findByText("1 lookup")).toBeInTheDocument();
  expect(screen.getByRole("img", { name: "All 2 figures traced to live data" })).toBeInTheDocument();
  expect(screen.getByTitle(/Auto · Quick Assist · from live portal data/)).toBeInTheDocument();
  expect(screen.queryByRole("group", { name: "Run the Head Office daily job" })).not.toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Confirm and run" })).not.toBeInTheDocument();
  expect(spy.mock.calls.filter(([u]) => !String(u).includes("/ai/chat"))).toHaveLength(0);   // nothing else was called
});

test("untraced figures are flagged; answers built from portal data are marked when sent back", async () => {
  const first = sse("meta", { provider: "groq", label: "Quick Assist", model: "m", fallback: null, data: true,
      grounding: { figures: 3, untraced: 1, examples: ["300"] } })
    + sse("delta", { text: "Absent: Ravi Kumar." }) + sse("done", { provider: "groq", usage: {} });
  const second = sse("meta", { provider: "gemini", label: "Deep Analyst", model: "g", fallback: null })
    + sse("delta", { text: "Dear team" }) + sse("done", { provider: "gemini", usage: {} });
  const replies = [first, second];
  const spy = vi.spyOn(globalThis, "fetch").mockImplementation((() => Promise.resolve(streamed([replies.shift()!]))) as typeof fetch);
  render(<AssistantDrawer open onClose={() => {}} status={STATUS} onAsked={() => {}} />);
  await userEvent.type(screen.getByLabelText("Your question"), "Who was absent?{Enter}");
  expect(await screen.findByRole("note")).toHaveTextContent("1 of 3 figures could not be traced to a lookup (300)");
  await userEvent.type(screen.getByLabelText("Your question"), "Draft a circular{Enter}");
  await screen.findByText("Dear team");
  const sent = JSON.parse(String(spy.mock.calls[1]![1]!.body));
  expect(sent.messages[1]).toEqual({ role: "assistant", content: "Absent: Ravi Kumar.", data: true });
});
