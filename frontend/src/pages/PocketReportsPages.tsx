// Phase P12: more Pocket HRMS data, read-only. Latest salary (VIEW_PAYROLL), timesheets & projects, expense claims
// (VIEW_PAYROLL). Live reports are fetched by the server on request and are not stored; column names are Pocket HRMS's own.
import { useMemo, useState } from "react";
import { api } from "../api/client";
import { useAction, useApi, withQuery } from "../api/useApi";
import { ActionMessages, Card, DataTable, ErrorNotice, Field, KpiCard, Loading, Notice, PageHeader, Toolbar, type Column } from "../components/ui";
import { formatDateTime } from "../format";

type Cell = string | number | boolean | null;
interface LiveTable { columns: string[]; rows: Record<string, Cell>[]; total: number; truncated: boolean }

const inr = new Intl.NumberFormat("en-IN", { style: "currency", currency: "INR", maximumFractionDigits: 0 });
const money = (v: number | null | undefined) => (v === null || v === undefined ? "—" : inr.format(v));
const isoToday = () => new Date(Date.now() + 5.5 * 3600 * 1000).toISOString().slice(0, 10);
const isoDaysAgo = (d: number) => new Date(Date.now() + 5.5 * 3600 * 1000 - d * 86400 * 1000).toISOString().slice(0, 10);

/** Any Pocket HRMS table, with its own column names (nothing renamed). */
function LiveTableView({ data, name, empty }: { data: LiveTable; name: string; empty: string }) {
  const columns: Column<Record<string, Cell>>[] = useMemo(() => data.columns.map((c) => ({
    header: c, render: (r) => (r[c] === null || r[c] === undefined || r[c] === "" ? "—" : String(r[c])),
    value: (r) => (typeof r[c] === "number" ? (r[c] as number) : r[c] === null || r[c] === undefined ? "" : String(r[c])),
  })), [data.columns]);
  return (
    <>
      {data.truncated && <Notice kind="warn">Showing the first {data.rows.length} of {data.total} rows; narrow the filters.</Notice>}
      <DataTable rows={data.rows} rowKey={(r) => JSON.stringify(r)} columns={columns} search pageSize={25} exportName={name} empty={empty} />
    </>
  );
}

// ------------------------------------------------------------------ Latest salary (Module 4 groundwork)
interface SalaryRow { code: string; name: string | null; department: string; category: string | null; net_pay: number | null;
  gross: number | null; total_deductions: number | null; has_payroll: boolean; fetched_at: string; fetched_by: string }
interface Salaries { month: string; months: string[]; employees: SalaryRow[]; with_payroll: number; without_payroll: number;
  totals: { net_pay: number; gross: number; total_deductions: number };
  by_department: { department: string; employees: number; net_pay: number; gross: number; total_deductions: number }[];
  source: string; active_employees: number }

