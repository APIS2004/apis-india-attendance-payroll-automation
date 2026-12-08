// Mirrors the API (v1).

export interface NavPage {
  section: string;
  title: string;
  slug: string;
  implemented: boolean;
  phase: number | null;
  path?: string | null;      // web route; default /<slug>
  hidden?: boolean;          // routable but not in the menu
  entry?: string | null;     // menu entry shared with other pages (api/navigation.py ENTRIES)
  entry_title?: string | null;
  side?: "HO" | "FS" | null; // Head Office / Plant or Field Sales
  side_label?: string | null; // what the switch says for that side (e.g. "HO/Plant", "Bizom")
  tab?: string | null;       // tab label inside the entry, when one side has several views
}

export interface Me {
  user_id: number;
  username: string;
  display_name: string;
  roles: string[];
  permissions: string[];
  departments: string[];
  navigation: NavPage[];
  environment: string;
  app_name: string;
  idle_timeout_minutes: number;
  auth_mode: "none" | "local";
  must_change_password?: boolean;
  role_labels?: string[];
}

export type Status = "PRESENT" | "MISSING_PUNCH" | "ON_DUTY" | "HALF_DAY" | "LEAVE" | "ABSENT" | "WEEK_OFF" | "HOLIDAY" | "WFH" | "NOT_TRACKED";

export interface Summary {
  employees: number;
  tracked: number;
  counts: Record<Status, number>;   // WEEK_OFF / WFH may be missing on older days
  attendance_pct: number | null;
  absent_pct: number | null;
  late: number;
  late_pct: number | null;
  avg_late_minutes: number;
  left_early: number;
  short_hours: number;
  long_hours: number;
  avg_in_time: string | null;
  earliest_in: string | null;
  latest_in: string | null;
  avg_work_hours: number | null;
}

export interface Highlight {
  kind: "good" | "warn" | "bad" | "info";
  text: string;
}

export interface BreakdownRow {
  name: string;
  hod: string | null;
  employees: number;
  tracked: number;
  attendance_pct: number | null;
  present: number;
  absent: number;
  late: number;
  leave: number;
  not_tracked: number;
}

export interface ScopeInsights {
  summary: Summary;
  highlights: Highlight[];
  arrivals: { label: string; count: number }[];
  breakdown?: { by: string; rows: BreakdownRow[] };
}

export interface HodInsight {
  name: string;
  scope: string;
  employees: number;
  departments: string[];
  attendance_pct: number | null;
}

export interface Rules {
  late_after: string;
  flexi_until?: string | null;
  early_before: string;
  min_work_hours: number;
  long_work_hours: number;
  on_duty_codes: string[];
  no_punch_with_shift: "ABSENT" | "NOT_TRACKED";
  no_punch_no_shift: "ABSENT" | "NOT_TRACKED";
  single_punch_counts_present: boolean;
  exclude_codes: string[];
  always_present_codes?: string[];
  out_of_scope_categories?: string[];
}

export interface Insights {
  report_date: string;
  excluded: number;
  categories: string[];
  by_category: Record<string, Summary>;
  departments?: string[];
  hods?: HodInsight[];
  sources?: { hrms?: boolean; permission_file?: boolean; onduty_file?: boolean;
    permissions?: { rows: number; today: number; approved: number; pending: number; other_dates: number; excused_late: number; excused_early: number; not_in_file: number };
    onduty?: { rows: number; today: number; other_dates: number; approved: number; pending: number; on_duty: number; wfh: number; part_day: number;
      kept_status: number; excused_late: number; excused_early: number; not_in_file: number } };
  master?: { matched: number; not_in_master: number; left_excluded: number; missing_from_file: number } | null;
  scopes: Record<string, ScopeInsights>;
  previous_date: string | null;
  rules: Rules;
}

export interface EmployeeRow {
  code: string;
  name: string;
  category: string;
  department?: string;
  hod?: string;
  team?: string;
  manager?: string;
  source?: string;
  permission?: string;
  on_duty?: string;
  designation?: string;
  shift: string;
  in_time: string | null;
  out_time: string | null;
  punches: number;
  work_minutes: number | null;
  work_hours: number | null;
  leave_type: string | null;
  day_portion: string | null;
  status: Status;
  status_label: string;
  late_minutes: number;
  early_minutes: number;
  flags: string[];
}

