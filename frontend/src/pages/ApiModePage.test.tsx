import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { afterEach, vi } from "vitest";
import { AuthProvider } from "../auth/AuthContext";
import { ApiModePage, refetchNote } from "./ApiModePage";
import { PayrollCheckPage } from "./PocketReportsPages";

const ME = { user_id: 1, username: "admin", display_name: "Admin", roles: ["ADMIN"], departments: [], navigation: [],
  permissions: ["VIEW_INSIGHTS", "UPLOAD_AND_SEND", "MANAGE_SETTINGS", "MANAGE_EMPLOYEES", "ADMIN_USERS", "VIEW_PAYROLL"],
  environment: "testing", app_name: "APIS", idle_timeout_minutes: 30, auth_mode: "local" };
const STATE = { mode: "parallel", status_map: { Present: { kind: "PUNCHES", code: null } }, apply_map: {}, categories: [], updated_by: "admin",
  kinds: [{ value: "PUNCHES", label: "Decide from punches", needs_code: false, application_only: false },
    { value: "LEAVE", label: "Leave (full day)", needs_code: true, application_only: false },
    { value: "IGNORE", label: "Ignore (application only)", needs_code: false, application_only: true }],
  seen: { status: { Present: 600, Absent: 40 }, apply_type: { "OD - FH": 3 }, since: "2026-10-15" },
  unmapped: { status: ["Absent"], apply_type: ["OD - FH"] }, pocket_categories: ["Head Office"], file_categories: ["Head Office"],
  last_file_day: "2026-11-27", on_duty_code: "LD", wfh_code: "WFH" };
const CMP = { date: "2026-11-28", counts: { SAME: 9, STATUS_DIFFERS: 1 }, compared: 10, agreement_pct: 90, file_employees: 10, api_employees: 10,
  build: { rows: 10, pending_applications: [] },
  items: [{ code: "E5", name: "Ravi", kind: "STATUS_DIFFERS", file_status: "ABSENT", api_status: "LEAVE", file_late: 0, api_late: 0,
    pocket_status: "Leave", pocket_application: "PL - FD Approved" }] };
const json = (b: unknown) => Promise.resolve(new Response(JSON.stringify(b), { status: 200, headers: { "Content-Type": "application/json" } }));
afterEach(() => vi.restoreAllMocks());

function mock(routes: Record<string, unknown>) {
  vi.spyOn(globalThis, "fetch").mockImplementation((input) => {
    const url = String(input);
    if (url.endsWith("/auth/me")) return json(ME);
    const hit = Object.keys(routes).find((k) => url.includes(k));
    return hit ? json(routes[hit]) : Promise.resolve(new Response("{}", { status: 404 }));
  });
}

test("API mode lists Pocket HRMS values with their mapping and shows the parallel-run comparison", async () => {
  mock({ "/v1/api-mode/compare": CMP, "/v1/api-mode": STATE });
  render(<MemoryRouter><AuthProvider><ApiModePage /></AuthProvider></MemoryRouter>);
  expect(await screen.findByText("Absent")).toBeInTheDocument();
  expect(screen.getByText(/2 value\(s\) are not mapped yet/)).toBeInTheDocument();
  expect(screen.getByText(/Nothing is mapped automatically/)).toBeInTheDocument();
  await userEvent.click(screen.getByRole("button", { name: "Compare" }));
  expect(await screen.findByText("90%")).toBeInTheDocument();
  expect(screen.getByText("PL - FD Approved", { exact: false })).toBeInTheDocument();
});

test("payroll check shows what to check and says nothing is calculated", async () => {
  mock({ "/v1/payroll/check": { month: "2026-10", days_in_month: 31, head_office_days: 26, field_sales_days: 0, salary_month: "2026-11",
    previous_salary_month: "2026-10", salary_months: ["2026-11", "2026-10"], to_check: 1,
    checks: { ABSENT_GROSS_UNCHANGED: 1 }, check_labels: { ABSENT_GROSS_UNCHANGED: "Absent this month; gross same as the previous salary snapshot" },
    note: "Facts only: no pay is calculated here.",
    employees: [{ code: "E5", name: "Ravi", department: "IT", category: "Head Office", active: true, last_working_date: null, days_recorded: 26,
      attendance: { PRESENT: 24, ABSENT: 2 }, sales_attendance: {}, gross: 40000, net_pay: 36000, total_deductions: 4000, has_payroll: true,
      previous_gross: 40000, gross_change: 0, checks: ["ABSENT_GROSS_UNCHANGED"] }] } });
  render(<MemoryRouter><AuthProvider><PayrollCheckPage /></AuthProvider></MemoryRouter>);
  expect(await screen.findByText("Ravi")).toBeInTheDocument();
  await waitFor(() => expect(screen.getAllByText(/gross same as the previous salary snapshot/).length).toBeGreaterThan(0));
  expect(screen.getByText(/no pay is calculated/)).toBeInTheDocument();
  expect(screen.getByText(/present 24, absent 2/)).toBeInTheDocument();
});

test("re-fetch messages say what happened to the day", () => {
  expect(refetchNote({ status: "SUCCESS", from: "2026-12-05", records: 9 })).toBe("Re-fetched 2026-12-05 from Pocket HRMS (9 records).");
  expect(refetchNote({ status: "BUSY", from: "2026-12-05" })).toMatch(/another Pocket HRMS sync is running/i);
  expect(refetchNote({ status: "FAILED", from: "2026-12-05", error: "timeout" })).toBe("Re-fetching 2026-12-05 from Pocket HRMS failed: timeout.");
  expect(refetchNote(null)).toBe("");
});
