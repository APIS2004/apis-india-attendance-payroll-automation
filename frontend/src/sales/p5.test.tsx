import type { ReactElement } from "react";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { vi } from "vitest";
import { FeedbackProvider } from "../components/feedback";
import { PocketMatchCard, SalesUpload } from "./pages";
import type { SalesPocketMatch } from "./types";

const PM: SalesPocketMatch = {
  available: true, matched: 2, unmatched: 1, counts: { MATCHED: 2, NOT_IN_POCKET: 1, NAME_DIFFERS: 1 },
  exceptions: [
    { code: "SL00009", reason: "NOT_IN_POCKET", explanation: "Employee code not found in Pocket HRMS", bizom_name: "Zed Unknown",
      pocket_name: null, pocket_status: null, pocket_category: null },
    { code: "SL00002", reason: "NAME_DIFFERS", explanation: "Name in Bizom differs from Pocket HRMS", bizom_name: "Bina Late",
      pocket_name: "Bina Lathe", pocket_status: "Live", pocket_category: "Sales" },
  ],
};

const wrap = (ui: ReactElement) => render(<FeedbackProvider><MemoryRouter>{ui}</MemoryRouter></FeedbackProvider>);

test("Pocket HRMS match lists every exception with its reason and a CSV export", () => {
  wrap(<PocketMatchCard date="2026-11-18" pm={PM} />);
  expect(screen.getByText(/2 matched · 1 not matched/)).toBeInTheDocument();
  const table = screen.getByRole("table");
  expect(within(table).getByText("Not in Pocket HRMS")).toBeInTheDocument();
  expect(within(table).getByText("Bina Lathe")).toBeInTheDocument();
  expect(screen.getByRole("link", { name: "CSV" })).toHaveAttribute("href", expect.stringContaining("/v1/sales/days/2026-11-18/pocket-exceptions?format=csv"));
  expect(document.body.textContent?.toLowerCase()).not.toContain("fraud");
});

test("Pocket HRMS match explains when matching was skipped", () => {
  wrap(<PocketMatchCard date="2026-11-18" pm={{ available: false, note: "Pocket HRMS is not synchronised yet - matching skipped.", counts: {}, exceptions: [] }} />);
  expect(screen.getByText(/not synchronised yet/)).toBeInTheDocument();
  expect(screen.queryByRole("link", { name: "CSV" })).not.toBeInTheDocument();
});

test("upload warns that a day with fewer than three reports is saved as incomplete", async () => {
  vi.spyOn(globalThis, "fetch").mockResolvedValue(new Response("[]", { status: 200, headers: { "Content-Type": "application/json" } }));
  wrap(<SalesUpload />);
  expect(screen.getAllByText(/required/)).toHaveLength(3);                                  // every box says it is required
  const inputs = document.querySelectorAll<HTMLInputElement>('input[type="file"]');
  await userEvent.upload(inputs[0], new File(["a"], "Attendancereport.csv", { type: "text/csv" }));
  expect(screen.getByText(/Missing 4218, 6472: the day will be saved as incomplete/)).toBeInTheDocument();
  await userEvent.upload(inputs[1], new File(["e"], "EOD.csv", { type: "text/csv" }));
  await userEvent.upload(inputs[2], new File(["c"], "Calls.csv", { type: "text/csv" }));
  expect(screen.queryByText(/saved as incomplete/)).not.toBeInTheDocument();
  vi.restoreAllMocks();
});
