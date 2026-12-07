import type { ReactElement } from "react";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { vi } from "vitest";
import { FeedbackProvider } from "../components/feedback";
import { SalesUpload } from "./pages";

const wrap = (ui: ReactElement) => render(<FeedbackProvider><MemoryRouter>{ui}</MemoryRouter></FeedbackProvider>);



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
