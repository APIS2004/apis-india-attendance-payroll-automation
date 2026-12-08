import { render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, vi } from "vitest";
import { MonthEndUpload, monthLabel, sendingNote } from "./MonthEndUpload";

afterEach(() => vi.restoreAllMocks());

test("month labels and how emails go out", () => {
  expect(monthLabel("2026-11")).toBe("Nov-2026");
  const e = { mode: "live", approval_required: true, auto_send: true, test_recipient: "test@example.com" };
  expect(sendingNote(e)).toMatch(/wait on Approve emails.*test address test@example.com/);
  expect(sendingNote({ ...e, approval_required: false })).toBe("Emails are sent automatically only to the test address test@example.com.");
  expect(sendingNote({ ...e, approval_required: false, test_recipient: null })).toBe("Emails are sent automatically to the real recipients.");
  expect(sendingNote({ ...e, mode: "test" })).toMatch(/outbox/);
});

test("shows the month due and the only upload left", async () => {
  vi.spyOn(globalThis, "fetch").mockResolvedValue(new Response(JSON.stringify({
    api_mode: true, due: "2026-11", months: {},
    email: { mode: "live", approval_required: true, auto_send: true, test_recipient: "test@example.com" },
  }), { status: 200, headers: { "Content-Type": "application/json" } }));
  render(<MemoryRouter><MonthEndUpload /></MemoryRouter>);
  expect(await screen.findByText("Permission Report for Nov-2026")).toBeInTheDocument();
  expect(screen.getByText("Not uploaded")).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Upload and run the month-end" })).toBeDisabled();
});
