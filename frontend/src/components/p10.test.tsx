import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { FilterGrid, Notice } from "./ui";

test("filters fold behind one button that says how many are active", async () => {
  render(<FilterGrid active={2}><label>HOD <select aria-label="HOD"><option>All</option></select></label></FilterGrid>);
  const toggle = screen.getByRole("button", { name: /Filters \(2 active\)/ });
  expect(toggle).toHaveAttribute("aria-expanded", "false");
  await userEvent.click(toggle);
  expect(toggle).toHaveAttribute("aria-expanded", "true");
  expect(screen.getByLabelText("HOD")).toBeInTheDocument();
});

test("a notice keeps mixed text and emphasis together in one body (no column split)", () => {
  render(<Notice>Payroll processing is <strong>not active</strong>. Nothing is calculated.</Notice>);
  const body = screen.getByRole("status").firstElementChild!;
  expect(body).toHaveClass("notice-body");
  expect(body).toHaveTextContent("Payroll processing is not active. Nothing is calculated.");
});
