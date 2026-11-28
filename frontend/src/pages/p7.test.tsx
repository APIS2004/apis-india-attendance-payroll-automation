import type { ReactElement } from "react";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes, useLocation } from "react-router-dom";
import { afterEach, vi } from "vitest";
import { AuditLogPage } from "./AuditLogPage";
import { DataReportsPage } from "./DataReportsPage";
import { UploadCheckResult } from "../sales/pages";

vi.mock("../auth/AuthContext", () => ({
  useAuth: () => ({
    me: { user_id: 1, username: "hr.one", display_name: "HR One", roles: ["HR"], role_labels: ["HR Operator"], permissions: ["VIEW_INSIGHTS"],
      departments: [], environment: "testing", app_name: "HR", idle_timeout_minutes: 30, auth_mode: "local",
      navigation: [{ section: "Overview", title: "Command Centre", slug: "command-centre", implemented: true, phase: null },
                   { section: "Staff & Attendance", title: "Staff directory", slug: "staff-management", implemented: true, phase: null }] },
    logout: vi.fn(),
  }),
}));

const ok = (body: unknown) => new Response(JSON.stringify(body), { status: 200, headers: { "Content-Type": "application/json" } });
function route(map: Record<string, unknown>) {
  return vi.spyOn(globalThis, "fetch").mockImplementation(((input: RequestInfo | URL) => {
    const url = String(input);
    const key = Object.keys(map).find((k) => url.includes(k));
    return Promise.resolve(key ? ok(map[key]) : new Response("{}", { status: 404 }));
  }) as typeof fetch);
}
const wrap = (ui: ReactElement) => render(<MemoryRouter>{ui}</MemoryRouter>);
afterEach(() => vi.restoreAllMocks());

test("audit log lists entries, filters by action and pages back", async () => {
  const spy = route({ "/v1/admin/audit": { actions: ["LOGIN", "SALES_CHANGE"], more: true, next_before_id: 41, entries: [
    { id: 42, at: "2026-11-28T06:00:00Z", username: "hr.one", action: "SALES_CHANGE", outcome: "SUCCESS",
      detail: { method: "POST", route: "/sales/upload", params: {}, status: 200 } }] } });
  wrap(<AuditLogPage />);
  expect(await screen.findByText("POST /sales/upload → 200")).toBeInTheDocument();
  await userEvent.selectOptions(screen.getByLabelText("Action"), "LOGIN");
  expect(spy.mock.calls.some(([u]) => String(u).includes("action=LOGIN"))).toBe(true);
  await userEvent.click(screen.getByRole("button", { name: "Older entries" }));
  expect(spy.mock.calls.some(([u]) => String(u).includes("before_id=41"))).toBe(true);
});

test("data reports show sync totals, quality items by area and Excel links", async () => {
  route({
    "/v1/reports/sync": { totals: [{ api: "EMPLOYEES", runs: 2, SUCCESS: 1, PARTIAL: 0, FAILED: 1, received: 2469, inserted: 3, updated: 5, rejected: 0 }],
      runs: [{ id: 7, api: "EMPLOYEES", status: "FAILED", started_at: "2026-11-28T05:00:00Z", seconds: 2, fetched: 0, inserted: 0, updated: 0, rejected: 0, error_kind: "AUTH" }] },
    "/v1/reports/data-quality": { total: 2, by_area: { "Employee masters": 1, "Sales (Bizom) vs Pocket HRMS": 1 }, items: [
      { area: "Employee masters", source: "M1_ROUTING_MASTER vs POCKET_HRMS", code: "E9", kind: "NAME", detail: "Name differs", date: null },
      { area: "Sales (Bizom) vs Pocket HRMS", source: "Bizom + Pocket HRMS", code: "SL1", kind: "NOT_IN_POCKET", detail: "Employee code not found", date: "2026-11-27" }] },
  });
  wrap(<DataReportsPage />);
  expect((await screen.findAllByText("Employee Master API")).length).toBeGreaterThan(0);
  expect(screen.getByText("AUTH")).toBeInTheDocument();
  expect(await screen.findByText("Name differs")).toBeInTheDocument();
  await userEvent.click(screen.getByRole("button", { name: /Sales \(Bizom\) vs Pocket HRMS 1/ }));
  expect(screen.queryByText("Name differs")).not.toBeInTheDocument();
  const links = screen.getAllByRole("link", { name: "Excel" }).map((a) => a.getAttribute("href"));
  expect(links.some((h) => h?.includes("/v1/reports/sync") && h.includes("format=xlsx"))).toBe(true);
  expect(links.some((h) => h?.includes("/v1/reports/data-quality") && h.includes("format=xlsx"))).toBe(true);
  expect(document.body.textContent?.toLowerCase()).not.toContain("fraud");
});

test("Bizom check result explains a missing report and an already uploaded day", () => {
  wrap(<UploadCheckResult check={{ complete: false, missing_reports: ["6472"], problems: [],
    already_uploaded: { complete: false, uploaded_by: "hr.one", uploaded_at: "2026-11-28T05:00:00Z" },
    files: [{ file: "Attendancereport.csv", report_id: "20447", report: "Bizom Attendance report", date: "2026-11-27", rows: 120, people: 118, problems: [] },
            { file: "x.csv", report_id: null, report: null, date: null, rows: 0, people: 0, problems: ["not a Bizom report"] }] }} />);
  expect(screen.getByText(/missing report 6472/)).toBeInTheDocument();
  expect(screen.getByText(/incomplete - processing completes it/)).toBeInTheDocument();
  const table = screen.getByRole("table");
  expect(within(table).getByText("20447 · Bizom Attendance report")).toBeInTheDocument();
  expect(within(table).getByText("not a Bizom report")).toBeInTheDocument();
});

function Where() {
  const l = useLocation();
  return <p>at {l.pathname}{l.search}</p>;
}

test("quick search (Ctrl+K) finds pages and employees and opens them", async () => {
  route({ "/v1/staff/dashboard": { employees: [{ code: "SL00157", name: "Asha Field", department: "Sales", designation: "SO" }] } });
  const { Layout } = await import("../components/Layout");
  render(<MemoryRouter initialEntries={["/command-centre"]}><Routes>
    <Route element={<Layout />}><Route path="*" element={<Where />} /></Route></Routes></MemoryRouter>);
  await userEvent.keyboard("{Control>}k{/Control}");
  const box = screen.getByRole("combobox");
  await userEvent.type(box, "staff");
  expect(screen.getByRole("option", { name: /Staff directory/ })).toBeInTheDocument();
  await userEvent.clear(box);
  await userEvent.type(box, "SL00157");
  expect(await screen.findByRole("option", { name: /Asha Field \(SL00157\)/ })).toBeInTheDocument();
  await userEvent.keyboard("{ArrowDown}{Enter}");
  expect(screen.getByText("at /staff-management?q=SL00157&status=ALL")).toBeInTheDocument();
  await userEvent.click(screen.getByRole("button", { name: "Quick search (Ctrl+K)" }));
  await userEvent.keyboard("{Escape}");
  expect(screen.queryByRole("dialog", { name: "Quick search" })).not.toBeInTheDocument();
});