export interface DayDetail {
  upload_id: number;
  report_date: string;
  file: string | null;
  permission_file?: string | null;
  onduty_file?: string | null;
  uploaded_by: string;
  uploaded_at: string;
  employees: number;
  insights: Insights;
  emails: { scope: string; recipients: string; status: string; mode: string; error: string | null; sent_at: string; sent_by: string }[];
  rows?: EmployeeRow[];
}

export interface UploadResult extends DayDetail {
  auto_sent: boolean;
  send_note: string | null;
  mail: MailItem[];
  master_import?: ImportResult | null;
  send_mode?: "auto" | "manual";
}

export interface UploadOptions {
  default_mode: "auto" | "manual";
  test_recipient: string | null;
  test_cc?: string[];
  wait_for_permission: boolean;
  mode: "test" | "live";
  can_import_master: boolean;
  employees: number;
}

export interface DayListItem {
  report_date: string;
  employees: number;
  attendance_pct: number | null;
  has_hrms?: boolean;
  has_permission?: boolean;
  absent: number;
  late: number;
  emails: number;
  email_failed: number;
  uploaded_at: string;
}

export interface EmailLogRow {
  id: number;
  report_date: string;
  scope: string;
  recipients: string;
  subject: string;
  mode: string;
  status: string;
  error: string | null;
  sent_by: string;
  sent_at: string;
}

export interface EmailSettings {
  mode: "test" | "live";
  approval_required: boolean;
  auto_send: boolean;
  wait_for_permission: boolean;
  sender: string | null;
  reply_to: string | null;
  subject_prefix: string;
  attach_excel: boolean;
  attach_dashboard: boolean;
  retry_attempts: number;
  team_emails: boolean;
  hod_summary: boolean;
  director_report: boolean;
  hr_exceptions: boolean;
  hod_cc_on_team: boolean;
  hr_cc_on_hod_summary: boolean;
  always_cc?: string[];
  always_bcc?: string[];
  test_recipient: string | null;
  test_cc: string[];
  director_name: string;
  director_emails: string[];
  hr_emails: string[];
}

export interface SettingsData {
  rules: Rules;
  email: EmailSettings;
  secrets: Record<string, boolean>;
  categories: string[];
  public_url: string | null;
}

export type MailStatus = "PENDING" | "SENT" | "SAVED" | "FAILED" | "HELD" | "DISABLED" | "DUPLICATE" | "SUPERSEDED" | "TEST_SENT";

export interface MailCounts {
  total: number;
  present: number;
  absent: number;
  leave: number;
  od: number;
  wfh: number;
  late: number;
  missing_punch: number;
  week_off: number;
  not_tracked: number;
  no_record: number;
  attendance_pct: number | null;
  attention: number;
}

export interface MailItem {
  id: number;
  report_date: string;
  key: string;
  name: string;
  role: string;
  to: string;
  cc: string;
  subject: string;
  status: MailStatus;
  /** can still be approved / sent (in live mode this includes emails only saved to the outbox in test mode) */
  sendable: boolean;
  note: string | null;
  attempts: number;
  team: number;
  summary: number;
  company: number;
  exceptions: number;
  attention: number;
  counts: { team: MailCounts; summary: MailCounts | null; company: MailCounts | null; exceptions: number };
  sent_at: string | null;
  approved_by: string | null;
}

export interface DayMail {
  report_date: string;
  mode: "test" | "live";
  approval_required: boolean;
  test_recipient: string | null;
  test_cc?: string[];
  items: MailItem[];
  status: Partial<Record<MailStatus, number>>;
  planned: boolean;
  sent_now?: number;
}

export interface RoutingOverview {
  employees: number;
  detail_total: number;
  routed_to_people: number;
  routed_to_director: number;
  unique: boolean;
  recipients: { key: string; name: string; role: string; to: string[]; cc: string[]; team: number; summary: number; status: string; note: string | null }[];
  held: { code: string; name: string; department: string; hod: string; issue: string | null }[];
  rules: Record<string, number>;
}

export interface Employee {
  id: number;
  code: string;
  name: string;
  department: string;
  date_of_joining: string | null;
  hod_name: string;
  hod_email: string;
  team_lead_email: string;
  also_to: string;
  team: string;
  reporting_manager: string;
  status: "ACTIVE" | "LEFT";
  exit_date: string | null;
  source: string;
  updated_at: string | null;
  updated_by: string | null;
  routing_issue: string;
  /** Fields Pocket HRMS fills while mapping from it is on (read-only; "status" = Left / active follows Pocket HRMS). */
  from_api?: string[];
}

