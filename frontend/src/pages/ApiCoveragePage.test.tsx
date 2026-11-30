import { render, screen, within } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, vi } from "vitest";
import { ApiCoveragePage } from "./ApiCoveragePage";

const sync = (status = "SUCCESS", stale = false) => ({ type: "DAY_STATUS", status, at: "2026-11-30T05:40:00Z", stale, error: null });
const COV = {
  generated_at: "2026-11-30T06:00:00Z",
  summary: { API: 1, PARTIAL: 1, MANUAL: 1, MISSING: 0 },
  rows: [
    { key: "ho_day_status", area: "HO/Plant attendance", need: "Day status, planned shift and punches per person", replaces: "Attendance Summary upload",
      source: "Pocket HRMS · Get Attendance", status: "API", have: 690, of: 698, pct: 98.9, last_sync: sync(), note: "Last day synced: 29-Nov-2026" },
    { key: "ho_permissions", area: "HO/Plant attendance", need: "Permissions", replaces: "Permission Report upload",
      source: "None - not in any Pocket HRMS API", status: "MANUAL", have: null, of: null, pct: null, last_sync: null, note: "Entered manually." },
    { key: "reporting_manager", area: "Routing", need: "Reporting manager of each person", replaces: "Reporting manager column (manual)",
      source: "Pocket HRMS · Employee master", status: "PARTIAL", have: 300, of: 698, pct: 43, last_sync: sync("FAILED"), note: "" },
  ],
  readiness: { mode: "parallel", ready: false, blockers: ["3 Pocket HRMS value(s) are not mapped (API mode settings)."],
    still_manual: ["Permissions (no Pocket HRMS API)", "Bizom reports (no Bizom API connected)"] },
};

afterEach(() => vi.restoreAllMocks());

test("API mode shows, per input, what the API delivers, what is manual and what still blocks API-first", async () => {
  vi.spyOn(globalThis, "fetch").mockResolvedValue(new Response(JSON.stringify(COV), { status: 200, headers: { "Content-Type": "application/json" } }));
  render(<MemoryRouter><ApiCoveragePage /></MemoryRouter>);
  expect(await screen.findByRole("heading", { name: "API mode (Pocket HRMS)" })).toBeInTheDocument();
  expect(screen.getByText("Parallel run (compare only)")).toBeInTheDocument();
  expect(screen.getByText(/3 Pocket HRMS value\(s\) are not mapped/)).toBeInTheDocument();
  expect(screen.getByText(/Still manual whatever the mode: Permissions/)).toBeInTheDocument();

  const ho = screen.getByRole("heading", { name: "HO/Plant attendance" }).closest(".card") as HTMLElement;
  const rows = within(ho).getAllByRole("row");
  expect(rows[1]).toHaveTextContent("Replaces: Attendance Summary upload");
  expect(within(rows[1]!).getByText("From API")).toBeInTheDocument();
  expect(rows[1]).toHaveTextContent("690 of 698 (98.9%)");
  expect(within(rows[2]!).getByText("Manual")).toBeInTheDocument();

  const routing = screen.getByRole("heading", { name: "Routing" }).closest(".card") as HTMLElement;
  expect(within(routing).getByText("API, incomplete")).toBeInTheDocument();
  expect(within(routing).getByText(/failed/)).toBeInTheDocument();
  expect(screen.getByRole("link", { name: "API mode settings" })).toHaveAttribute("href", "/api-mode/settings");
});
