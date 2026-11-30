import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { afterEach, vi } from "vitest";
import { PermissionEntryCard } from "./PermissionEntryCard";

const json = (b: unknown, status = 200) => new Response(JSON.stringify(b), { status, headers: { "Content-Type": "application/json" } });
afterEach(() => vi.restoreAllMocks());

test("HR types a day's permissions, marks the day complete and is sent to approve the waiting emails", async () => {
  const spy = vi.spyOn(globalThis, "fetch").mockImplementation(((_u: RequestInfo | URL, init?: RequestInit) => {
    if (init?.method === "PUT") return Promise.resolve(json({ entries: 1, complete: true, emails_waiting: 4,
      note: "Saved and applied: the day was recounted with these permissions. 4 email(s) are waiting on Approve emails." }));
    return Promise.resolve(json({ date: "2026-11-29", entries: [], complete: false, day_uploaded: true, permission_file: null }));
  }) as typeof fetch);
  render(<MemoryRouter><PermissionEntryCard canEdit /></MemoryRouter>);

  expect(await screen.findByText(/Attendance is in for this day/)).toBeInTheDocument();
  await userEvent.click(screen.getByRole("button", { name: "Add a permission" }));
  await userEvent.type(screen.getByLabelText("Employee code, row 1"), "ho0034");
  await userEvent.type(screen.getByLabelText("From, row 1"), "09:30");
  await userEvent.type(screen.getByLabelText("To, row 1"), "11:00");
  await userEvent.click(screen.getByRole("checkbox", { name: /All permissions of .* are entered/ }));
  await userEvent.click(screen.getByRole("button", { name: "Save permissions" }));

  expect(await screen.findByText(/recounted with these permissions/)).toBeInTheDocument();
  expect(screen.getByRole("link", { name: /Review and approve 4 email/ })).toBeInTheDocument();
  const put = spy.mock.calls.find(([, i]) => i?.method === "PUT")!;
  expect(String(put[0])).toMatch(/\/api\/v1\/days\/\d{4}-\d{2}-\d{2}\/permissions$/);
  expect(JSON.parse(String(put[1]!.body))).toEqual({
    entries: [{ employee_code: "HO0034", start: "09:30", end: "11:00", status: "APPROVED" }], complete: true });
});
