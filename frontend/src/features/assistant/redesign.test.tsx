import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, vi } from "vitest";
import { AssistantDrawer, type AiStatus } from "./AssistantDrawer";
import { ApisiqPage, EvidencePanel } from "./ApisiqPage";
import { followUps, modulesFor } from "./content";
import { chartable } from "./Markdown";
import { AssistantStore, type ChatTurn } from "./store";

const STATUS: AiStatus = { enabled: true, daily_limit: 150, used_today: 0, data_access: true, providers: [] };
const sse = (event: string, data: unknown) => `event: ${event}\ndata: ${JSON.stringify(data)}\n\n`;
function streamed(text: string) {
  const enc = new TextEncoder();
  return new Response(new ReadableStream({ start(c) { c.enqueue(enc.encode(text)); c.close(); } }), { status: 200 });
}

afterEach(() => vi.restoreAllMocks());
vi.mock("../../auth/AuthContext", () => ({ useAuth: () => ({ me: { display_name: "Asha Rao", permissions: ["USE_AI"] } }) }));
const json = (b: unknown) => new Response(JSON.stringify(b), { status: 200, headers: { "Content-Type": "application/json" } });

test("module cards follow permissions and portal data", () => {
  expect(modulesFor(["USE_AI"], true).map((m) => m.key)).not.toContain("payroll");
  expect(modulesFor(["USE_AI", "VIEW_PAYROLL"], true).map((m) => m.key)).toContain("payroll");
  expect(modulesFor(["USE_AI"], false).map((m) => m.key)).toEqual(["draft"]);   // without data only drafting is offered
});

test("follow-up questions come from the lookups an answer used", () => {
  const f = followUps([{ id: "1", label: "x", status: "done", tool: "ho_day" }, { id: "2", label: "y", status: "failed", tool: "sales_day" }]);
  expect(f.map((s) => s.label)).toEqual(["By department", "List the absent", "Compare with the day before"]);
  expect(followUps(undefined)).toEqual([]);
});

test("a table becomes a chart only when a column is numeric in every row", () => {
  const c = chartable([["HOD", "Present", "Rate"], ["A", "10", "91%"], ["B", "8", "80%"], ["Total", "18", "86%"]]);
  expect(c?.unit).toBe("%");
  expect(c?.bars.map((b) => b.label)).toEqual(["A", "B"]);                        // the total row is not a bar
  expect(chartable([["Name", "Note"], ["A", "late"], ["B", "absent"]])).toBeNull();
  expect(chartable([["Name", "Count"], ["A", "1"]])).toBeNull();                   // one row is not worth a chart
});

test("conversations are kept as threads; a new chat starts a new one", async () => {
  vi.spyOn(globalThis, "fetch").mockImplementation((() => Promise.resolve(streamed(
    sse("meta", { provider: "groq", label: "Quick Assist", model: "m", fallback: null }) + sse("delta", { text: "Ok" })))) as typeof fetch);
  const store = new AssistantStore();
  await store.send("First question", "auto");
  store.newThread();
  await store.send("Second question", "auto");
  const s = store.get();
  expect(s.threads.map((t) => t.title)).toEqual(["Second question", "First question"]);
  expect(s.threads[0]!.turns.map((t) => t.content)).toEqual(["Second question", "Ok"]);
  expect(s.threads[0]!.turns[1]!.ms).toBeGreaterThanOrEqual(0);
  store.remove(s.threads[0]!.id);
  expect(store.get().threads).toHaveLength(1);
  expect(store.get().activeId).toBeNull();
});

test("typing / opens ready questions; arrows and Enter pick one, Escape closes", async () => {
  const spy = vi.spyOn(globalThis, "fetch").mockImplementation((() => Promise.resolve(streamed(sse("delta", { text: "Ok" })))) as typeof fetch);
  render(<AssistantDrawer open onClose={() => {}} status={STATUS} onAsked={() => {}} />);
  const box = screen.getByLabelText("Your question");
  await userEvent.type(box, "/sales");
  const list = screen.getByRole("listbox", { name: "Ready questions" });
  const options = within(list).getAllByRole("option");
  expect(options[0]).toHaveTextContent("/sales");
  expect(options[0]).toHaveAttribute("aria-selected", "true");
  await userEvent.keyboard("{ArrowDown}");
  expect(options[1]).toHaveAttribute("aria-selected", "true");
  await userEvent.keyboard("{Escape}");
  expect(screen.queryByRole("listbox")).not.toBeInTheDocument();
  expect(box).toHaveValue("");

  await userEvent.type(box, "/fresh");
  await userEvent.keyboard("{Enter}");
  await waitFor(() => expect(spy).toHaveBeenCalled());
  const sent = JSON.parse(String(spy.mock.calls[0]![1]!.body));
  expect(sent.messages[0].content).toBe("How up to date is each data source right now?");
});