export function PayrollSalaryPage() {
  const [month, setMonth] = useState<string>("");
  const data = useApi<Salaries>(withQuery("/v1/payroll/salaries", { month: month || undefined }));
  const { busy, error, message, run } = useAction();
  const [codes, setCodes] = useState("");
  const [dept, setDept] = useState("");
  const d = data.data;

  async function refresh() {
    const list = codes.split(/[\s,;]+/).map((c) => c.trim()).filter(Boolean);
    const res = await run(() => api.post<{ status: string; records_fetched: number; partial_skipped: number }>("/v1/payroll/salaries/refresh",
      { codes: list, department: dept || null }),
      (r) => `Fetched ${r.records_fetched} employee(s)${r.partial_skipped ? `, ${r.partial_skipped} failed` : ""}.`);
    if (res) data.reload();
  }

  return (
    <>
      <PageHeader title="Latest salary (Pocket HRMS)" subtitle="Module 4 groundwork · net pay, gross and total deductions of the latest processed payroll" />
      <Notice kind="info">Figures come from Pocket HRMS as processed there: this application does not calculate pay. Only users with the
        payroll permission see this page; every view and refresh is recorded in the audit log. Bank, identity and payslip details
        are never fetched.</Notice>
      <Card title="Fetch from Pocket HRMS">
        <Toolbar>
          <Field label="Employee codes" hint="comma or space separated, up to 200">
            <input value={codes} onChange={(e) => setCodes(e.target.value)} placeholder="HO0001, HO0002" />
          </Field>
          <Field label="or a whole department"><input value={dept} onChange={(e) => setDept(e.target.value)} placeholder="Finance" /></Field>
          <button type="button" className="btn btn-primary btn-small" disabled={busy || (!codes.trim() && !dept.trim())}
            onClick={() => void refresh()}>{busy ? "Fetching…" : "Fetch now"}</button>
        </Toolbar>
        <p className="muted small">The whole company: run <code>python main.py pocket-salary</code> on the server once a month after payroll
          is processed (one call per employee, about 10–20 minutes).</p>
        <ActionMessages error={error} message={message} />
      </Card>
      {data.error && <ErrorNotice error={data.error} />}
      {data.loading && !d && <Loading lines={4} />}
      {d && (
        <>
          <Toolbar>
            <Field label="Fetched in">
              <select value={month || d.month} onChange={(e) => setMonth(e.target.value)}>
                {(d.months.length ? d.months : [d.month]).map((m) => <option key={m} value={m}>{m}</option>)}
              </select>
            </Field>
          </Toolbar>
          <div className="kpi-grid kpi-grid-4">
            <KpiCard label="With processed payroll" value={d.with_payroll} hint={`of ${d.active_employees} active employees`} tone="info" />
            <KpiCard label="Gross" value={money(d.totals.gross)} />
            <KpiCard label="Total deductions" value={money(d.totals.total_deductions)} />
            <KpiCard label="Net pay" value={money(d.totals.net_pay)} tone="ok" />
          </div>
          {d.without_payroll > 0 && <Notice kind="warn">{d.without_payroll} employee(s) have no processed payroll in Pocket HRMS yet.</Notice>}
          <Card title="By department">
            <DataTable rows={d.by_department} rowKey={(r) => r.department} exportName={`salary-by-department-${d.month}`} empty="Nothing fetched yet."
              columns={[
                { header: "Department", render: (r) => r.department }, { header: "Employees", render: (r) => r.employees, value: (r) => r.employees },
                { header: "Gross", render: (r) => money(r.gross), value: (r) => r.gross },
                { header: "Deductions", render: (r) => money(r.total_deductions), value: (r) => r.total_deductions },
                { header: "Net pay", render: (r) => money(r.net_pay), value: (r) => r.net_pay },
              ]} />
          </Card>
          <Card title="Employees">
            <DataTable rows={d.employees} rowKey={(r) => r.code} search pageSize={25} exportName={`salary-${d.month}`} empty="Nothing fetched yet."
              columns={[
                { header: "Code", render: (r) => r.code }, { header: "Name", render: (r) => r.name ?? "—" },
                { header: "Department", render: (r) => r.department },
                { header: "Gross", render: (r) => (r.has_payroll ? money(r.gross) : "no payroll yet"), value: (r) => r.gross ?? -1 },
                { header: "Deductions", render: (r) => money(r.total_deductions), value: (r) => r.total_deductions ?? -1 },
                { header: "Net pay", render: (r) => money(r.net_pay), value: (r) => r.net_pay ?? -1 },
                { header: "Fetched", render: (r) => `${formatDateTime(r.fetched_at)} · ${r.fetched_by}`, value: (r) => r.fetched_at },
              ]} />
          </Card>
          <p className="muted small">Source: {d.source}.</p>
        </>
      )}
    </>
  );
}

// ------------------------------------------------------------------ Timesheets & projects
interface Timesheets extends LiveTable { from: string; to: string; hours_by_project: { project: string; hours: number }[] }

