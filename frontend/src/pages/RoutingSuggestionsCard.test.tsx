import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, vi } from "vitest";
import { RoutingSuggestionsCard } from "./RoutingSuggestionsCard";

const json = (b: unknown) => new Response(JSON.stringify(b), { status: 200, headers: { "Content-Type": "application/json" } });
const ITEMS = [
  { id: "HO:HO1:team_lead_email", master: "HO", code: "HO1", name: "Ravi One", field: "team_lead_email", label: "Team-lead email (Sub split ID)",
    current: null, suggested: "manoj.m@apis.example", source: "reporting manager's work email (Pocket HRMS)", kind: "fill" },
  { id: "HO:HO2:reporting_manager", master: "HO", code: "HO2", name: "Sita Two", field: "reporting_manager", label: "Reporting manager",
    current: "Someone Else", suggested: "Manoj Manager", source: "Pocket HRMS employee master", kind: "differs" },
  { id: "HO:HO3:new", master: "HO", code: "HO3", name: "New Person", field: "new", label: "Not in the routing master", current: null,
    suggested: { name: "New Person", department: "IT", hod_name: "Asha Hod", hod_email: null, reporting_manager: "Manoj Manager", team_lead_email: null },
    source: "Pocket HRMS employee master", kind: "new" },
  { id: "SALES:SL1:manager_email", master: "SALES", code: "SL1", name: "Sales One", field: "manager_email", label: "Manager email",
    current: null, suggested: "manoj.m@apis.example", source: "x", kind: "fill" },
];
afterEach(() => vi.restoreAllMocks());

test("HR sees Pocket HRMS routing suggestions next to the master and applies only the picked ones", async () => {
  const spy = vi.spyOn(globalThis, "fetch").mockImplementation(((_u: RequestInfo | URL, init?: RequestInit) =>
    Promise.resolve(init?.method === "POST" ? json({ applied: ["HO:HO1:team_lead_email"], failed: [], not_found: [] })
      : json({ items: ITEMS, counts: { fill: 2, differs: 1, new: 1 } }))) as typeof fetch);
  render(<RoutingSuggestionsCard master="HO" canApply />);
  expect(await screen.findByRole("heading", { name: "From Pocket HRMS: 3 routing suggestion(s)" })).toBeInTheDocument();
  expect(screen.queryByText("Sita Two")).not.toBeInTheDocument();                  // differs: hidden by default
  expect(screen.queryByText("Sales One")).not.toBeInTheDocument();                 // other master
  await userEvent.click(screen.getByRole("checkbox", { name: /Only gaps and new people/ }));
  const row = screen.getByText("Sita Two").closest("tr")!;
  expect(within(row).getByText("Someone Else")).toBeInTheDocument();
  expect(within(row).getByText("Differs from HR's value")).toBeInTheDocument();

  await userEvent.click(screen.getByRole("checkbox", { name: "Apply Team-lead email (Sub split ID) for Ravi One" }));
  await userEvent.click(screen.getByRole("button", { name: "Apply 1 selected" }));
  expect(await screen.findByText(/Applied 1\./)).toBeInTheDocument();
  const post = spy.mock.calls.find(([, i]) => i?.method === "POST")!;
  expect(JSON.parse(String(post[1]!.body))).toEqual({ ids: ["HO:HO1:team_lead_email"] });
});

test("without MANAGE_EMPLOYEES the suggestions are shown but cannot be applied", async () => {
  vi.spyOn(globalThis, "fetch").mockResolvedValue(json({ items: ITEMS, counts: { fill: 2, differs: 1, new: 1 } }));
  render(<RoutingSuggestionsCard master="SALES" canApply={false} />);
  expect(await screen.findByText("Sales One")).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: /Apply/ })).not.toBeInTheDocument();
});

test("an unexpected answer shows nothing instead of breaking the page", async () => {
  vi.spyOn(globalThis, "fetch").mockResolvedValue(json([{ code: "E1", name: "Not suggestions" }]));
  const { container } = render(<RoutingSuggestionsCard master="HO" canApply />);
  await new Promise((r) => setTimeout(r, 50));
  expect(container).toBeEmptyDOMElement();
});
