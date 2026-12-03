import { useEffect, useMemo, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { api } from "../api/client";
import { useApi, withQuery } from "../api/useApi";
import type {
  StaffAttendanceOverviewResponse,
  StaffAttendanceRow,
  StaffBreakdownItem,
  StaffDashboardResponse,
  StaffEmployeeProfile,
} from "../api/types";
import { Badge, Card, DataTable, ErrorNotice, Field, KpiCard, Loading, Notice, PageHeader, Toolbar, FilterGrid } from "../components/ui";
import { formatDate, formatDateTime } from "../format";

type Tab = "directory" | "attendance" | "sync";
type BreakdownKey = "department" | "location" | "hod" | "designation";

interface DirectoryFilters {
  q: string;
  department: string;
  designation: string;
  hod: string;
  location: string;
  status: string;
  sort_by: string;
  sort_dir: "asc" | "desc";
  page: number;
}

const DEFAULT_FILTERS: DirectoryFilters = {
  q: "",
  department: "",
  designation: "",
  hod: "",
  location: "",
  status: "ACTIVE",
  sort_by: "code",
  sort_dir: "asc",
  page: 1,
};

function yesterdayIso(): string {
  const d = new Date(Date.now() + 5.5 * 3600 * 1000 - 24 * 3600 * 1000);
  return d.toISOString().slice(0, 10);
}

function todayIso(): string {
  const d = new Date(Date.now() + 5.5 * 3600 * 1000);
  return d.toISOString().slice(0, 10);
}

function daysAgoIso(days: number): string {
  const d = new Date(Date.now() + 5.5 * 3600 * 1000 - days * 24 * 3600 * 1000);
  return d.toISOString().slice(0, 10);
}

function valOrDash(v: string | null | undefined): string {
  return v && v.trim() ? v : "—";
}

function PunchBadge({ state }: { state: string }) {
  if (state === "PUNCHED") return <Badge kind="ok">Punched</Badge>;
  if (state === "SINGLE_PUNCH_OUT_MISSING") return <Badge kind="warn">Out unswiped</Badge>;
  if (state === "SINGLE_PUNCH_IN_MISSING") return <Badge kind="warn">In unswiped</Badge>;
  return <Badge kind="info">No punch</Badge>;
}

interface PunchStatus { code: string; available: boolean; punched_in?: boolean; reason?: string; checked_at?: string }

/** Live "is the person punched in now?" from Pocket HRMS Get Punch Status. Asked only when HR clicks; never stored. */
function LivePunch({ code }: { code: string }) {
  const [state, setState] = useState<PunchStatus | null>(null);
  const [busy, setBusy] = useState(false);
  async function check() {
    setBusy(true);
    try {
      setState(await api.get<PunchStatus>(`/v1/staff/employees/${encodeURIComponent(code)}/punch-status`));
    } catch {
      setState({ code, available: false, reason: "The check could not be completed." });
    } finally {
      setBusy(false);
    }
  }
  return (
    <p className="small" aria-live="polite">
      <strong>Punched in now:</strong>{" "}
      {state?.available ? <><Badge kind={state.punched_in ? "ok" : "info"}>{state.punched_in ? "yes" : "no"}</Badge>
        <span className="muted"> checked {formatDateTime(state.checked_at ?? "")}</span></>
        : state ? <span className="muted">{state.reason}</span> : null}{" "}
      <button type="button" className="btn btn-ghost btn-small" disabled={busy} onClick={() => void check()}>{busy ? "Checking…" : "Check live"}</button>
    </p>
  );
}

function ProfilePanel({ code, onClose }: { code: string; onClose: () => void }) {
  const [fromDate, setFromDate] = useState(daysAgoIso(13));
  const [toDate, setToDate] = useState(todayIso());
  const url = withQuery(`/v1/staff/employees/${encodeURIComponent(code)}`, { from_date: fromDate, to_date: toDate });
  const profile = useApi<StaffEmployeeProfile>(url);

  return (
    <Card
      title={profile.data ? `${profile.data.employee_info.name} (${profile.data.employee_info.code})` : `Employee profile (${code})`}
      actions={<button type="button" className="btn btn-ghost btn-small" onClick={onClose}>Close profile</button>}
    >
      {profile.loading && !profile.data && <Loading lines={4} />}
      {profile.error && <ErrorNotice error={profile.error} />}
      {profile.data && (
        <>
          <div className="form-grid">
            <div>
              <h4>1. Employee Information</h4>
              <p className="small"><strong>Employee Code:</strong> {profile.data.employee_info.code}</p>
              <p className="small"><strong>Full Name:</strong> {profile.data.employee_info.name}</p>
              <p className="small"><strong>First Name:</strong> {valOrDash(profile.data.employee_info.first_name)}</p>
              <p className="small"><strong>Middle / Last Name:</strong> {valOrDash([profile.data.employee_info.middle_name, profile.data.employee_info.last_name].filter(Boolean).join(" "))}</p>
            </div>
            <div>
              <h4>2. Employment Information</h4>
              <p className="small">
                <strong>Status:</strong>{" "}
                <Badge kind={profile.data.employment_info.is_active ? "ok" : "warn"}>
                  {profile.data.employment_info.emp_status}
                </Badge>
              </p>
              <p className="small"><strong>Date of Joining:</strong> {profile.data.employment_info.date_of_joining ? formatDate(profile.data.employment_info.date_of_joining) : "—"}</p>
              <p className="small"><strong>Confirmation Date:</strong> {profile.data.employment_info.confirmation_date ? formatDate(profile.data.employment_info.confirmation_date) : "—"}</p>
              <p className="small"><strong>Resignation / Last Working:</strong> {profile.data.employment_info.resignation_date ? formatDate(profile.data.employment_info.resignation_date) : "—"} / {profile.data.employment_info.last_working_date ? formatDate(profile.data.employment_info.last_working_date) : "—"}</p>
              <p className="small"><strong>Category / Grade:</strong> {valOrDash(profile.data.employment_info.category)} / {valOrDash(profile.data.employment_info.grade)}</p>
              <p className="small"><strong>Work Email:</strong> {valOrDash(profile.data.employment_info.work_email)}</p>
            </div>
            <div>
              <h4>3. Organizational Information</h4>
              <p className="small"><strong>Company:</strong> {valOrDash(profile.data.organizational_info.company)}</p>
              <p className="small"><strong>Department:</strong> {valOrDash(profile.data.organizational_info.department)}</p>
              <p className="small"><strong>Designation:</strong> {valOrDash(profile.data.organizational_info.designation)}</p>
              <p className="small"><strong>Location / Branch:</strong> {valOrDash(profile.data.organizational_info.location)} / {valOrDash(profile.data.organizational_info.branch)}</p>
              <p className="small"><strong>City / State:</strong> {valOrDash(profile.data.organizational_info.city)} / {valOrDash(profile.data.organizational_info.state)}</p>
              <p className="small"><strong>Cost Centre:</strong> {valOrDash(profile.data.organizational_info.cost_centre)}</p>
            </div>
            <div>
              <h4>4. Reporting Structure</h4>
              <p className="small"><strong>HOD:</strong> {valOrDash(profile.data.reporting_structure.hod_name)}</p>
              <p className="small">
                <strong>Reporting Manager:</strong> {valOrDash(profile.data.reporting_structure.reporting_manager)}
                {profile.data.reporting_structure.reporting_manager_source === "local_routing_master" && (
                  <span className="muted"> (from local HR routing master)</span>
                )}
                {profile.data.reporting_structure.reporting_manager_source === "pocket_hrms" && (
                  <span className="muted"> (Pocket HRMS day status)</span>
                )}
                {profile.data.reporting_structure.reporting_manager_source === "pocket_hrms_master" && (
                  <span className="muted"> (Pocket HRMS employee master)</span>
                )}
              </p>
              {!profile.data.reporting_structure.reporting_manager && (
                <p className="muted small">No reporting manager yet: Pocket HRMS sends it with the day status.</p>
              )}
              {profile.data.day_status && (
                <p className="small"><strong>Pocket HRMS day status ({formatDate(profile.data.day_status.date)}):</strong>{" "}
                  {valOrDash(profile.data.day_status.status)}
                  {profile.data.day_status.planned_shift && ` · ${profile.data.day_status.planned_shift}${profile.data.day_status.shift_time ? ` (${profile.data.day_status.shift_time})` : ""}`}
                  {profile.data.day_status.apply_type && ` · ${profile.data.day_status.apply_type}${profile.data.day_status.apply_status ? ` ${profile.data.day_status.apply_status.toLowerCase()}` : ""}`}
                </p>
              )}
              <LivePunch code={profile.data.employee_info.code} />
              <p className="muted small">Last synced: {formatDateTime(profile.data.employment_info.synced_at)}</p>
            </div>
          </div>

          <hr style={{ border: "none", borderTop: "1px solid var(--line)", margin: "1rem 0" }} />
          <h4>5. Attendance Overview</h4>
          <Toolbar>
            <Field label="From date">
              <input type="date" value={fromDate} onChange={(e) => setFromDate(e.target.value)} />
            </Field>
            <Field label="To date">
              <input type="date" value={toDate} onChange={(e) => setToDate(e.target.value)} />
            </Field>
          </Toolbar>

          <div className="kpi-grid kpi-grid-4">
            <KpiCard label="Days recorded" value={profile.data.attendance_overview.summary.days_recorded} tone="info" />
            <KpiCard label="Punched (Both)" value={profile.data.attendance_overview.summary.punched_days} tone="ok" />
            <KpiCard label="Single punch (Unswiped)" value={profile.data.attendance_overview.summary.single_punch_days} tone="warn" />
            <KpiCard label="No punch / Missing" value={`${profile.data.attendance_overview.summary.no_punch_days} / ${profile.data.attendance_overview.summary.missing_days}`} />
          </div>

          {profile.data.attendance_overview.missing_dates.length > 0 && (
            <Notice kind="info">
              No Pocket HRMS attendance records synced for {profile.data.attendance_overview.missing_dates.length} date(s) in this range:{" "}
              {profile.data.attendance_overview.missing_dates.slice(0, 8).map(formatDate).join(", ")}
              {profile.data.attendance_overview.missing_dates.length > 8 ? "…" : ""}
            </Notice>
          )}

          <DataTable<StaffAttendanceRow>
            rows={profile.data.attendance_overview.records}
            rowKey={(r) => `${r.employee_code}-${r.attendance_date}`}
            pageSize={20}
            empty="No attendance records synced for this employee in the selected date range."
            columns={[
              { header: "Date", render: (r) => formatDate(r.attendance_date), value: (r) => r.attendance_date },
              { header: "In Punch", render: (r) => valOrDash(r.in_raw) },
              { header: "Out Punch", render: (r) => valOrDash(r.out_raw) },
              { header: "Late", render: (r) => valOrDash(r.late_time) },
              { header: "Early", render: (r) => valOrDash(r.early_time) },
              { header: "Working Hrs", render: (r) => valOrDash(r.total_working_hrs) },
              { header: "Normal Hrs", render: (r) => valOrDash(r.normal_working_hours) },
              { header: "Punch State", render: (r) => <PunchBadge state={r.punch_state} />, value: (r) => r.punch_state },
              { header: "HR Verified Status", render: (r) => valOrDash(r.hr_status) },
            ]}
          />
        </>
      )}
    </Card>
  );
}

export function StaffManagementPage() {
  const [tab, setTab] = useState<Tab>("directory");
  const [params] = useSearchParams();
  const fromLink = (): Partial<DirectoryFilters> => {
    const st = params.get("status");
    return { q: params.get("q") ?? "", ...(st && ["ACTIVE", "INACTIVE", "ALL"].includes(st) ? { status: st } : {}) };
  };
  const [f, setF] = useState<DirectoryFilters>({ ...DEFAULT_FILTERS, ...fromLink() });
  useEffect(() => {                                     // quick search opens this page with ?q= (and ?status=ALL)
    if (params.get("q") !== null) { setTab("directory"); setF((prev) => ({ ...prev, ...fromLink() })); }
  }, [params]); // eslint-disable-line react-hooks/exhaustive-deps
  const [breakdownKey, setBreakdownKey] = useState<BreakdownKey>("department");
  const [selectedCode, setSelectedCode] = useState<string | null>(null);

  // Attendance date controls
  const [attFrom, setAttFrom] = useState(yesterdayIso());
  const [attTo, setAttTo] = useState(yesterdayIso());
  const [attQuery, setAttQuery] = useState("");
  const [attDept, setAttDept] = useState("");
  const [attLoc, setAttLoc] = useState("");
  const [attPunch, setAttPunch] = useState("");

  const dashUrl = withQuery("/v1/staff/dashboard", {
    q: f.q,
    department: f.department,
    designation: f.designation,
    hod: f.hod,
    location: f.location,
    status: f.status,
    sort_by: f.sort_by,
    sort_dir: f.sort_dir,
    page: f.page,
    page_size: 50,
  });
  const dash = useApi<StaffDashboardResponse>(dashUrl);

  const attUrl = tab === "attendance"
    ? withQuery("/v1/staff/attendance", {
        from_date: attFrom,
        to_date: attTo,
        q: attQuery,
        department: attDept,
        location: attLoc,
        punch_state: attPunch,
      })
    : null;
  const att = useApi<StaffAttendanceOverviewResponse>(attUrl);

  // Re-read stored data every 2 minutes so the page shows the scheduled 15-minute syncs without a manual refresh
  useEffect(() => {
    const timer = setInterval(() => {
      dash.reload();
      if (tab === "attendance") {
        att.reload();
      }
    }, 120_000);
    return () => clearInterval(timer);
  }, [dash, att, tab]);

  const setFilter = (patch: Partial<DirectoryFilters>) => setF((prev) => ({ ...prev, ...patch, page: 1 }));

  function toggleSort(col: string) {
    setF((prev) => ({
      ...prev,
      sort_by: col,
      sort_dir: prev.sort_by === col && prev.sort_dir === "asc" ? "desc" : "asc",
      page: 1,
    }));
  }

  const breakdowns: Record<BreakdownKey, StaffBreakdownItem[]> = useMemo(() => ({
    department: dash.data?.kpis.by_department ?? [],
    location: dash.data?.kpis.by_location ?? [],
    hod: dash.data?.kpis.by_hod ?? [],
    designation: dash.data?.kpis.by_designation ?? [],
  }), [dash.data]);

  if (dash.loading && !dash.data) return <Loading />;
  if (dash.error) return <ErrorNotice error={dash.error} />;
  const data = dash.data!;
  const anyDirFilter = Boolean(f.q || f.department || f.designation || f.hod || f.location || f.status !== "ACTIVE");

  return (
    <>
      <PageHeader
        title="Staff & Employee Management"
        subtitle="Every employee from Pocket HRMS: directory, profiles, daily punches and synchronisation status."
        actions={
          <div style={{ display: "flex", alignItems: "center", gap: "0.5rem" }}>
            <Badge kind="ok">Auto-sync: punches 15 min · master hourly</Badge>
          </div>
        }
      />

      <Toolbar>
        {tab === "attendance" && (
          <>
            <Field label="Attendance from">
              <input type="date" value={attFrom} onChange={(e) => setAttFrom(e.target.value)} />
            </Field>
            <Field label="Attendance to">
              <input type="date" value={attTo} onChange={(e) => setAttTo(e.target.value)} />
            </Field>
          </>
        )}
        <div className="muted small" style={{ alignSelf: "center" }}>
          <Badge kind={data.sync.token_configured ? "ok" : "warn"}>
            {data.sync.token_configured ? "API token configured" : "API token missing"}
          </Badge>{" "}
          · Last employee sync: {data.sync.last_employee_sync_at ? formatDateTime(data.sync.last_employee_sync_at) : "Never"}{" "}
          · Last attendance sync: {data.sync.last_attendance_sync_at ? formatDateTime(data.sync.last_attendance_sync_at) : "Never"}
        </div>
      </Toolbar>

      {data.kpis.total_employees === 0 && (
        <Notice kind="info">
          No synchronized Pocket HRMS employees yet. The portal synchronises Pocket HRMS automatically every 10 minutes (attendance 07:00-22:00 IST, employee master every 30 minutes) - see the Sync centre.
        </Notice>
      )}

      <div className="chips" style={{ marginBottom: "1rem" }} role="tablist" aria-label="Staff management views">
        <button type="button" role="tab" aria-selected={tab === "directory"} className={`chip${tab === "directory" ? " on" : ""}`} onClick={() => setTab("directory")}>
          Employee Directory ({data.kpis.total_employees})
        </button>
        <button type="button" role="tab" aria-selected={tab === "attendance"} className={`chip${tab === "attendance" ? " on" : ""}`} onClick={() => setTab("attendance")}>
          Attendance Overview
        </button>
        <button type="button" role="tab" aria-selected={tab === "sync"} className={`chip${tab === "sync" ? " on" : ""}`} onClick={() => setTab("sync")}>
          Sync Status & History
        </button>
      </div>

      {selectedCode && <ProfilePanel code={selectedCode} onClose={() => setSelectedCode(null)} />}

      {tab === "directory" && (
        <>
          <div className="kpi-grid kpi-grid-4">
            <KpiCard label="Total Employees" value={data.kpis.total_employees} tone="brand" />
            <KpiCard label="Active (Live)" value={data.kpis.active_employees} tone="ok" />
            <KpiCard label="Inactive" value={data.kpis.inactive_employees} tone="warn" />
            <KpiCard
              label="Departments / Locations"
              value={`${data.facets.departments.length} / ${data.facets.locations.length}`}
              hint={`${data.facets.hods.length} HODs · ${data.facets.designations.length} designations`}
            />
          </div>

          <Card
            title="Workforce Breakdown"
            actions={
              <div className="chips">
                {([
                  ["department", "Departments"],
                  ["location", "Locations"],
                  ["hod", "HODs"],
                  ["designation", "Designations"],
                ] as const).map(([k, label]) => (
                  <button key={k} type="button" className={`chip${breakdownKey === k ? " on" : ""}`} onClick={() => setBreakdownKey(k)}>
                    {label} ({breakdowns[k].length})
                  </button>
                ))}
              </div>
            }
          >
            <div className="hod-grid">
              {breakdowns[breakdownKey].slice(0, 12).map((b) => {
                const isSelected =
                  (breakdownKey === "department" && f.department === b.name) ||
                  (breakdownKey === "location" && f.location === b.name) ||
                  (breakdownKey === "hod" && f.hod.toLowerCase() === b.name.toLowerCase()) ||
                  (breakdownKey === "designation" && f.designation === b.name);
                const applyCard = () => {
                  if (b.name === "Unassigned") return;
                  if (breakdownKey === "department") setFilter({ department: isSelected ? "" : b.name });
                  if (breakdownKey === "location") setFilter({ location: isSelected ? "" : b.name });
                  if (breakdownKey === "hod") setFilter({ hod: isSelected ? "" : b.name });
                  if (breakdownKey === "designation") setFilter({ designation: isSelected ? "" : b.name });
                };
                return (
                  <button key={b.name} type="button" className={`hod-card${isSelected ? " on" : ""}`} onClick={applyCard}>
                    <span className="hod-name">{b.name}</span>
                    <span className="hod-count">{b.active}</span>
                    <span className="hod-meta">{b.active} active · {b.inactive} inactive ({b.total} total)</span>
                  </button>
                );
              })}
            </div>
          </Card>

          <Card title="Directory Filters">
            <FilterGrid active={[f.q, f.department, f.designation, f.hod, f.location].filter(Boolean).length + (f.status !== "ACTIVE" ? 1 : 0)}>
              <Field label="Search (Name / Code)">
                <input
                  className="search"
                  placeholder="Employee code, name, dept, HOD…"
                  value={f.q}
                  onChange={(e) => setFilter({ q: e.target.value })}
                />
              </Field>
              <Field label="Department">
                <select value={f.department} onChange={(e) => setFilter({ department: e.target.value })}>
                  <option value="">All ({data.facets.departments.length})</option>
                  {data.facets.departments.map((v) => <option key={v} value={v}>{v}</option>)}
                </select>
              </Field>
              <Field label="Designation">
                <select value={f.designation} onChange={(e) => setFilter({ designation: e.target.value })}>
                  <option value="">All ({data.facets.designations.length})</option>
                  {data.facets.designations.map((v) => <option key={v} value={v}>{v}</option>)}
                </select>
              </Field>
              <Field label="HOD">
                <select value={f.hod} onChange={(e) => setFilter({ hod: e.target.value })}>
                  <option value="">All ({data.facets.hods.length})</option>
                  {data.facets.hods.map((v) => <option key={v} value={v}>{v}</option>)}
                </select>
              </Field>
              <Field label="Location">
                <select value={f.location} onChange={(e) => setFilter({ location: e.target.value })}>
                  <option value="">All ({data.facets.locations.length})</option>
                  {data.facets.locations.map((v) => <option key={v} value={v}>{v}</option>)}
                </select>
              </Field>
              <Field label="Employee Status">
                <select value={f.status} onChange={(e) => setFilter({ status: e.target.value })}>
                  <option value="ACTIVE">Active / Live ({data.kpis.active_employees})</option>
                  <option value="INACTIVE">Inactive ({data.kpis.inactive_employees})</option>
                  <option value="ALL">All ({data.kpis.total_employees})</option>
                  {data.facets.statuses.map((st) => <option key={st} value={st}>{st}</option>)}
                </select>
              </Field>
            </FilterGrid>
            {anyDirFilter && (
              <button type="button" className="btn btn-ghost btn-small" onClick={() => setF(DEFAULT_FILTERS)}>
                Clear filters
              </button>
            )}
          </Card>

          <Card title={`Employee Directory (${data.pagination.total} matching)`}>
            {data.employees.length === 0 ? (
              <div className="empty"><span>No Pocket HRMS employees match the current filters.</span></div>
            ) : (
              <>
                <div className="table-wrap">
                  <table className="data-table">
                    <thead>
                      <tr>
                        {[
                          ["code", "Employee Code"],
                          ["name", "Employee Name"],
                          ["department", "Department"],
                          ["designation", "Designation"],
                          ["hod_name", "HOD"],
                          ["reporting_manager", "Reporting Manager"],
                          ["location", "Location"],
                          ["emp_status", "Status"],
                        ].map(([col, label]) => {
                          const on = f.sort_by === col;
                          return (
                            <th key={col}>
                              <button type="button" className={`th-sort${on ? " on" : ""}`} onClick={() => toggleSort(col)}>
                                {label}
                                <span className="th-arrow" aria-hidden="true">{on ? (f.sort_dir === "asc" ? "▲" : "▼") : "↕"}</span>
                              </button>
                            </th>
                          );
                        })}
                        <th>Profile</th>
                      </tr>
                    </thead>
                    <tbody>
                      {data.employees.map((e) => (
                        <tr key={e.code}>
                          <td>{e.code}</td>
                          <td>
                            <button type="button" className="link" onClick={() => setSelectedCode(e.code)}>
                              {e.name}
                            </button>
                          </td>
                          <td>{valOrDash(e.department)}</td>
                          <td>{valOrDash(e.designation)}</td>
                          <td>{e.hod_name ? e.hod_name : e.routing_hod
                            ? <span title="Not in Pocket HRMS - from the Module 1 routing master">{e.routing_hod} <span className="muted small">(routing master)</span></span>
                            : "—"}</td>
                          <td>{e.reporting_manager ? <>{e.reporting_manager}{e.reporting_manager_source === "local_routing_master" &&
                            <span className="muted small"> (routing master)</span>}</> : "—"}</td>
                          <td>{valOrDash(e.location)}</td>
                          <td>
                            <Badge kind={e.is_active ? "ok" : "warn"}>{e.emp_status}</Badge>
                          </td>
                          <td>
                            <button type="button" className="btn btn-ghost btn-small" onClick={() => setSelectedCode(e.code)}>
                              View
                            </button>
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
                <div className="dt-pager">
                  <span>
                    Page {data.pagination.page} of {data.pagination.total_pages} · {data.pagination.total} total
                  </span>
                  <button
                    type="button"
                    className="btn btn-ghost btn-small"
                    disabled={data.pagination.page <= 1}
                    onClick={() => setF((prev) => ({ ...prev, page: prev.page - 1 }))}
                  >
                    ‹ Previous
                  </button>
                  <button
                    type="button"
                    className="btn btn-ghost btn-small"
                    disabled={data.pagination.page >= data.pagination.total_pages}
                    onClick={() => setF((prev) => ({ ...prev, page: prev.page + 1 }))}
                  >
                    Next ›
                  </button>
                </div>
              </>
            )}
          </Card>
        </>
      )}

      {tab === "attendance" && (
        <>
          <Card title="Attendance Filters">
            <div className="filter-grid">
              <Field label="Search">
                <input className="search" placeholder="Code, name, dept…" value={attQuery} onChange={(e) => setAttQuery(e.target.value)} />
              </Field>
              <Field label="Department">
                <select value={attDept} onChange={(e) => setAttDept(e.target.value)}>
                  <option value="">All</option>
                  {data.facets.departments.map((v) => <option key={v} value={v}>{v}</option>)}
                </select>
              </Field>
              <Field label="Location">
                <select value={attLoc} onChange={(e) => setAttLoc(e.target.value)}>
                  <option value="">All</option>
                  {data.facets.locations.map((v) => <option key={v} value={v}>{v}</option>)}
                </select>
              </Field>
              <Field label="Punch State">
                <select value={attPunch} onChange={(e) => setAttPunch(e.target.value)}>
                  <option value="">All</option>
                  <option value="PUNCHED">Punched (Both)</option>
                  <option value="SINGLE_PUNCH_OUT_MISSING">Single Punch (Out unswiped)</option>
                  <option value="SINGLE_PUNCH_IN_MISSING">Single Punch (In unswiped)</option>
                  <option value="NO_PUNCH">No Punch</option>
                </select>
              </Field>
            </div>
            {(attQuery || attDept || attLoc || attPunch) && (
              <button type="button" className="btn btn-ghost btn-small" onClick={() => { setAttQuery(""); setAttDept(""); setAttLoc(""); setAttPunch(""); }}>
                Clear filters
              </button>
            )}
          </Card>

          {att.loading && !att.data && <Loading />}
          {att.error && <ErrorNotice error={att.error} />}
          {att.data && (
            <>
              <div className="kpi-grid kpi-grid-4">
                <KpiCard label="Attendance Records" value={att.data.summary.total_records} tone="info" />
                <KpiCard label="Punched (Both)" value={att.data.summary.punched} tone="ok" />
                <KpiCard label="Single Punch (Unswiped)" value={att.data.summary.single_punch} tone="warn" />
                <KpiCard
                  label="Missing / Unmatched"
                  value={`${att.data.summary.missing_active_employees} / ${att.data.summary.unmatched}`}
                  tone={att.data.summary.unmatched > 0 ? "warn" : undefined}
                  hint={`${att.data.summary.no_punch} no-punch records`}
                />
              </div>

              {att.data.records_truncated && (
                <Notice kind="info">
                  Showing the first {att.data.records.length.toLocaleString("en-IN")} of {att.data.summary.total_records.toLocaleString("en-IN")} records
                  (the counts above include all of them). Narrow the date range or the filters to see the rest.
                </Notice>
              )}
              {att.data.unmatched_records.length > 0 && (
                <Notice kind="warn">
                  {att.data.unmatched_records.length} attendance record(s) have an EmployeeCode not found in Pocket HRMS Employee Master:{" "}
                  {att.data.unmatched_records.slice(0, 10).map((r) => r.employee_code).join(", ")}. Run Employee sync to reconcile.
                </Notice>
              )}

              <Card title={`Attendance (${formatDate(att.data.from_date)} to ${formatDate(att.data.to_date)})`}>
                <DataTable<StaffAttendanceRow>
                  rows={att.data.records}
                  rowKey={(r) => `${r.employee_code}-${r.attendance_date}`}
                  search
                  exportName={`PocketHRMS_Attendance_${att.data.from_date}_${att.data.to_date}`}
                  pageSize={50}
                  empty="No Pocket HRMS attendance records synced for this date range."
                  columns={[
                    { header: "Code", render: (r) => r.employee_code },
                    {
                      header: "Employee Name",
                      render: (r) => r.is_matched
                        ? <button type="button" className="link" onClick={() => setSelectedCode(r.employee_code)}>{valOrDash(r.employee_name)}</button>
                        : <span>{valOrDash(r.employee_name)} <Badge kind="warn">Unmatched</Badge></span>,
                      value: (r) => r.employee_name ?? r.employee_code,
                    },
                    { header: "Department", render: (r) => valOrDash(r.department) },
                    { header: "Date", render: (r) => formatDate(r.attendance_date), value: (r) => r.attendance_date },
                    { header: "In Time", render: (r) => valOrDash(r.in_raw) },
                    { header: "Out Time", render: (r) => valOrDash(r.out_raw) },
                    { header: "Late", render: (r) => valOrDash(r.late_time) },
                    { header: "Working Hrs", render: (r) => valOrDash(r.total_working_hrs) },
                    { header: "Punch State", render: (r) => <PunchBadge state={r.punch_state} />, value: (r) => r.punch_state },
                    { header: "HR Status", render: (r) => valOrDash(r.hr_status) },
                  ]}
                />
              </Card>

              {att.data.missing_employees.length > 0 && (
                <Card title={`Active Employees Missing Attendance (${att.data.missing_employees.length})`}>
                  <DataTable
                    rows={att.data.missing_employees}
                    rowKey={(e) => e.code}
                    search
                    pageSize={25}
                    columns={[
                      { header: "Code", render: (e) => e.code },
                      {
                        header: "Name",
                        render: (e) => <button type="button" className="link" onClick={() => setSelectedCode(e.code)}>{e.name}</button>,
                        value: (e) => e.name,
                      },
                      { header: "Department", render: (e) => valOrDash(e.department) },
                      { header: "Designation", render: (e) => valOrDash(e.designation) },
                      { header: "Location", render: (e) => valOrDash(e.location) },
                      { header: "HOD", render: (e) => valOrDash(e.hod_name) },
                    ]}
                  />
                </Card>
              )}
            </>
          )}
        </>
      )}

      {tab === "sync" && (
        <Card title="Pocket HRMS Synchronization Runs">
          <DataTable
            rows={data.sync.recent_runs}
            rowKey={(r) => String(r.id)}
            pageSize={15}
            empty="No synchronization runs recorded yet."
            columns={[
              { header: "Type", render: (r) => r.sync_type },
              { header: "Range", render: (r) => (r.target_from ? `${r.target_from} → ${r.target_to ?? r.target_from}` : "Full Master") },
              {
                header: "Status",
                render: (r) => <Badge kind={r.status === "SUCCESS" ? "ok" : r.status === "FAILED" ? "fail" : "info"}>{r.status}</Badge>,
                value: (r) => r.status,
              },
              { header: "Fetched", render: (r) => r.records_fetched },
              { header: "Added / Updated / Unchanged", render: (r) => `${r.records_inserted} / ${r.records_updated} / ${r.records_unchanged}` },
              { header: "Dup / Partial / Unmatched", render: (r) => `${r.duplicates_skipped} / ${r.partial_skipped} / ${r.unmatched_count}` },
              { header: "By", render: (r) => r.triggered_by },
              { header: "Started", render: (r) => formatDateTime(r.started_at), value: (r) => r.started_at },
              { header: "Error", render: (r) => valOrDash(r.error_message) },
            ]}
          />
        </Card>
      )}
    </>
  );
}
