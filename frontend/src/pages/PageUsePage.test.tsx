import { render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, vi } from "vitest";
import { Layout } from "../components/Layout";
import { PageUsePage } from "./PageUsePage";

vi.mock("../auth/AuthContext", () => ({
  useAuth: () => ({
    me: { user_id: 1, username: "boss", display_name: "Boss", roles: ["ADMIN"], permissions: ["ADMIN_USERS"], departments: [],
      environment: "testing", app_name: "HR", idle_timeout_minutes: 30, auth_mode: "local",
      navigation: [{ section: "Overview", title: "Command Centre", slug: "command-centre", implemented: true, phase: null },
                   { section: "Administration", title: "Page use", slug: "page-use", implemented: true, phase: null }] },
    logout: vi.fn(),
  }),
}));

const ok = (body: unknown) => new Response(JSON.stringify(body), { status: 200, headers: { "Content-Type": "application/json" } });
afterEach(() => vi.restoreAllMocks());

const USAGE = {
  from: "2026-11-01", to: "2026-11-30", days: 30, active_days: 20, total: 16, top_n: 8, page_count: 40,
  pages: [
    { slug: "upload", title: "Upload", section: "Attendance Automation", rank: 1, views: 12, by_role: { HR: 10, ADMIN: 2 },
      per_active_day: 0.6, share: 75, cumulative_share: 75, top: true, last_day: "2026-11-30" },
    { slug: "mail", title: "Approve emails", section: "Attendance Automation", rank: 2, views: 4, by_role: { HR: 4 },
      per_active_day: 0.2, share: 25, cumulative_share: 100, top: true, last_day: "2026-11-29" },
  ],
  never_opened: [{ slug: "analytics", title: "Analytics & forecast", section: "Reports" }],
};

test("the shell reports the opened page by slug only, and a failed count does not affect the page", async () => {
  const spy = vi.spyOn(globalThis, "fetch").mockImplementation(((input: RequestInfo | URL) =>
    Promise.resolve(String(input).includes("/usage/page-view") ? new Response("{}", { status: 500 }) : ok(USAGE))) as typeof fetch);
  render(
    <MemoryRouter initialEntries={["/page-use"]}>
      <Routes><Route element={<Layout />}><Route path="page-use" element={<PageUsePage />} /></Route></Routes>
    </MemoryRouter>,
  );
  await screen.findByRole("heading", { name: "Page use" });
  await waitFor(() => expect(spy.mock.calls.some(([u]) => String(u).endsWith("/api/v1/usage/page-view"))).toBe(true));
  const [, init] = spy.mock.calls.find(([u]) => String(u).endsWith("/usage/page-view"))!;
  expect(init?.method).toBe("POST");
  expect(JSON.parse(String(init?.body))).toEqual({ slug: "page-use" });
  expect(await screen.findByText("Approve emails")).toBeInTheDocument();
});

test("Page use lists pages most used first with share and role split", async () => {
  vi.spyOn(globalThis, "fetch").mockResolvedValue(ok(USAGE));
  render(<MemoryRouter><PageUsePage /></MemoryRouter>);
  expect(await screen.findByText("HR 10 · Admin 2")).toBeInTheDocument();
  expect(screen.getAllByText("top 8")).toHaveLength(2);
  expect(screen.getByText(/Analytics & forecast \(Reports\)/)).toBeInTheDocument();
});
