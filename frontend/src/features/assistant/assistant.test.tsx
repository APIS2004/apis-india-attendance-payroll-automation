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

  const dialog = screen.getByRole("dialog", { name: "HR Assistant" });
  expect(within(dialog).getByRole("radio", { name: /Quick Assist/ })).toHaveAttribute("aria-checked", "true");
  expect(screen.getByText("147 of 150 questions left today")).toBeInTheDocument();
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

test("the top bar shows the HR Assistant only when it is switched on and the user may use it", async () => {
  const json = (b: unknown) => new Response(JSON.stringify(b), { status: 200, headers: { "Content-Type": "application/json" } });
  const spy = vi.spyOn(globalThis, "fetch").mockImplementation(((u: RequestInfo | URL) =>
    Promise.resolve(String(u).includes("/ai/status") ? json(STATUS) : new Response(null, { status: 204 }))) as typeof fetch);
  auth.value = ME(["VIEW_INSIGHTS", "USE_AI"]);
  const { unmount } = shell();
  const launcher = await screen.findByRole("button", { name: "Open HR Assistant" });   // the beehive, bottom-right
  expect(launcher).toHaveClass("hive-launcher");
  await userEvent.click(launcher);
  expect(await screen.findByRole("dialog", { name: "HR Assistant" })).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Open HR Assistant" })).not.toBeInTheDocument();   // hidden while open
  await userEvent.type(screen.getByLabelText("Your question"), "What is this page for?{Enter}");
  await waitFor(() => expect(spy.mock.calls.some(([u]) => String(u).includes("/ai/chat"))).toBe(true));
  const chat = spy.mock.calls.find(([u]) => String(u).includes("/ai/chat"))!;
  expect(JSON.parse(String(chat[1]!.body)).page).toBe("command-centre");          // the open page goes with the question
  await userEvent.keyboard("{Escape}");
  expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Open HR Assistant" })).toBeInTheDocument();
  unmount();

  spy.mockClear();
  auth.value = ME(["VIEW_INSIGHTS"]);                                    // Management / HOD: no USE_AI
  shell();
  await screen.findByText("page");
  expect(screen.queryByRole("button", { name: "Open HR Assistant" })).not.toBeInTheDocument();
  expect(spy.mock.calls.some(([u]) => String(u).includes("/ai/status"))).toBe(false);
});
