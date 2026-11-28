import { render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, vi } from "vitest";
import { ExpensesPage, PayrollSalaryPage, TimesheetsPage } from "./PocketReportsPages";

const respond = (body: unknown) => vi.spyOn(globalThis, "fetch").mockResolvedValue(
  new Response(JSON.stringify(body), { status: 200, headers: { "Content-Type": "application/json" } }));
afterEach(() => vi.restoreAllMocks());

test("latest salary shows Pocket HRMS figures with totals and the no-calculation notice", async () => {
  respond({ month: "2026-11", months: ["2026-11"], with_payroll: 1, without_payroll: 1, active_employees: 2,
    totals: { net_pay: 54200, gross: 65000, total_deductions: 10800 },
    by_department: [{ department: "Finance", employees: 1, net_pay: 54200, gross: 65000, total_deductions: 10800 }],
    employees: [{ code: "HO0001", name: "Asha", department: "Finance", category: "Staff", net_pay: 54200, gross: 65000, total_deductions: 10800,
      has_payroll: true, fetched_at: "2026-11-28T10:00:00Z", fetched_by: "admin" },
    { code: "HO0002", name: "Ravi", department: "Finance", category: "Staff", net_pay: null, gross: null, total_deductions: null,
      has_payroll: false, fetched_at: "2026-11-28T10:00:00Z", fetched_by: "admin" }],
    source: "Pocket HRMS Get Latest Salary" });
  render(<MemoryRouter><PayrollSalaryPage /></MemoryRouter>);
  expect(await screen.findByText("Asha")).toBeInTheDocument();
  expect(screen.getAllByText(/65,000/).length).toBeGreaterThan(0);
  expect(screen.getByText("no payroll yet")).toBeInTheDocument();
  expect(screen.getByText(/does not calculate pay/)).toBeInTheDocument();
  expect(screen.getByText(/1 employee\(s\) have no processed payroll/)).toBeInTheDocument();
});

test("timesheets show Pocket HRMS's own columns and hours by project", async () => {
  respond({ columns: ["employeeCode", "projectName", "hoursTime"], rows: [{ employeeCode: "HO0001", projectName: "Payroll Revamp", hoursTime: "08:30" }],
    total: 1, truncated: false, from: "2026-11-22", to: "2026-11-28", hours_by_project: [{ project: "Payroll Revamp", hours: 8.5 }] });
  render(<MemoryRouter><TimesheetsPage /></MemoryRouter>);
  expect(await screen.findByText("8.50")).toBeInTheDocument();
  expect(screen.getByRole("columnheader", { name: /hoursTime/ })).toBeInTheDocument();
});

test("expense claims render whatever columns the report has", async () => {
  respond({ columns: ["Employee Code", "Amount", "Status"], rows: [{ "Employee Code": "HO0001", Amount: 450, Status: "Pending" }],
    total: 1, truncated: false, from: "2026-10-29", to: "2026-11-28" });
  render(<MemoryRouter><ExpensesPage /></MemoryRouter>);
  expect(await screen.findByText("450")).toBeInTheDocument();
  expect(screen.getByText("Pending", { selector: "td" })).toBeInTheDocument();
});
