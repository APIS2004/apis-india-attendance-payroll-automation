import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { afterEach, vi } from "vitest";
import { FeedbackProvider } from "../../components/feedback";
import { Workforce360ChecksPage } from "./ChecksPage";
import { Workforce360ImportPage } from "./ImportPage";
import { Workforce360OverviewPage } from "./OverviewPage";
import { Workforce360WorkersPage } from "./WorkersPage";

let perms = ["VIEW_INSIGHTS", "UPLOAD_AND_SEND"];
vi.mock("../../auth/AuthContext", () => ({ useAuth: () => ({ hasPermission: (p: string) => perms.includes(p) }) }));

const MONTHS = [{ month: "2026-11", rows: 3, days: 2, from: "2026-11-01", to: "2026-11-02" }];
const OVERVIEW = {
  month: "2026-11", months: MONTHS,
  filters: { department: null, employment: null, departments: ["Filling", "Wed"],
    employment_types: [{ value: "ON_ROLL", text: "On-roll (in Pocket HRMS)" }] },
  kpis: { people: 2, on_roll: 1, not_in_pocket: 1, no_id_rows: 1, worker_days: 3, days: 2, avg_people_per_day: 1.5,
    shift_hours: 25.5, extra_hours: 5.5, total_hours: 31, avg_extra_per_day: 1.83, flagged_rows: 1, departments: 2 },
  by_department: [
    { department: "Filling", confirmed: true, people: 1, on_roll: 1, not_in_pocket: 0, worker_days: 2, extra_hours: 3.5, shift_hours: 17 },
    { department: "Wed", confirmed: false, people: 1, on_roll: 0, not_in_pocket: 1, worker_days: 1, extra_hours: 2, shift_hours: 8.5 },
  ],
  by_day: [{ date: "2026-11-01", people: 2, worker_days: 2, extra_hours: 3.5 }, { date: "2026-11-02", people: 1, worker_days: 1, extra_hours: 2 }],
  by_designation: [{ designation: "Worker", worker_days: 3 }],
  extra_bands: [{ band: "Up to 1 h", worker_days: 0 }, { band: "1 to 2 h", worker_days: 3 }],
  top_extra: [{ workforce_id: "WF-000001", source_id: "TK12", name: "Test Person A", department: "Filling", employment: "ON_ROLL", days: 2, extra_hours: 3.5 }],
  shift_patterns: [{ shift: "08:00 to 18:00", worker_days: 3 }], remarks: [{ remark: "Sunday", rows: 1 }],
  freshness: { imported_at: "2026-12-09T09:00:00Z", imported_by: "hr1", file_name: "x.xlsx", period_from: "2026-11-01", period_to: "2026-11-02" },
  alerts: [{ kind: "warn", text: "1 rows have data checks to review", to: "/workforce360/checks" }],
  decisions_open: 1,
};
const DECISIONS = [{ id: "D01", area: "Workforce", need: "Contract worker register", blocks: "Employment type", status: "OPEN" }];
const WORKERS = { rows: [{ workforce_id: "WF-000001", source_id: "TK12", name: "Test Person A", employment: "ON_ROLL",
  pocket_code: "TK00012", pocket_status: "Active", department: "Filling", designation: "Worker", first_seen: "2026-11-01",
  last_seen: "2026-11-02", status: "ACTIVE", days: 2, extra_hours: 3.5 }], employment_types: [] };
const CHECKS = { month: "2026-11", months: MONTHS, rows: 3, labels_unconfirmed: 1, labels_total: 2, workers_not_in_pocket: 1,
  flags: [{ flag: "NO_ID", text: "No employee number", rows: 1, people: 1, info: false },
    { flag: "NAME_MANY_IDS", text: "One name with different employee numbers", rows: 0, people: 0, info: true }] };
const LABELS = [{ kind: "DEPARTMENT", raw: "WED", label: "Wed", confirmed: false, rows: 1, updated_by: null, updated_at: null }];
const PREVIEW = { file_name: "sheet.xlsx", rows: 3, skipped: [], skipped_count: 0, period_from: "2026-11-01", period_to: "2026-11-02",
  days: 2, people: 2, on_roll: 1, not_in_pocket: 1, new_workers: 2, no_id_rows: 1, flagged_rows: 1,
  flags: [{ flag: "NO_ID", text: "No employee number", rows: 1, info: false }], columns: {}, already_imported: false,
  loaded_rows_on_these_dates: 3, sample: [] };