export interface EmployeeSummary {
  total: number;
  active: number;
  left: number;
  /** One entry per HOD person: two HODs can share a name (two Sunil Kumars) - the email tells them apart. */
  hods: { name: string; email?: string; label?: string; shared_name?: boolean; emails: string[]; employees: number; departments: string[] }[];
  departments: string[];
  hods_without_email: string[];
  shared_hod_names?: string[];
}

export interface EmployeeList {
  employees: Employee[];
  summary: EmployeeSummary;
  /** Employees come from Pocket HRMS (automatic mapping is on). */
  from_pocket?: boolean;
}

export interface ImportResult {
  rows: number;
  added: number;
  updated: number;
  unchanged: number;
  kept_left: number;
  not_in_file: number;
  problems: string[];
  problem_count: number;
  routing?: {
    config?: { applied: Record<string, boolean | string>; disabled: string[] };
    recipients?: { imported: number; switched_off: number };
    coverage?: { checked: number; differences: number; examples: { code: string; issue: string }[] };
  };
}

export interface EmployeeChange {
  action: string;
  changes: Record<string, [unknown, unknown]>;
  actor: string;
  at: string;
}

/** "HOD:Name" -> "HOD Name"; "ALL" -> "All employees". */
export function scopeLabel(scope: string): string {
  if (scope === "ALL") return "All employees";
  if (scope.startsWith("HOD:")) return `HOD ${scope.slice(4)}`;
  return scope;
}

export interface Tally {
  days: number;
  tracked: number;
  present: number;
  missing_punch: number;
  half_day: number;
  leave: number;
  absent: number;
  week_off: number;
  not_tracked: number;
  late: number;
  left_early: number;
  attendance_pct: number | null;
  avg_in_time: string | null;
  avg_work_hours: number | null;
}

export interface ReportDay {
  date: string;
  code: string;
  name: string;
  category: string;
  department: string;
  hod: string;
  team: string;
  manager: string;
  status: Status;
  status_label: string;
  in_time: string | null;
  out_time: string | null;
  work_hours: number | null;
  late_minutes: number;
  early_minutes: number;
  leave_type: string | null;
  source: string;
  permission: string;
  flags: string[];
}

export interface ReportPerson extends Tally {
  code: string;
  name: string;
  category: string;
  department: string;
  hod: string;
  team: string;
  manager: string;
}

export interface AttendanceReport {
  from: string;
  to: string;
  dates: string[];
  options: Record<"hod" | "department" | "team" | "manager" | "category" | "source", string[]>;
  totals: Tally & { employees: number };
  employees: ReportPerson[];
  days?: ReportDay[];
  days_truncated?: boolean;
}

export interface EmployeeReport {
  employee: { code: string; name: string; department: string; hod_name: string; team: string; reporting_manager: string; status: string | null };
  in_master: boolean;
  from: string;
  to: string;
  summary: Tally;
  days: ReportDay[];
}



// ---- Pocket HRMS Staff & Employee Management ----

export interface StaffBreakdownItem {
  name: string;
  total: number;
  active: number;
  inactive: number;
}

export interface StaffEmployee {
  code: string;
  name: string;
  department: string | null;
  designation: string | null;
  grade: string | null;
  category: string | null;
  company: string | null;
  branch: string | null;
  location: string | null;
  city: string | null;
  state: string | null;
  cost_centre: string | null;
  hod_name: string | null;
  /** HOD from the Module 1 routing master (local routing data), shown only when Pocket HRMS has none. */
  routing_hod?: string | null;
  reporting_manager_source?: "pocket_hrms_master" | "pocket_hrms" | "local_routing_master" | null;
  reporting_manager: string | null;
  emp_status: string;
  is_active: boolean;
  date_of_joining: string | null;
  last_working_date: string | null;
  synced_at: string;
}

export interface StaffSyncRun {
  id: number;
  sync_type: string;
  target_from: string | null;
  target_to: string | null;
  status: "RUNNING" | "SUCCESS" | "FAILED";
  records_fetched: number;
  records_inserted: number;
  records_updated: number;
  records_unchanged: number;
  duplicates_skipped: number;
  partial_skipped: number;
  unmatched_count: number;
  error_kind: string | null;
  error_message: string | null;
  triggered_by: string;
  started_at: string;
  finished_at: string | null;
}

