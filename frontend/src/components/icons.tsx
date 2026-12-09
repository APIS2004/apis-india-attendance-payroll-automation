// Small line icons (24 px grid, 1.8 stroke) used in the navigation and empty states. No icon font or network fetch.
const PATHS: Record<string, string> = {
  home: "M3 11l9-7 9 7M5 10v10h5v-6h4v6h5V10",
  upload: "M12 16V4m0 0l-4 4m4-4l4 4M4 16v3a1 1 0 001 1h14a1 1 0 001-1v-3",
  insights: "M4 20V10m6 10V4m6 16v-7m4 7H2",
  mail: "M3 6h18v12H3zM3 7l9 6 9-6",
  emails: "M8 6h13M8 12h13M8 18h13M3 6h.01M3 12h.01M3 18h.01",
  reports: "M7 3h7l5 5v13H7zM14 3v5h5M10 13h6M10 17h6",
  "employee-report": "M12 12a4 4 0 100-8 4 4 0 000 8zM4 21c0-4 3.6-6.5 8-6.5s8 2.5 8 6.5",
  employees: "M9 11a3.5 3.5 0 100-7 3.5 3.5 0 000 7zM2.5 20c0-3.6 2.9-6 6.5-6s6.5 2.4 6.5 6M17 11a2.5 2.5 0 100-5M18 14c2.4 0 3.5 2 3.5 4.5",
  "staff-management": "M16 21v-2a4 4 0 00-4-4H6a4 4 0 00-4 4v2M9 11a4 4 0 100-8 4 4 0 000 8zM22 21v-2a4 4 0 00-3-3.87M16 3.13a4 4 0 010 7.75",
  automation: "M12 8v4l3 2M12 3a9 9 0 100 18 9 9 0 000-18z",
  settings: "M12 15a3 3 0 100-6 3 3 0 000 6zM19.4 15a1.6 1.6 0 00.3 1.8l.1.1a2 2 0 11-2.8 2.8l-.1-.1a1.6 1.6 0 00-1.8-.3 1.6 1.6 0 00-1 1.5V21a2 2 0 11-4 0v-.1a1.6 1.6 0 00-1-1.5 1.6 1.6 0 00-1.8.3l-.1.1a2 2 0 11-2.8-2.8l.1-.1a1.6 1.6 0 00.3-1.8 1.6 1.6 0 00-1.5-1H3a2 2 0 110-4h.1a1.6 1.6 0 001.5-1 1.6 1.6 0 00-.3-1.8l-.1-.1a2 2 0 112.8-2.8l.1.1a1.6 1.6 0 001.8.3H9a1.6 1.6 0 001-1.5V3a2 2 0 114 0v.1a1.6 1.6 0 001 1.5 1.6 1.6 0 001.8-.3l.1-.1a2 2 0 112.8 2.8l-.1.1a1.6 1.6 0 00-.3 1.8V9a1.6 1.6 0 001.5 1H21a2 2 0 110 4h-.1a1.6 1.6 0 00-1.5 1z",
  database: "M12 3c4.4 0 8 1.3 8 3s-3.6 3-8 3-8-1.3-8-3 3.6-3 8-3zM4 6v12c0 1.7 3.6 3 8 3s8-1.3 8-3V6M4 12c0 1.7 3.6 3 8 3s8-1.3 8-3",
  menu: "M4 6h16M4 12h16M4 18h16",
  close: "M6 6l12 12M18 6L6 18",
  assistant: "M4 5h16v11H9l-5 4zM8 9h8M8 12h5",
  inbox: "M3 13h5l1.5 3h5L16 13h5M5 5h14l2 8v6H3v-6z",
  logout: "M15 3h4a1 1 0 011 1v16a1 1 0 01-1 1h-4M10 17l5-5-5-5M15 12H3",
  office: "M4 21V5a1 1 0 011-1h9a1 1 0 011 1v16M15 9h4a1 1 0 011 1v11M3 21h18M8 8h3M8 12h3M8 16h3",
  field: "M12 21s-6-5.3-6-10.5a6 6 0 0112 0C18 15.7 12 21 12 21zM12 12.5a2 2 0 100-4 2 2 0 000 4z",
  switch: "M7 7h13l-3-3M17 17H4l3 3",
  arrow: "M5 12h14M13 6l6 6-6 6",
  map: "M9 4L3 6v14l6-2 6 2 6-2V4l-6 2-6-2zM9 4v14M15 6v14",
  flag: "M5 21V4h11l-1.5 4L16 12H5",
  "command-centre": "M4 4h7v7H4zM13 4h7v4h-7zM13 10h7v10h-7zM4 13h7v7H4z",
  payroll: "M3 7h18v12H3zM3 11h18M7 15h3",
  "sync-centre": "M20 11a8 8 0 00-14.3-4.9L4 8M4 4v4h4M4 13a8 8 0 0014.3 4.9L20 16M20 20v-4h-4",
  users: "M12 3l7 3v5c0 4.5-3 8.3-7 10-4-1.7-7-5.5-7-10V6zM12 11a2.5 2.5 0 100-5 2.5 2.5 0 000 5zM8 16c.8-1.8 2.2-2.7 4-2.7s3.2.9 4 2.7",
  "audit-log": "M7 3h8l4 4v14H7zM15 3v4h4M10 12h6M10 16h6M10 8h2",
  "data-reports": "M4 20V10M10 20V4M16 20v-7M22 20H2",
  "page-use": "M3 12s3.5-6 9-6 9 6 9 6-3.5 6-9 6-9-6-9-6zM12 14.5a2.5 2.5 0 100-5 2.5 2.5 0 000 5z",
  analytics: "M3 17l5-5 4 4 8-8M15 8h5v5",
  search: "M11 4a7 7 0 100 14 7 7 0 000-14zM20 20l-4-4",
  camera: "M4 8h3l2-3h6l2 3h3v11H4zM12 17a3.5 3.5 0 100-7 3.5 3.5 0 000 7z",
  check: "M4 12l5 5L20 6",
  alert: "M12 3l10 18H2zM12 10v5M12 18h.01",
  route: "M6 19a2 2 0 100-4 2 2 0 000 4zM18 9a2 2 0 100-4 2 2 0 000 4zM6 15V9a4 4 0 014-4h6M18 9v2a4 4 0 01-4 4H8",
  "api-mode": "M9 7V3m6 4V3M7 7h10v4a5 5 0 01-10 0zM12 16v5",
  timesheets: "M12 7v5l3 2M12 3a9 9 0 100 18 9 9 0 000-18zM3 3l3 3M21 3l-3 3",
  "payroll-run": "M5 4h14v16H5zM10 9l5 3-5 3z",
  "payroll-master": "M4 5h16v14H4zM8 9h8M8 13h8M8 17h5",
  "payroll-payslips": "M6 3h9l4 4v14H6zM15 3v4h4M9 12h7M9 16h7",
  "payroll-policy": "M12 3l7 3v5c0 4.5-3 8.3-7 10-4-1.7-7-5.5-7-10V6zM9 12l2 2 4-4",
  "payroll-salary": "M7 5h10M7 9h10M7 5c4 0 6 1.5 6 4s-2 4-6 4l7 6",
  "payroll-check": "M9 11l3 3 8-8M20 12v7a1 1 0 01-1 1H5a1 1 0 01-1-1V5a1 1 0 011-1h11",
  chevron: "M9 6l6 6-6 6",
  "panel-left": "M4 4h16v16H4zM9 4v16",
  "panel-right": "M4 4h16v16H4zM15 4v16",
  plus: "M12 5v14M5 12h14",
  copy: "M9 9h11v11H9zM5 15H4V4h11v1",
  "thumb-down": "M10 15v4a3 3 0 003 3l4-9V2H5.7a2 2 0 00-2 1.7l-1.4 9A2 2 0 004.3 15zM17 2h3a2 2 0 012 2v7a2 2 0 01-2 2h-3",
  "arrow-up": "M12 19V5M5 12l7-7 7 7",
  "chevron-down": "M6 9l6 6 6-6",
  trash: "M4 7h16M9 7V4h6v3M6 7l1 13h10l1-13",
};

/** Menu icon of a page: Field Sales pages reuse the matching Module 1 icon. */
export const PAGE_ICON: Record<string, string> = {
  workforce360: "employees", "workforce360-register": "timesheets", "workforce360-workers": "employee-report",
  "workforce360-checks": "flag", "workforce360-import": "upload",
  employees: "route", "sales-routing": "route", "sales-upload": "upload", "sales-mail": "mail", "sales-cases": "flag",
  "sales-calibration": "check", "sales-photos": "camera", "sales-map": "map", "sales-automation": "automation",
  "sales-report": "reports", "sales-employee": "employee-report", "sales-settings": "settings",
};

export function Icon({ name, className }: { name: string; className?: string }) {
  const d = PATHS[name] ?? PATHS.reports;
  return (
    <svg className={className} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={1.8} strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <path d={d} />
    </svg>
  );
}
