import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { afterEach, vi } from "vitest";
import { EmployeesPage } from "./EmployeesPage";

vi.mock("../auth/AuthContext", () => ({ useAuth: () => ({ hasPermission: () => true }) }));
vi.mock("./RoutingSuggestionsCard", () => ({ RoutingSuggestionsCard: () => null }));

const base = { department: "IT", date_of_joining: "2024-01-10", hod_name: "Head One", hod_email: "", team_lead_email: "", also_to: "",
  team: "Direct to HOD", reporting_manager: "", status: "ACTIVE", exit_date: null, source: "POCKET", updated_at: "2026-12-08T00:00:00",
  updated_by: "Pocket HRMS", routing_issue: "" };
const LIST = {
  from_pocket: true,
  employees: [{ ...base, id: 1, code: "T001", name: "Synth One", from_api: ["name", "department", "date_of_joining", "hod_name", "status"] },
              { ...base, id: 2, code: "T002", name: "Synth Two", hod_email: "head.one@example.com", from_api: ["name", "status"] }],
  summary: { total: 2, active: 2, left: 0, hods: [], departments: ["IT"], hods_without_email: [], shared_hod_names: [] },
};
const PREVIEW = {
  config: { on: true, updated_by: "hr.one", last_run: null }, counts: { add: 1, update: 0, left: 0, restore: 0 }, fields: {},
  not_in_pocket: 0, pocket_people: 3, categories: ["head office", "plant"],
  add: [{ code: "T003", name: "Synth Three" }], update: [], left: [], restore: [],
};

function mount() {
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const url = String(input);
    const body = url.includes("/routing/from-pocket") ? PREVIEW : url.includes("/history") ? [] : LIST;
    return new Response(JSON.stringify(body), { status: 200, headers: { "Content-Type": "application/json" } });
  });
  return render(<MemoryRouter><EmployeesPage /></MemoryRouter>);
}
afterEach(() => vi.restoreAllMocks());

test("employees from Pocket HRMS: only the fields it leaves empty are editable, and the gaps are easy to find", async () => {
  mount();
  expect(await screen.findByText("Employees from Pocket HRMS")).toBeInTheDocument();
  expect(screen.getByText("Automatic")).toBeInTheDocument();
  expect(screen.getByText("1 to add")).toBeInTheDocument();
  expect(screen.queryByText("Add employee")).not.toBeInTheDocument();          // the list comes from Pocket HRMS
  expect(screen.queryByText("Import Excel")).not.toBeInTheDocument();
  expect(screen.getByText(/1 active employee has no HOD email and no Sub split ID/)).toBeInTheDocument();

  await userEvent.click(screen.getByRole("button", { name: "Show them" }));
  const table = screen.getByText("Employee list").closest("section")!;
  expect(within(table).getByText("Synth One")).toBeInTheDocument();
  expect(within(table).queryByText("Synth Two")).not.toBeInTheDocument();

  await userEvent.click(within(table).getByRole("button", { name: "Edit" }));
  const editor = screen.getByText("Synth One (T001)").closest("section")!;
  const label = (t: string) => within(editor).getByText(t, { selector: "span.field-label" }).closest("label")!;
  const input = (t: string) => label(t).querySelector("input")!;
  expect(input("Department")).toBeDisabled();
  expect(input("Employee name")).toBeDisabled();
  expect(input("HOD email")).toBeEnabled();                                   // Pocket HRMS has no HOD email
  expect(input("Team lead email (Sub split ID)")).toBeEnabled();
  expect(input("Reporting manager")).toBeEnabled();                           // blank in Pocket HRMS for this person
  expect(screen.queryByRole("button", { name: "Mark as Left" })).not.toBeInTheDocument();
});
