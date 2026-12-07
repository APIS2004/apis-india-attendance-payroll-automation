import type { ReactElement } from "react";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes, useLocation } from "react-router-dom";
import { afterEach, vi } from "vitest";
import { UploadCheckResult } from "../sales/pages";

vi.mock("../auth/AuthContext", () => ({
  useAuth: () => ({
    me: { user_id: 1, username: "hr.one", display_name: "HR One", roles: ["HR"], role_labels: ["HR Operator"], permissions: ["VIEW_INSIGHTS"],
      departments: [], environment: "testing", app_name: "HR", idle_timeout_minutes: 30, auth_mode: "local",
      navigation: [{ section: "Overview", title: "Command Centre", slug: "command-centre", implemented: true, phase: null },
                   { section: "Reports", title: "Employee report", slug: "employee-report", implemented: true, phase: null }] },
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
  await userEvent.type(box, "employee");
  expect(screen.getByRole("option", { name: /Employee report/ })).toBeInTheDocument();
  await userEvent.clear(box);
  await userEvent.type(box, "SL00157");
  expect(await screen.findByRole("option", { name: /Asha Field \(SL00157\)/ })).toBeInTheDocument();
  await userEvent.keyboard("{ArrowDown}{Enter}");
  expect(screen.getByText("at /employee-report?code=SL00157")).toBeInTheDocument();
  await userEvent.click(screen.getByRole("button", { name: "Quick search (Ctrl+K)" }));
  await userEvent.keyboard("{Escape}");
  expect(screen.queryByRole("dialog", { name: "Quick search" })).not.toBeInTheDocument();
});
