import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { afterEach, vi } from "vitest";
import { FeedbackProvider } from "../components/feedback";
import { ApiCoveragePage, ago } from "./ApiCoveragePage";

let perms = ["VIEW_INSIGHTS", "MANAGE_EMPLOYEES"];
vi.mock("../auth/AuthContext", () => ({ useAuth: () => ({ hasPermission: (p: string) => perms.includes(p) }) }));

const NOW = Date.parse("2026-11-30T06:00:00Z");
const run = (over: object) => ({ id: 1, status: "SUCCESS", started_at: "2026-11-30T05:50:00Z", finished_at: "2026-11-30T05:50:04Z", seconds: 4,
  fetched: 2469, inserted: 2, updated: 5, unchanged: 2462, rejected: 0, error_kind: null, error: null, triggered_by: "scheduler",
  sync_type: "EMPLOYEES", target_from: null, target_to: null, ...over });
const SYNC = {
  token_configured: true, schedule: "every 10 min",
  apis: {
    employees: { label: "Employee master", status: "SUCCESS", next_due: "2026-11-30T06:10:00Z", last_run: null, last_success: run({}) },
    attendance: { label: "Attendance", status: "FAILED", next_due: null, last_success: null,
      last_run: run({ id: 2, status: "FAILED", fetched: 0, error_kind: "TIMEOUT", error: "Pocket HRMS did not answer", sync_type: "ATTENDANCE" }) },
  },
  history: [run({ id: 2, status: "FAILED", fetched: 0, sync_type: "ATTENDANCE" }), run({})],
};
const COV = {
  generated_at: "2026-11-30T06:00:00Z", summary: { API: 1, PARTIAL: 0, MANUAL: 1, MISSING: 0 },
  rows: [
    { key: "ho_day_status", need: "Day status per person", source: "Get Attendance", status: "API", have: 690, of: 698, pct: 98.9 },
    { key: "ho_permissions", need: "Permissions", source: "Manual entry", status: "MANUAL", have: null, of: null, pct: null },
  ],
  readiness: { mode: "parallel", ready: false, blockers: ["3 Pocket HRMS values are not mapped"], still_manual: [] },
};

function mock() {
  const posted: string[] = [];
  vi.spyOn(globalThis, "fetch").mockImplementation(((input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    const body = url.includes("/v1/staff/sync") && init?.method === "POST" ? (posted.push(url), { status: "SUCCESS" })
      : url.includes("/v1/sync-centre") ? SYNC : url.includes("/v1/api-mode/coverage") ? COV : null;
    return Promise.resolve(new Response(JSON.stringify(body ?? {}), { status: body ? 200 : 404, headers: { "Content-Type": "application/json" } }));
  }) as typeof fetch);
  return posted;
}

afterEach(() => { vi.restoreAllMocks(); perms = ["VIEW_INSIGHTS", "MANAGE_EMPLOYEES"]; });

test("relative times read naturally", () => {
  expect(ago(null, NOW)).toBe("never");
  expect(ago("2026-11-30T05:59:40Z", NOW)).toBe("just now");
  expect(ago("2026-11-30T05:50:00Z", NOW)).toBe("10 min ago");
  expect(ago("2026-11-30T03:00:00Z", NOW)).toBe("3 h ago");
  expect(ago("2026-11-30T06:10:00Z", NOW)).toBe("in 10 min");
});

test("API mode shows live feeds, the failure, inputs and runs, and syncs on demand", async () => {
  const posted = mock();
  render(<FeedbackProvider><MemoryRouter><ApiCoveragePage /></MemoryRouter></FeedbackProvider>);
  expect(await screen.findByRole("heading", { level: 1, name: "API mode (Pocket HRMS)" })).toBeInTheDocument();
  const glance = await screen.findByRole("list", { name: "Pocket HRMS at a glance" });
  expect(within(glance).getByText("1 of 2")).toBeInTheDocument();
  expect(within(glance).getByText("2,469")).toBeInTheDocument();
  expect(await within(glance).findByText("Parallel run")).toBeInTheDocument();
  expect(screen.getByText("Attendance: TIMEOUT - Pocket HRMS did not answer")).toBeInTheDocument();

  const feeds = screen.getByRole("heading", { name: "Feeds" }).closest("section") as HTMLElement;
  const employees = within(feeds).getByRole("row", { name: /Employee master/ });
  expect(employees).toHaveTextContent("OK");
  expect(employees).toHaveTextContent("2 / 5");
  expect(within(feeds).getByRole("row", { name: /Attendance/ })).toHaveTextContent("Failed");

  expect(screen.getByText(/3 Pocket HRMS values are not mapped/)).toBeInTheDocument();
  expect(screen.getByText("Day status per person")).toBeInTheDocument();
  expect(screen.getByText("690 / 698")).toBeInTheDocument();
  expect(screen.getByRole("link", { name: "Settings" })).toHaveAttribute("href", "/api-mode/settings");

  await userEvent.click(screen.getByRole("button", { name: "Sync now" }));
  await waitFor(() => expect(posted).toHaveLength(1));
  expect(await screen.findByText("Sync finished.")).toBeInTheDocument();
});

test("without MANAGE_EMPLOYEES there is no Sync now button", async () => {
  perms = ["VIEW_INSIGHTS"];
  mock();
  render(<FeedbackProvider><MemoryRouter><ApiCoveragePage /></MemoryRouter></FeedbackProvider>);
  await screen.findByRole("heading", { name: "Feeds" });
  expect(screen.queryByRole("button", { name: "Sync now" })).not.toBeInTheDocument();
});
