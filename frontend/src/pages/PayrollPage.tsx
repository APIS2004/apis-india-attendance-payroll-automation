import { Link } from "react-router-dom";
import { useApi } from "../api/useApi";
import { useAuth } from "../auth/AuthContext";
import { Badge, ErrorNotice, Loading, Notice, PageHeader } from "../components/ui";

interface Readiness {
  workforce: { synced: boolean; total: number; active: number };
  attendance: null | { date: string };
  sync: { token_configured: boolean };
}

/** What payroll will need, and whether the application already has it. Nothing here calculates pay. */
const INPUTS: { key: string; label: string; detail: string; check: (r: Readiness) => boolean | null }[] = [
  { key: "master", label: "Employee master", detail: "Codes, joining and leaving dates, grade, department from Pocket HRMS (Module 3)",
    check: (r) => r.workforce.synced },
  { key: "attendance", label: "Monthly attendance", detail: "Present, half-day, leave, week-off and holiday days per employee (Module 1 / Module 2)",
    check: (r) => r.attendance !== null },
  { key: "sync", label: "Automatic synchronisation", detail: "Pocket HRMS: punches every 15 minutes (07:00-22:00 IST), employee master about hourly", check: (r) => r.sync.token_configured },
  { key: "structures", label: "Salary structures", detail: "Not available - to be provided and approved by APIS", check: () => null },
  { key: "statutory", label: "Statutory rules (PF, ESI, PT, TDS)", detail: "Not available - to be approved by APIS finance", check: () => null },
  { key: "policy", label: "Payroll policy and approvals", detail: "Cut-off dates, LOP rules, approvers - to be approved by APIS", check: () => null },
];

const PLANNED = ["Payroll dashboard", "Payroll month selection", "Attendance-based payroll inputs", "Employee-wise preparation",
  "Payroll exceptions and validation", "Review and approval workflow", "Payroll reports and export", "Processing history"];

export function PayrollPage() {
  const { data, error, loading } = useApi<Readiness>("/v1/command-centre");
  const { hasPermission } = useAuth();
  return (
    <>
      <PageHeader title="Payroll management" subtitle="Module 4 · pending configuration" />
      <Notice kind="info">
        Payroll processing is <strong>not active</strong>. No salary, statutory deduction or payslip is calculated, and none will be shown,
        until APIS provides and approves the salary structures, statutory rules and payroll policy.
      </Notice>
      {hasPermission("VIEW_PAYROLL") && (
        <Notice kind="ok">Pocket HRMS's own processed figures (net pay, gross, deductions) are available read-only on{" "}
          <Link to="/payroll/salary">Latest salary (Pocket HRMS)</Link>.</Notice>
      )}
      {loading && <Loading lines={3} />}
      {error && <ErrorNotice error={error} />}
      {data && (
        <section className="panel" aria-labelledby="ready-h">
          <div className="panel-head"><h2 id="ready-h">Data readiness</h2><span className="muted small">checked now</span></div>
          <ul className="readiness">
            {INPUTS.map((i) => {
              const ok = i.check(data);
              return (
                <li key={i.key}>
                  <Badge kind={ok === null ? "warn" : ok ? "ok" : "fail"}>{ok === null ? "Awaiting APIS" : ok ? "Available" : "Not yet"}</Badge>
                  <span><strong>{i.label}</strong><span className="muted small"> — {i.detail}</span></span>
                </li>
              );
            })}
          </ul>
          <p className="small muted">
            Employee and attendance data come from the shared workforce service (Staff &amp; Attendance), so payroll will use the same
            figures as the attendance reports. <Link to="/sync-centre">Sync centre</Link>
          </p>
        </section>
      )}
      <section className="panel" aria-labelledby="plan-h">
        <div className="panel-head"><h2 id="plan-h">Planned capabilities</h2><span className="muted small">after approval</span></div>
        <ul className="plain-list">{PLANNED.map((p) => <li key={p}>{p}</li>)}</ul>
      </section>
    </>
  );
}