test("an answer table can be shown as a chart; lookups show their source and date; follow-ups are offered", async () => {
  const body = sse("activity", { id: "t1", kind: "tool", tool: "ho_day", label: "Read the Head Office day", status: "done",
      source: "Head Office report", as_of: "2026-12-01" })
    + sse("meta", { provider: "groq", label: "Quick Assist", model: "m", fallback: null, data: true, grounding: { figures: 2, untraced: 0, examples: [] } })
    + sse("delta", { text: "| HOD | Absent |\n|---|---|\n| North | 4 |\n| South | 2 |\n" });
  vi.spyOn(globalThis, "fetch").mockImplementation((() => Promise.resolve(streamed(body))) as typeof fetch);
  render(<AssistantDrawer open onClose={() => {}} status={STATUS} onAsked={() => {}} />);
  await userEvent.type(screen.getByLabelText("Your question"), "Absent by HOD{Enter}");
  expect(await screen.findByRole("cell", { name: "North" })).toBeInTheDocument();
  expect(screen.getByText("Head Office report")).toBeInTheDocument();
  expect(screen.getByText("as of 2026-12-01")).toBeInTheDocument();
  await userEvent.click(screen.getByRole("button", { name: "Chart" }));
  expect(screen.queryByRole("cell", { name: "North" })).not.toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Chart" })).toHaveAttribute("aria-pressed", "true");
  expect(screen.getByRole("button", { name: "By department" })).toBeInTheDocument();   // from the ho_day lookup
});

test("the evidence panel shows the figure check, sources and what was masked", () => {
  const turn: ChatTurn = { id: 1, role: "assistant", content: "x", at: new Date(), ms: 1500,
    meta: { provider: "groq", label: "Quick Assist", model: "gpt-oss", fallback: null, data: true, masked: { PAN: 2 },
      grounding: { figures: 4, untraced: 1, examples: ["300"] } },
    steps: [{ id: "a", label: "Read", status: "done", tool: "ho_day", source: "Head Office report", as_of: "2026-12-01" }] };
  render(<EvidencePanel turn={turn} />);
  expect(screen.getByText("3/4")).toBeInTheDocument();
  expect(screen.getByRole("note")).toHaveTextContent("Not traced: 300");
  expect(screen.getByRole("region", { name: "Sources" })).toHaveTextContent("Head Office report · 2026-12-01");
  expect(screen.getByText("2 PANs.")).toBeInTheDocument();
  expect(screen.getByText("1.5 s")).toBeInTheDocument();
});

test("the full page lists conversations, answers in the middle and shows evidence on the right", async () => {
  vi.spyOn(globalThis, "fetch").mockImplementation(((u: RequestInfo | URL) => Promise.resolve(String(u).includes("/ai/status") ? json(STATUS)
    : streamed(sse("meta", { provider: "groq", label: "Quick Assist", model: "m", fallback: null, data: true,
        grounding: { figures: 1, untraced: 0, examples: [] } }) + sse("delta", { text: "12 absent." })))) as typeof fetch);
  render(<ApisiqPage />);
  expect(await screen.findByRole("heading", { name: "APISIQ", level: 1 })).toBeInTheDocument();
  expect(screen.getByRole("heading", { name: /Asha$/ })).toBeInTheDocument();
  await userEvent.type(screen.getByLabelText("Your question"), "How many absent?{Enter}");
  expect(await screen.findByText("12 absent.")).toBeInTheDocument();
  const threads = screen.getByRole("complementary", { name: "Conversations" });
  expect(within(threads).getByRole("button", { name: /^How many absent\?/ })).toHaveAttribute("aria-current", "true");
  const evidence = screen.getByRole("complementary", { name: "Evidence" });
  expect(within(evidence).getByText("1/1")).toBeInTheDocument();
  await userEvent.click(within(threads).getByRole("button", { name: "New chat" }));
  expect(screen.getByRole("region", { name: "Field Sales" })).toBeInTheDocument();     // back to the welcome cards
});

test("the full page says when APISIQ is switched off", async () => {
  vi.spyOn(globalThis, "fetch").mockImplementation((() => Promise.resolve(json({ ...STATUS, enabled: false }))) as typeof fetch);
  render(<ApisiqPage />);
  expect(await screen.findByRole("heading", { name: "APISIQ is switched off" })).toBeInTheDocument();
});
