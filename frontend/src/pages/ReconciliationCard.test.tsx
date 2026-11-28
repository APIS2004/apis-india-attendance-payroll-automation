import { render, screen, within } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, vi } from "vitest";
import { ReconciliationCard, type Reconciliation } from "./ReconciliationCard";

const REC: Reconciliation = {
  date: "2026-11-13", employees: 9,
  identity: { available: true, checked: 9, counts: { NAME: 1 }, items: [
    { code: "E2", name: "Late Arrival", kind: "NAME", explanation: "Name differs from Pocket HRMS", file_value: "Late Arrival", pocket_value: "Late Arrivl" }] },
  punches: { available: true, checked: 9, counts: { MATCH: 8, IN_DIFFERS: 1 }, api_only: 1, api_only_codes: ["GHOST1"], items: [
    { code: "E2", name: "Late Arrival", kind: "IN_DIFFERS", explanation: "", file_in: "11:15", file_out: "19:30", api_in: "11:20",
      api_out: "19:30", in_minutes: -5, out_minutes: 0, status: "PRESENT" }] },
};
const respond = (body: unknown) => vi.spyOn(globalThis, "fetch").mockResolvedValue(
  new Response(JSON.stringify(body), { status: 200, headers: { "Content-Type": "application/json" } }));

afterEach(() => vi.restoreAllMocks());

test("reconciliation lists identity and punch differences with a CSV export", async () => {
  respond(REC);
  render(<MemoryRouter><ReconciliationCard date="2026-11-13" /></MemoryRouter>);
  expect(await screen.findByText("Late Arrivl")).toBeInTheDocument();
  expect(screen.getByText(/8 of 9 match/)).toBeInTheDocument();
  expect(screen.getByText(/1 more people are in the API/)).toBeInTheDocument();
  const tables = screen.getAllByRole("table");
  expect(within(tables[1]).getByText(/11:20 \(-5 min\)/)).toBeInTheDocument();
  expect(screen.getByRole("link", { name: "CSV" })).toHaveAttribute("href", expect.stringContaining("/v1/days/2026-11-13/reconciliation?format=csv"));
  expect(screen.getByText(/are not changed by this/)).toBeInTheDocument();
});

test("reconciliation says when Pocket HRMS has nothing to compare", async () => {
  respond({ ...REC, identity: { available: false, note: "Pocket HRMS employee master is not synchronised yet - check skipped.", checked: 0, counts: {}, items: [] },
    punches: { available: false, note: "No Pocket HRMS attendance synchronised for 13-Nov-2026 - check skipped.", checked: 0, counts: {}, items: [] } });
  render(<MemoryRouter><ReconciliationCard date="2026-11-13" /></MemoryRouter>);
  expect(await screen.findByText(/employee master is not synchronised/)).toBeInTheDocument();
  expect(screen.getByText(/No Pocket HRMS attendance synchronised/)).toBeInTheDocument();
  expect(screen.queryByRole("link", { name: "CSV" })).not.toBeInTheDocument();
});

test("day status shows the Module 1 x Pocket HRMS cross-tab and the per-person differences (P11)", async () => {
  respond({ ...REC, day_status: { available: true, checked: 9, counts: { APPLICATION_ONLY_IN_POCKET: 1 }, api_only: 0,
    status_matrix: [{ module1: "PRESENT", pocket: "Present", count: 7 }, { module1: "LEAVE", pocket: "Leave", count: 2 }],
    application_matrix: [{ module1: "PRESENT", apply_type: "OD - FH", apply_status: "Approved", count: 1 }],
    items: [{ code: "E2", name: "Late Arrival", kind: "APPLICATION_ONLY_IN_POCKET", explanation: "", status: "PRESENT", pocket_status: "Present",
      file_shift: "General Shift", pocket_shift: "General Shift", file_application: null, pocket_application: "OD - FH Approved" }] } });
  render(<MemoryRouter><ReconciliationCard date="2026-11-13" /></MemoryRouter>);
  expect(await screen.findByText(/Day status \(Pocket HRMS Get Attendance\)/)).toBeInTheDocument();
  expect(screen.getAllByText("OD - FH").length).toBeGreaterThan(0);
  expect(screen.getByText("OD - FH Approved")).toBeInTheDocument();
  expect(screen.getByText("Application only in Pocket HRMS")).toBeInTheDocument();
  expect(screen.getByText(/nothing is mapped automatically/)).toBeInTheDocument();
});
