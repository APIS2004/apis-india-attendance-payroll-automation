import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { afterEach, vi } from "vitest";
import { AnalyticsPage } from "./AnalyticsPage";

const day = (date: string, pct: number, absent = 2) => ({ date, attendance_pct: pct, employees: 40, tracked: 38, absent, missing_punch: 1, leave: 1, late: 2, left_early: 0, avg_in_time: "09:32" });
const HO = {
  source: "Module 1 day summaries", scope: "ALL", from: "2026-11-02", to: "2026-11-06",
  days: [day("2026-11-02", 86), day("2026-11-03", 90), day("2026-11-04", 88, 1), day("2026-11-05", 91), day("2026-11-06", 84, 4)],
  summary: { attendance_pct: { current: 87.8, previous: 85.0, change: 2.8 }, absent: { current: 2.2, previous: 3.0, change: -0.8 },
    late: { current: 2, previous: 1, change: 1 }, missing_punch: { current: 1, previous: 1, change: 0 } },
  previous_period: { from: "2026-10-28", to: "2026-11-01", days: 5 }, best_day: day("2026-11-05", 91), worst_day: day("2026-11-06", 84),
  weekday: [{ weekday: "Mon", average: 86, days: 1 }, { weekday: "Fri", average: 84, days: 1 }],
  heatmap: { groups: ["Kiran Synth"], dates: ["2026-11-02", "2026-11-03"], values: [[80, 95]], averages: [87.5] },
  forecast: { available: true, reason: null, method: "Same-weekday average of the last 8 weeks, with an 80% range. A projection from history, not a target.",
    points: [{ date: "2026-11-09", value: 86.5, low: 82, high: 91, n: 6 }], backtest: { mae: 3.2, days: 16 } },
};
const SCOPES = [{ value: "ALL", label: "Whole company", kind: "company" }, { value: "HOD:Kiran Synth", label: "Kiran Synth", kind: "hod" }];
const ok = (b: unknown) => new Response(JSON.stringify(b), { status: 200, headers: { "Content-Type": "application/json" } });
function mock(map: Record<string, unknown>) {
  return vi.spyOn(globalThis, "fetch").mockImplementation(((input: RequestInfo | URL) => {
    const u = String(input); const k = Object.keys(map).find((x) => u.includes(x));
    return Promise.resolve(k ? ok(map[k]) : new Response("{}", { status: 404 }));
  }) as typeof fetch);
}
afterEach(() => vi.restoreAllMocks());

test("head office analytics: tiles with change, labelled projection, keyboard tooltip, table view and scope", async () => {
  const spy = mock({ "/v1/analytics/scopes": SCOPES, "/v1/analytics/attendance": HO, "/v1/command-centre/attendance": { total: 1, rows: [], source: "x" } });
  render(<MemoryRouter><AnalyticsPage /></MemoryRouter>);
  expect(await screen.findByText("87.8%")).toBeInTheDocument();
  expect(screen.getByText(/\+2\.8 pts vs previous period/)).toBeInTheDocument();
  expect(screen.getByText(/-0\.8 vs previous period/).closest(".delta")).toHaveClass("good");      // fewer absent = better
  expect(screen.getByText("Next working day (projection)")).toBeInTheDocument();
  expect(screen.getByText(/Backtest on the last 16 days: on average 3.2 points off/)).toBeInTheDocument();
  const chart = screen.getByRole("img", { name: /Attendance %, 5 days, projection 1 days/ });
  chart.focus();
  await userEvent.keyboard("{ArrowLeft}");
  expect(screen.getByRole("status")).toHaveTextContent("84%");
  await userEvent.keyboard("{ArrowRight}");
  expect(screen.getByRole("status")).toHaveTextContent(/86.5%.*projection.*80% range 82–91%/);
  const frame = screen.getByRole("region", { name: "Attendance % by day" });
  await userEvent.click(within(frame).getByRole("button", { name: "Table" }));
  expect(within(frame).getByRole("table")).toHaveTextContent("09:32");
  await userEvent.selectOptions(screen.getByLabelText("Scope"), "HOD:Kiran Synth");
  expect(spy.mock.calls.some(([u]) => String(u).includes("scope=HOD%3AKiran%20Synth"))).toBe(true);
});

test("heatmap cells open the people behind them", async () => {
  mock({ "/v1/analytics/scopes": SCOPES, "/v1/analytics/attendance": HO, "/v1/command-centre/attendance": { total: 0, rows: [], source: "Module 1" } });
  render(<MemoryRouter><AnalyticsPage /></MemoryRouter>);
  const cell = await screen.findByRole("gridcell", { name: /Kiran Synth, .*02 Nov.*: 80%/ });
  await userEvent.click(cell);
  expect(await screen.findByRole("dialog", { name: /Kiran Synth: absent on/ })).toBeInTheDocument();
});

test("a withheld projection says why and invents nothing", async () => {
  mock({ "/v1/analytics/scopes": SCOPES, "/v1/analytics/attendance": { ...HO, forecast: { available: false, reason: "Needs at least 3 processed days per weekday in the last 8 weeks.", method: "x", points: [] } } });
  render(<MemoryRouter><AnalyticsPage /></MemoryRouter>);
  expect(await screen.findByText(/Projection not shown: Needs at least 3 processed days/)).toBeInTheDocument();
  expect(screen.queryByText("Next working day (projection)")).not.toBeInTheDocument();
});

test("workforce tab shows joiners, leavers and coverage from Pocket HRMS", async () => {
  mock({ "/v1/analytics/scopes": SCOPES, "/v1/analytics/workforce": { available: true, source: "Pocket HRMS employee master", active: 37, total: 41,
    joining_date_coverage: 95.1, by_category: [{ name: "Plant", count: 20 }],
    months: [{ month: "2026-10", joiners: 2, leavers: 1, headcount: 38 }, { month: "2026-11", joiners: 0, leavers: 1, headcount: 37 }] } });
  render(<MemoryRouter><AnalyticsPage /></MemoryRouter>);
  await userEvent.click(await screen.findByRole("tab", { name: "Workforce" }));
  expect(await screen.findByText("95.1%")).toBeInTheDocument();
  expect(screen.getByText("Joiners in the period").parentElement).toHaveTextContent("2");
  expect(screen.getByText("Leavers in the period").parentElement).toHaveTextContent("2");
});