export function TimesheetsPage() {
  const [tab, setTab] = useState<"timesheets" | "projects" | "clients">("timesheets");
  const [from, setFrom] = useState(isoDaysAgo(6));
  const [to, setTo] = useState(isoToday());
  const [emp, setEmp] = useState("");
  const [status, setStatus] = useState("");
  const ts = useApi<Timesheets>(tab === "timesheets"
    ? withQuery("/v1/reports/timesheets", { from_date: from, to_date: to, employee_code: emp || undefined, status: status || undefined }) : null);
  const projects = useApi<LiveTable>(tab === "projects" ? "/v1/reports/projects" : null);
  const clients = useApi<LiveTable>(tab === "clients" ? "/v1/reports/clients" : null);
  const cur = tab === "timesheets" ? ts : tab === "projects" ? projects : clients;
  return (
    <>
      <PageHeader title="Timesheets & projects" subtitle="Live from Pocket HRMS · read-only, not stored" />
      <div className="seg" role="tablist" aria-label="Report" style={{ marginBottom: "1rem" }}>
        {(["timesheets", "projects", "clients"] as const).map((t) => (
          <button key={t} type="button" role="tab" aria-selected={tab === t} className={tab === t ? "on" : ""} onClick={() => setTab(t)}>
            {t === "timesheets" ? "Timesheets" : t === "projects" ? "Projects" : "Clients"}</button>
        ))}
      </div>
      {tab === "timesheets" && (
        <Toolbar>
          <Field label="From"><input type="date" value={from} onChange={(e) => setFrom(e.target.value)} /></Field>
          <Field label="To" hint="at most 60 days"><input type="date" value={to} onChange={(e) => setTo(e.target.value)} /></Field>
          <Field label="Employee code"><input value={emp} onChange={(e) => setEmp(e.target.value)} /></Field>
          <Field label="Approval status">
            <select value={status} onChange={(e) => setStatus(e.target.value)}>
              <option value="">All</option><option>Pending</option><option>Approved</option><option>Rejected</option>
            </select>
          </Field>
        </Toolbar>
      )}
      {cur.error && <ErrorNotice error={cur.error} />}
      {cur.loading && !cur.data && <Loading lines={4} />}
      {tab === "timesheets" && ts.data && (
        <>
          {ts.data.hours_by_project.length > 0 && (
            <Card title="Hours by project">
              <DataTable rows={ts.data.hours_by_project} rowKey={(r) => r.project} exportName="timesheet-hours-by-project" columns={[
                { header: "Project", render: (r) => r.project }, { header: "Hours", render: (r) => r.hours.toFixed(2), value: (r) => r.hours },
              ]} />
            </Card>
          )}
          <Card title={`Entries ${ts.data.from} – ${ts.data.to}`}>
            <LiveTableView data={ts.data} name={`timesheets-${ts.data.from}-${ts.data.to}`} empty="No timesheet entries in this period." />
          </Card>
        </>
      )}
      {tab === "projects" && projects.data && <Card title="Projects"><LiveTableView data={projects.data} name="projects" empty="No projects." /></Card>}
      {tab === "clients" && clients.data && <Card title="Clients"><LiveTableView data={clients.data} name="clients" empty="No clients." /></Card>}
    </>
  );
}

// ------------------------------------------------------------------ Expense claims
export function ExpensesPage() {
  const [from, setFrom] = useState(isoDaysAgo(30));
  const [to, setTo] = useState(isoToday());
  const [status, setStatus] = useState("All");
  const data = useApi<LiveTable & { from: string; to: string }>(withQuery("/v1/reports/expenses", { from_date: from, to_date: to, status }));
  return (
    <>
      <PageHeader title="Expense claims" subtitle="Live from Pocket HRMS HR expense report · read-only, not stored" />
      <Toolbar>
        <Field label="From"><input type="date" value={from} onChange={(e) => setFrom(e.target.value)} /></Field>
        <Field label="To"><input type="date" value={to} onChange={(e) => setTo(e.target.value)} /></Field>
        <Field label="Claim status">
          <select value={status} onChange={(e) => setStatus(e.target.value)}>
            <option>All</option><option>Pending</option><option>Approved</option><option>Rejected</option>
          </select>
        </Field>
      </Toolbar>
      {data.error && <ErrorNotice error={data.error} />}
      {data.loading && !data.data && <Loading lines={4} />}
      {data.data && (
        <Card title={`Claims ${data.data.from} – ${data.data.to}`}>
          <LiveTableView data={data.data} name={`expenses-${data.data.from}-${data.data.to}`} empty="No expense claims in this period." />
        </Card>
      )}
    </>
  );
}

// ------------------------------------------------------------------ Payroll check (P13)
interface CheckRow { code: string; name: string | null; department: string | null; category: string | null; active: boolean;
  last_working_date: string | null; days_recorded: number; attendance: Record<string, number>; sales_attendance: Record<string, number>;
  gross: number | null; net_pay: number | null; total_deductions: number | null; has_payroll: boolean; previous_gross: number | null;
  gross_change: number | null; checks: string[] }
interface PayrollCheck { month: string; days_in_month: number; head_office_days: number; field_sales_days: number;
  salary_month: string | null; previous_salary_month: string | null; salary_months: string[]; employees: CheckRow[];
  checks: Record<string, number>; check_labels: Record<string, string>; to_check: number; note: string }