export interface StaffSyncStatus {
  token_configured: boolean;
  last_employee_sync_at: string | null;
  last_attendance_sync_at: string | null;
  recent_runs: StaffSyncRun[];
}

export interface StaffDashboardResponse {
  kpis: {
    total_employees: number;
    active_employees: number;
    inactive_employees: number;
    by_status: { name: string; count: number }[];
    by_department: StaffBreakdownItem[];
    by_location: StaffBreakdownItem[];
    by_hod: StaffBreakdownItem[];
    by_designation: StaffBreakdownItem[];
  };
  facets: {
    departments: string[];
    designations: string[];
    hods: string[];
    locations: string[];
    categories: string[];
    statuses: string[];
  };
  employees: StaffEmployee[];
  pagination: {
    page: number;
    page_size: number;
    total: number;
    total_pages: number;
  };
  sync: StaffSyncStatus;
}

export interface StaffAttendanceRow {
  employee_code: string;
  employee_name: string | null;
  department: string | null;
  designation: string | null;
  grade: string | null;
  location: string | null;
  hod_name: string | null;
  attendance_date: string;
  in_time: string | null;
  out_time: string | null;
  in_raw: string | null;
  out_raw: string | null;
  early_time: string | null;
  late_time: string | null;
  total_working_hrs: string | null;
  ot_hours: string | null;
  normal_working_hours: string | null;
  normal_working_hours_woho: string | null;
  punch_state: "PUNCHED" | "SINGLE_PUNCH_OUT_MISSING" | "SINGLE_PUNCH_IN_MISSING" | "NO_PUNCH" | string;
  is_matched: boolean;
  hr_status: string | null;
  synced_at: string;
}

export interface StaffEmployeeProfile {
  employee_info: {
    code: string;
    name: string;
    first_name: string | null;
    middle_name: string | null;
    last_name: string | null;
  };
  employment_info: {
    emp_status: string;
    is_active: boolean;
    date_of_joining: string | null;
    confirmation_date: string | null;
    resignation_date: string | null;
    last_working_date: string | null;
    grade: string | null;
    category: string | null;
    work_email: string | null;
    synced_at: string;
  };
  organizational_info: {
    company: string | null;
    department: string | null;
    designation: string | null;
    branch: string | null;
    location: string | null;
    city: string | null;
    state: string | null;
    cost_centre: string | null;
  };
  reporting_structure: {
    hod_name: string | null;
    reporting_manager: string | null;
    reporting_manager_source: string | null;
  };
  /** Latest Pocket HRMS Get Attendance record (phase P11), as Pocket HRMS reports it. */
  day_status?: {
    date: string; status: string | null; planned_shift: string | null; shift_time: string | null; in_time: string | null;
    out_time: string | null; total_working_hrs: string | null; apply_type: string | null; apply_status: string | null;
    accepted_manager: string | null; accepted_date: string | null; synced_at: string;
  } | null;
  attendance_overview: {
    from_date: string;
    to_date: string;
    summary: {
      days_recorded: number;
      punched_days: number;
      single_punch_days: number;
      no_punch_days: number;
      missing_days: number;
    };
    missing_dates: string[];
    records: StaffAttendanceRow[];
  };
}

export interface StaffAttendanceOverviewResponse {
  from_date: string;
  to_date: string;
  summary: {
    total_records: number;
    punched: number;
    single_punch: number;
    no_punch: number;
    unmatched: number;
    missing_active_employees: number;
  };
  records: StaffAttendanceRow[];
  unmatched_records: StaffAttendanceRow[];
  records_truncated?: boolean;
  missing_employees: {
    code: string;
    name: string;
    department: string | null;
    designation: string | null;
    location: string | null;
    hod_name: string | null;
  }[];
}

export interface StaffSyncResult {
  run_id?: number;
  sync_type?: string;
  status: "SUCCESS" | "FAILED";
  records_fetched?: number;
  records_inserted?: number;
  records_updated?: number;
  records_unchanged?: number;
  duplicates_skipped?: number;
  partial_skipped?: number;
  unmatched_count?: number;
  error_kind?: string | null;
  error_message?: string | null;
  employee_sync?: StaffSyncResult;
  attendance_sync?: StaffSyncResult | null;
}