function mock() {
  const calls: { url: string; method: string }[] = [];
  vi.spyOn(globalThis, "fetch").mockImplementation(((input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    const method = init?.method ?? "GET";
    calls.push({ url, method });
    const body = url.includes("/import/preview") ? PREVIEW
      : url.includes("/workforce360/import") && method === "POST" ? { batch_id: 1, rows: 3, replaced: 3, workers: 2, flagged_rows: 1, period_from: "2026-11-01", period_to: "2026-11-02" }
      : url.includes("/workforce360/imports") ? [] : url.includes("/workforce360/overview") ? OVERVIEW
      : url.includes("/workforce360/decisions") ? DECISIONS : url.includes("/workforce360/workers") ? WORKERS
      : url.includes("/workforce360/checks") ? CHECKS : url.includes("/workforce360/labels") ? LABELS : null;
    return Promise.resolve(new Response(JSON.stringify(body ?? {}), { status: body ? 200 : 404, headers: { "Content-Type": "application/json" } }));
  }) as typeof fetch);
  return calls;
}

const wrap = (ui: React.ReactNode, path = "/") => render(<FeedbackProvider><MemoryRouter initialEntries={[path]}>{ui}</MemoryRouter></FeedbackProvider>);

afterEach(() => { vi.restoreAllMocks(); perms = ["VIEW_INSIGHTS", "UPLOAD_AND_SEND"]; });

test("overview shows the key numbers, the unconfirmed department and the open business inputs", async () => {
  mock();
  wrap(<Workforce360OverviewPage />);
  expect(await screen.findByRole("heading", { level: 1, name: "Workforce overview" })).toBeInTheDocument();
  expect(screen.getByText("People in the sheet").parentElement).toHaveTextContent("2");
  expect(screen.getByText("Not in Pocket HRMS").parentElement).toHaveTextContent("1");
  expect(screen.getByText("1 rows have data checks to review", { exact: false })).toBeInTheDocument();
  expect(await screen.findByText("Contract worker register")).toBeInTheDocument();
  expect(screen.getByText("Test Person A")).toBeInTheDocument();
});

test("workforce master lists people with their Pocket HRMS code", async () => {
  mock();
  wrap(<Workforce360WorkersPage />, "/workforce360/workers");
  const link = await screen.findByRole("link", { name: "WF-000001" });
  expect(link).toHaveAttribute("href", "/workforce360/workers?id=WF-000001");
  expect(screen.getByText("TK00012 · Active")).toBeInTheDocument();
});

test("checks page links to the rows and hides label editing without the settings permission", async () => {
  mock();
  wrap(<Workforce360ChecksPage />, "/workforce360/checks");
  const table = await screen.findByText("No employee number");
  expect(within(table.closest("tr") as HTMLElement).getByRole("link", { name: "1" }))
    .toHaveAttribute("href", "/workforce360/register?month=2026-11&flag=NO_ID");
  expect(await screen.findByText("WED")).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Confirm" })).not.toBeInTheDocument();
});

test("import previews first and needs the replace box when the dates are already loaded", async () => {
  const calls = mock();
  wrap(<Workforce360ImportPage />, "/workforce360/import");
  const file = new File(["x"], "sheet.xlsx");
  await userEvent.upload(screen.getByLabelText("Working-hours sheet"), file);
  const go = await screen.findByRole("button", { name: "Import 3 rows" });
  expect(go).toBeDisabled();
  await userEvent.click(screen.getByRole("checkbox"));
  expect(go).toBeEnabled();
  await userEvent.click(go);
  expect(await screen.findByText(/Imported 3 rows/)).toBeInTheDocument();
  expect(calls.filter((c) => c.method === "POST").map((c) => c.url.replace(/^.*\/v1/, ""))).toEqual(["/workforce360/import/preview", "/workforce360/import"]);
});