const prevMonth = () => { const d = new Date(Date.now() + 5.5 * 3600 * 1000); d.setUTCDate(1); d.setUTCMonth(d.getUTCMonth() - 1); return d.toISOString().slice(0, 7); };
const attText = (a: Record<string, number>) => Object.entries(a).map(([k, v]) => `${k.replace(/_/g, " ").toLowerCase()} ${v}`).join(", ") || "—";

export function PayrollCheckPage() {
  const [month, setMonth] = useState(prevMonth());
  const [salaryMonth, setSalaryMonth] = useState("");
  const [only, setOnly] = useState("");
  const data = useApi<PayrollCheck>(withQuery("/v1/payroll/check", { month, salary_month: salaryMonth || undefined }));
  const d = data.data;
  const rows = (d?.employees ?? []).filter((r) => (only === "__any" ? r.checks.length > 0 : !only || r.checks.includes(only)));
  return (
    <>
      <PageHeader title="Payroll check" subtitle="Attendance (Modules 1 and 2) next to what Pocket HRMS paid · facts only, nothing is calculated" />
      <Toolbar>
        <Field label="Attendance month"><input type="month" value={month} onChange={(e) => setMonth(e.target.value)} /></Field>
        <Field label="Salary snapshot" hint="fetched in month (Latest salary page)">
          <select value={salaryMonth || d?.salary_month || ""} onChange={(e) => setSalaryMonth(e.target.value)}>
            {(d?.salary_months.length ? d.salary_months : [""]).map((m) => <option key={m} value={m}>{m || "none fetched yet"}</option>)}
          </select>
        </Field>
        <Field label="Show">
          <select value={only} onChange={(e) => setOnly(e.target.value)}>
            <option value="">Everyone</option><option value="__any">Only "to check"</option>
            {d && Object.entries(d.check_labels).map(([k, l]) => <option key={k} value={k}>{l}</option>)}
          </select>
        </Field>
      </Toolbar>
      {data.error && <ErrorNotice error={data.error} />}
      {data.loading && !d && <Loading lines={4} />}
      {d && (
        <>
          <div className="kpi-grid kpi-grid-4">
            <KpiCard label="To check" value={d.to_check} tone={d.to_check ? "warn" : "ok"} hint={`of ${d.employees.length} people`} />
            <KpiCard label="Head Office days recorded" value={d.head_office_days} hint={`of ${d.days_in_month} days`} />
            <KpiCard label="Field Sales days recorded" value={d.field_sales_days} hint={`of ${d.days_in_month} days`} />
            <KpiCard label="Salary snapshot" value={d.salary_month ?? "—"} hint={d.previous_salary_month ? `compared with ${d.previous_salary_month}` : "no earlier snapshot"} />
          </div>
          {!d.salary_month && <Notice kind="warn">No salary fetched from Pocket HRMS yet: run <code>python main.py pocket-salary</code> on the server after payroll is processed.</Notice>}
          {Object.keys(d.checks).length > 0 && (
            <Card title="What to check">
              <ul className="plain-list">{Object.entries(d.checks).map(([k, n]) => (
                <li key={k}><button type="button" className="chip" onClick={() => setOnly(k)}>{d.check_labels[k]}: {n}</button></li>))}</ul>
            </Card>
          )}
          <Card title={`Employees · ${d.month}`}>
            <DataTable rows={rows} rowKey={(r) => r.code} search pageSize={25} exportName={`payroll-check-${d.month}`} empty="Nobody matches."
              columns={[
                { header: "Code", render: (r) => r.code }, { header: "Name", render: (r) => r.name ?? "—" },
                { header: "Department", render: (r) => r.department ?? "—" },
                { header: "Days recorded", render: (r) => r.days_recorded, value: (r) => r.days_recorded },
                { header: "Head Office attendance", render: (r) => attText(r.attendance), value: (r) => attText(r.attendance) },
                { header: "Field Sales", render: (r) => attText(r.sales_attendance), value: (r) => attText(r.sales_attendance) },
                { header: "Gross", render: (r) => (r.has_payroll ? money(r.gross) : "no payroll"), value: (r) => r.gross ?? -1 },
                { header: "Change vs previous", render: (r) => (r.gross_change === null ? "—" : money(r.gross_change)), value: (r) => r.gross_change ?? 0 },
                { header: "To check", render: (r) => (r.checks.length ? r.checks.map((c) => d.check_labels[c]).join("; ") : "—"),
                  value: (r) => r.checks.join(",") },
              ]} />
          </Card>
          <p className="muted small">{d.note}</p>
        </>
      )}
    </>
  );
}
