import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes, useLocation } from "react-router-dom";
import { afterEach, vi } from "vitest";
import { RoutingMaster, type RoutingMap } from "./RoutingMasterPage";

vi.mock("./EmployeesPage", () => ({ EmployeesPage: () => <p>employee editor</p> }));

const person = (code: string, name: string) => ({ code, name, group: "Production", head: "Head One", joined: "2024-01-02", notes: "" });
const MAP: RoutingMap = {
  module: "HO",
  glance: { staff_active: 3, staff_left: 1, recipients: 2, emails_per_day: 2, who_gets_email: "Each HOD", daily_subject: "Daily Attendance | date | recipient name",
    monthly_subject: "Monthly Attendance | month | recipient name", always_cc: [], always_bcc: ["hr.head@example.com"], director_email: "off",
    hr_email: "on", mode: "live", approval_required: false, auto_send: true, waits_for: "the Permission Report", sender: "attendance@example.com" },
  rules: [{ n: 1, key: "recorded", rule: "Routing issue recorded", result: "Held for HR.", people: 0 },
          { n: 2, key: "hod", rule: "No Sub split ID, one HOD email", result: "The HOD gets the person.", people: 3 }],
  notes: ["The first rule that matches decides the route."],
  counting: [{ label: "Excluded codes", value: "^TEST$" }],
  recipients: [
    { key: "head.one@example.com", name: "Head One", role: "HOD", to: ["head.one@example.com"], cc: [], bcc: ["hr.head@example.com"], status: "OK",
      note: null, people: [person("E1", "Asha Synth"), person("E2", "Bimal Synth")] },
    { key: "head.two@example.com", name: "Head Two", role: "HOD", to: ["head.two@example.com"], cc: [], bcc: ["hr.head@example.com"], status: "DISABLED",
      note: "Switched off for this recipient.", people: [person("E3", "Charu Synth")] },
  ],
  not_in_email: [{ code: "D1", name: "Director Synth", group: "Director Office", reason: "No HOD: goes to the Director report, which is switched off" }],
  to_fix: [],
  change: [{ what: "CC / BCC", where: "Settings, Email", link: "/settings" }],
};

function Where() { const l = useLocation(); return <p data-testid="where">{l.search}</p>; }
function mount(body: unknown, at = "/employees") {
  vi.spyOn(globalThis, "fetch").mockResolvedValue(new Response(JSON.stringify(body), { status: 200, headers: { "Content-Type": "application/json" } }));
  return render(<MemoryRouter initialEntries={[at]}><Routes><Route path="/employees" element={<><RoutingMaster module="HO" /><Where /></>} /></Routes></MemoryRouter>);
}
afterEach(() => vi.restoreAllMocks());

test("overview shows the module at a glance, the rules in order with their counts and how to change them", async () => {
  mount(MAP);
  expect(await screen.findByText("Director off · HR on")).toBeInTheDocument();
  expect(screen.getByText("hr.head@example.com")).toBeInTheDocument();
  expect(screen.getByText("Mode live; auto send on; waits for the Permission Report")).toBeInTheDocument();
  const rules = screen.getByRole("heading", { name: /Routing rules/ }).closest("section") as HTMLElement;
  const items = within(rules).getAllByRole("listitem").filter((li) => li.querySelector(".rm-n"));
  expect(items.map((li) => li.textContent)).toEqual([
    expect.stringContaining("Routing issue recorded"), expect.stringContaining("3 people")]);
  expect(screen.getByRole("link", { name: "Settings, Email" })).toHaveAttribute("href", "/settings");
  expect(within(screen.getByRole("list", { name: "Routing at a glance" })).getByText("1")).toBeInTheDocument();   // not in any email
});

test("recipients open to their people, search finds a person inside an email, tabs keep the view in the address", async () => {
  mount(MAP);
  await screen.findByRole("tablist", { name: "Routing master views" });
  const tab = screen.getByRole("tab", { name: /Recipients/ });
  tab.focus();
  await userEvent.keyboard("{ArrowRight}");
  expect(screen.getByRole("tab", { name: /Not in any email/ })).toHaveAttribute("aria-selected", "true");
  expect(screen.getByText(/which is switched off/)).toBeInTheDocument();
  expect(screen.getByTestId("where")).toHaveTextContent("?view=missing");
  await userEvent.click(screen.getByRole("tab", { name: /Recipients/ }));
  const head = screen.getByRole("button", { name: /Head One/ });
  expect(head).toHaveAttribute("aria-expanded", "false");
  await userEvent.click(head);
  expect(screen.getByText("Bimal Synth")).toBeInTheDocument();
  await userEvent.type(screen.getByLabelText("Find a recipient or an employee"), "charu");
  expect(screen.getByRole("button", { name: /Head Two/ })).toHaveAttribute("aria-expanded", "true");
  expect(screen.getByText("Charu Synth")).toBeInTheDocument();
  expect(screen.getByText("Switched off for this recipient.")).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: /Head One/ })).not.toBeInTheDocument();
});

test("Head Office keeps the employee editor as a view; nothing to fix says so", async () => {
  mount(MAP, "/employees?view=fix");
  expect(await screen.findByText(/Nothing to fix/)).toBeInTheDocument();
  await userEvent.click(screen.getByRole("tab", { name: "Employees" }));
  expect(screen.getByText("employee editor")).toBeInTheDocument();
});

test("an unexpected answer shows a notice instead of breaking the page", async () => {
  mount([]);
  expect(await screen.findByText(/could not be read/)).toBeInTheDocument();
});
