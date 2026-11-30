import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes, useLocation } from "react-router-dom";
import { afterEach, beforeEach, vi } from "vitest";
import type { NavPage } from "../api/types";
import { Layout } from "./Layout";

const A = "Attendance Automation";
const pg = (slug: string, title: string, extra: Partial<NavPage> = {}): NavPage =>
  ({ section: A, title, slug, implemented: true, phase: null, ...extra });
const ho = (entry: string, entry_title: string, extra: Partial<NavPage> = {}) => ({ entry, entry_title, side: "HO" as const, side_label: "HO/Plant", ...extra });
const fs = (entry: string, entry_title: string, extra: Partial<NavPage> = {}) => ({ entry, entry_title, side: "FS" as const, side_label: "Sales", ...extra });

// the shape api/navigation.py sends for the merged module (nine entries)
const NAV: NavPage[] = [
  pg("command-centre", "Command Centre", { section: "Overview" }),
  pg("home", "Daily overview", ho("att-overview", "Daily overview")),
  pg("sales", "Field Sales overview", { path: "/sales", ...fs("att-overview", "Daily overview") }),
  pg("upload", "Upload", ho("att-upload", "Data upload", { side_label: "Pocket HRMS" })),
  pg("sales-upload", "Upload centre", { path: "/sales/upload", ...fs("att-upload", "Data upload", { side_label: "Bizom" }) }),
  pg("insights", "Insights", ho("att-insights", "Insights")),
  pg("sales-day", "Day insights", { path: "/sales/day", ...fs("att-insights", "Insights") }),
  pg("mail", "Approve emails", ho("att-mail", "Approve emails")),
  pg("sales-mail", "Approve emails (Field Sales)", { path: "/sales/mail", ...fs("att-mail", "Approve emails") }),
  pg("api-mode", "API mode (Pocket HRMS)"),
  pg("sales-cases", "Needs checking", { path: "/sales/cases", ...fs("att-review", "Review", { tab: "Needs checking" }) }),
  pg("sales-calibration", "Calibration review", { path: "/sales/calibration", ...fs("att-review", "Review", { tab: "Calibration review" }) }),
  pg("sales-photos", "Selfie checks", { path: "/sales/photos", ...fs("att-review", "Review", { tab: "Selfie checks" }) }),
  pg("sales-map", "Day map", { path: "/sales/map", hidden: true, side: "FS" }),
  pg("reports", "Attendance report", { section: "Reports", ...ho("rep-attendance", "Attendance report") }),
  pg("sales-report", "Sales attendance report", { section: "Reports", path: "/sales/report", ...fs("rep-attendance", "Attendance report") }),
];

vi.mock("../auth/AuthContext", () => ({
  useAuth: () => ({
    me: { user_id: 1, username: "hr", display_name: "HR One", roles: ["HR"], permissions: ["VIEW_INSIGHTS"], departments: [],
      environment: "production", app_name: "HR", idle_timeout_minutes: 30, auth_mode: "local", navigation: NAV },
    logout: vi.fn(),
  }),
}));

function Where() {
  const loc = useLocation();
  return <p data-testid="where">{loc.pathname}{loc.search}</p>;
}

function renderAt(path: string) {
  return render(
    <MemoryRouter initialEntries={[path]}>
      <Routes><Route element={<Layout />}><Route path="*" element={<Where />} /></Route></Routes>
    </MemoryRouter>,
  );
}

beforeEach(() => {
  localStorage.clear();
  vi.spyOn(globalThis, "fetch").mockResolvedValue(new Response(null, { status: 204 }));
});
afterEach(() => vi.restoreAllMocks());

test("HO/Plant and Sales share one menu entry per job; old URLs still open their page", () => {
  renderAt("/insights?date=2026-11-13");
  const nav = screen.getByRole("complementary", { name: "Main navigation" });
  const names = within(nav).getAllByRole("link").map((a) => a.textContent);
  expect(names).toEqual(expect.arrayContaining(["Daily overview", "Data upload", "Insights", "Approve emails",
    "API mode (Pocket HRMS)", "Review", "Attendance report"]));
  for (const gone of ["Upload", "Upload centre", "Day insights", "Needs checking", "Selfie checks", "Day map", "Sales attendance report"]) {
    expect(names).not.toContain(gone);
  }
  expect(within(nav).getByRole("link", { name: "Insights" })).toHaveAttribute("aria-current", "page");
  expect(screen.getByTestId("where")).toHaveTextContent("/insights?date=2026-11-13");
});

test("the switch names each side as the user knows it and remembers the choice for the whole menu", async () => {
  renderAt("/mail?date=2026-11-13");
  const sw = screen.getByRole("navigation", { name: "Approve emails: choose HO/Plant or Sales" });
  expect(within(sw).getByRole("link", { name: "HO/Plant" })).toHaveAttribute("aria-current", "page");
  expect(within(sw).getByRole("link", { name: "Sales" })).toHaveAttribute("href", "/sales/mail");
  await userEvent.click(within(sw).getByRole("link", { name: "Sales" }));
  expect(screen.getByTestId("where")).toHaveTextContent("/sales/mail");
  const nav = screen.getByRole("complementary", { name: "Main navigation" });
  expect(within(nav).getByRole("link", { name: "Data upload" })).toHaveAttribute("href", "/sales/upload");
  expect(within(nav).getByRole("link", { name: "Attendance report" })).toHaveAttribute("href", "/sales/report");
  expect(localStorage.getItem("apis.side")).toBe("FS");
});

test("Data upload switches by data source: Pocket HRMS or Bizom", () => {
  renderAt("/upload");
  const sw = screen.getByRole("navigation", { name: "Data upload: choose Pocket HRMS or Bizom" });
  expect(within(sw).getByRole("link", { name: "Pocket HRMS" })).toHaveAttribute("aria-current", "page");
  expect(within(sw).getByRole("link", { name: "Bizom" })).toHaveAttribute("href", "/sales/upload");
  expect(screen.getByRole("navigation", { name: "Breadcrumb" })).toHaveTextContent("Data uploadPocket HRMS");
});

test("Review holds the three checks as tabs; single pages get no frame", () => {
  const { unmount } = renderAt("/sales/calibration");
  expect(screen.getByText("Sales only")).toBeInTheDocument();
  const tabs = screen.getByRole("navigation", { name: "Review views" });
  expect(within(tabs).getAllByRole("link").map((a) => a.textContent)).toEqual(["Needs checking", "Calibration review", "Selfie checks"]);
  expect(within(tabs).getByRole("link", { name: "Calibration review" })).toHaveAttribute("aria-current", "page");
  unmount();
  renderAt("/api-mode");
  expect(screen.queryByText("Sales only")).not.toBeInTheDocument();
  expect(screen.queryByRole("navigation", { name: /choose/ })).not.toBeInTheDocument();
});
