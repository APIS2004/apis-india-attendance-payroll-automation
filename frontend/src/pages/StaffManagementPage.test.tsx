import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { vi } from "vitest";
import { App } from "../App";
import { AuthProvider } from "../auth/AuthContext";
import { FeedbackProvider } from "../components/feedback";
import type { Me, StaffAttendanceOverviewResponse, StaffDashboardResponse, StaffEmployeeProfile } from "../api/types";

const ME: Me = {
  user_id: 1,
  username: "hr.admin",
  display_name: "HR Admin",
  roles: ["ADMIN"],
  permissions: ["VIEW_INSIGHTS", "UPLOAD_AND_SEND", "MANAGE_SETTINGS", "MANAGE_EMPLOYEES", "ADMIN_USERS"],
  departments: [],
  navigation: [
    { section: "Setup", title: "Staff & Employee Management", slug: "staff-management", implemented: true, phase: null },
  ],
  environment: "testing",
  app_name: "APIS HR Internal Portal",
  idle_timeout_minutes: 30,
  auth_mode: "local",
};

const DASH: StaffDashboardResponse = {
  kpis: {
    total_employees: 3,
    active_employees: 2,
    inactive_employees: 1,
    by_status: [{ name: "Live", count: 2 }, { name: "Resignation", count: 1 }],
    by_department: [{ name: "IT", total: 2, active: 1, inactive: 1 }, { name: "Sales", total: 1, active: 1, inactive: 0 }],
    by_location: [{ name: "HO Delhi", total: 3, active: 2, inactive: 1 }],
    by_hod: [{ name: "Amit Anand", total: 2, active: 2, inactive: 0 }],
    by_designation: [{ name: "Engineer", total: 2, active: 2, inactive: 0 }],
  },
  facets: {
    departments: ["IT", "Sales"],
    designations: ["Engineer"],
    hods: ["Amit Anand"],
    locations: ["HO Delhi"],
    categories: ["Head Office"],
    statuses: ["Live", "Resignation"],
  },
  employees: [
    {
      code: "E001",
      name: "Asha Verma",
      department: "IT",
      designation: "Engineer",
      grade: "M2",
      category: "Head Office",
      company: "APIS INDIA LTD",
      branch: null,
      location: "HO Delhi",
      city: "New Delhi",
      state: "Delhi",
      cost_centre: "IT",
      hod_name: "Amit Anand",
      reporting_manager: null,
      emp_status: "Live",
      is_active: true,
      date_of_joining: "2024-01-10",
      last_working_date: null,
      synced_at: "2026-11-28T07:00:00Z",
    },
  ],
  pagination: { page: 1, page_size: 50, total: 1, total_pages: 1 },
  sync: {
    token_configured: true,
    last_employee_sync_at: "2026-11-28T07:00:00Z",
    last_attendance_sync_at: "2026-11-28T07:01:00Z",
    recent_runs: [],
  },
};

const PROFILE: StaffEmployeeProfile = {
  employee_info: { code: "E001", name: "Asha Verma", first_name: "Asha", middle_name: null, last_name: "Verma" },
  employment_info: {
    emp_status: "Live",
    is_active: true,
    date_of_joining: "2024-01-10",
    confirmation_date: "2024-07-10",
    resignation_date: null,
    last_working_date: null,
    grade: "M2",
    category: "Head Office",
    work_email: "asha@apisindia.com",
    synced_at: "2026-11-28T07:00:00Z",
  },
  organizational_info: {
    company: "APIS INDIA LTD",
    department: "IT",
    designation: "Engineer",
    branch: null,
    location: "HO Delhi",
    city: "New Delhi",
    state: "Delhi",
    cost_centre: "IT",
  },
  reporting_structure: { hod_name: "Amit Anand", reporting_manager: null, reporting_manager_source: null },
  attendance_overview: {
    from_date: "2026-11-15",
    to_date: "2026-11-28",
    summary: { days_recorded: 1, punched_days: 1, single_punch_days: 0, no_punch_days: 0, missing_days: 0 },
    missing_dates: [],
    records: [
      {
        employee_code: "E001",
        employee_name: "Asha Verma",
        department: "IT",
        designation: "Engineer",
        grade: "M2",
        location: "HO Delhi",
        hod_name: "Amit Anand",
        attendance_date: "2026-11-26",
        in_time: "09:30",
        out_time: "18:30",
        in_raw: "09:30",
        out_raw: "18:30",
        early_time: null,
        late_time: null,
        total_working_hrs: "09:00",
        ot_hours: null,
        normal_working_hours: "08:00",
        normal_working_hours_woho: null,
        punch_state: "PUNCHED",
        is_matched: true,
        hr_status: null,
        synced_at: "2026-11-28T07:01:00Z",
      },
    ],
  },
};

const ATT: StaffAttendanceOverviewResponse = {
  from_date: "2026-11-26",
  to_date: "2026-11-26",
  summary: { total_records: 1, punched: 1, single_punch: 0, no_punch: 0, unmatched: 0, missing_active_employees: 1 },
  records: PROFILE.attendance_overview.records,
  unmatched_records: [],
  missing_employees: [
    { code: "E002", name: "Bimal Roy", department: "Sales", designation: "Exec", location: "HO Delhi", hod_name: "Amit Anand" },
  ],
};

function json(status: number, body: unknown) {
  return Promise.resolve(new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } }));
}

test("Staff & Employee Management displays KPIs, directory, profile, and attendance overview", async () => {
  vi.spyOn(globalThis, "fetch").mockImplementation((input) => {
    const url = String(input);
    if (url.endsWith("/auth/me")) return json(200, ME);
    if (url.includes("/v1/staff/dashboard")) return json(200, DASH);
    if (url.includes("/v1/staff/employees/E001")) return json(200, PROFILE);
    if (url.includes("/v1/staff/attendance")) return json(200, ATT);
    return json(404, { detail: "not found" });
  });

  render(
    <MemoryRouter initialEntries={["/staff-management"]}>
      <AuthProvider>
        <FeedbackProvider>
          <App />
        </FeedbackProvider>
      </AuthProvider>
    </MemoryRouter>,
  );

  expect(await screen.findByRole("heading", { level: 1, name: "Staff & Employee Management" })).toBeInTheDocument();
  expect(screen.getByText("Asha Verma")).toBeInTheDocument();

  // Open employee profile
  await userEvent.click(screen.getByRole("button", { name: "Asha Verma" }));
  expect(await screen.findByText("1. Employee Information")).toBeInTheDocument();
  expect(screen.getByText("4. Reporting Structure")).toBeInTheDocument();
  expect(screen.getByText("5. Attendance Overview")).toBeInTheDocument();

  // Switch to Attendance Overview tab
  await userEvent.click(screen.getByRole("tab", { name: "Attendance Overview" }));
  await waitFor(() => expect(screen.getByText(/Active Employees Missing Attendance/)).toBeInTheDocument());
  expect(screen.getByText("Bimal Roy")).toBeInTheDocument();
});
