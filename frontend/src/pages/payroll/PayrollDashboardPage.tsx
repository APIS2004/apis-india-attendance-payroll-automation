import { useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { api } from "../../api/client";
import { useAction, useApi } from "../../api/useApi";
import { useAuth } from "../../auth/AuthContext";
import { ActionMessages, Badge, Card, DataTable, ErrorNotice, Field, KpiCard, Loading, Notice, PageHeader } from "../../components/ui";
import { PolicyBadge, RunBadge, rupees, when, type Run } from "./common";

interface Overview {
  policy: { approved: boolean; version: number; approved_by: string | null; approved_at: string | null;
    approval_reference: string | null; cutoff_day: number; payslips_enabled: boolean; auto_send: boolean;
    approvers: { step: string; usernames: string[] }[] };
  master: { employees: number; active: number; monthly_ctc: number; no_email: number; no_bank: number; no_pan: number;
    pocket_without_master: number | null; last_change: string | null };
  runs: Run[];
}

function nextMonth(runs: Run[]): string {
  const now = new Date();
  const prev = new Date(now.getFullYear(), now.getMonth() - 1, 1);
  const def = `${prev.getFullYear()}-${String(prev.getMonth() + 1).padStart(2, "0")}`;
  const taken = new Set(runs.map((r) => r.month));
  if (!taken.has(def)) return def;
  const cur = `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, "0")}`;
  return taken.has(cur) ? "" : cur;
}

/** Module 4 home: policy status, salary-master readiness, runs by month, start a month. */
export function PayrollDashboardPage() {
  const { data, error, loading, reload } = useApi<Overview>("/v1/payroll/overview");
  const { hasPermission } = useAuth();
  const canRun = hasPermission("RUN_PAYROLL");
  const nav = useNavigate();
  const act = useAction();
  const [month, setMonth] = useState<string | null>(null);

  if (loading && !data) return <><PageHeader title="Payroll dashboard" subtitle="Module 4" /><Loading lines={4} /></>;
  if (error) return <><PageHeader title="Payroll dashboard" subtitle="Module 4" /><ErrorNotice error={error} /></>;
  if (!data) return null;
  const { policy, master, runs } = data;
  const latest = runs[0];
  const chosen = month ?? nextMonth(runs);

  const readiness: { ok: boolean | null; label: string; detail: string; to?: string }[] = [
    { ok: master.active > 0, label: "Salary master", detail: master.active ? `${master.active} active employees · monthly CTC ${rupees(master.monthly_ctc)}` : "Import the HO salary sheet", to: "/payroll/master" },
    { ok: master.active > 0 && !master.no_email, label: "Employee emails", detail: master.no_email ? `${master.no_email} without an email address (their payslip cannot be sent)` : "Everyone has an email address", to: "/payroll/master" },
    { ok: master.active > 0 && !master.no_bank && !master.no_pan, label: "Bank and PAN", detail: `${master.no_bank} without bank / IFSC · ${master.no_pan} without PAN`, to: "/payroll/master" },
    { ok: policy.approved ? true : null, label: "Payroll policy", detail: policy.approved ? `Version ${policy.version} approved by ${policy.approved_by} (${policy.approval_reference ?? "no reference"})` : `Version ${policy.version} is a draft: cut-off, LOP rules and approvers await APIS approval. Payslips are DRAFT and are not sent to employees.`, to: "/payroll/policy" },
  ];
  if (master.pocket_without_master) {
    readiness.push({ ok: false, label: "Pocket HRMS staff without salary", detail: `${master.pocket_without_master} active Pocket HRMS employees are not in the salary master`, to: "/payroll/master" });
  }

  const start = () => act.run(() => api.post<Run>("/v1/payroll/runs", { month: chosen }), (r) => {
    reload();
    nav(`/payroll/run?id=${r.id}`);
    return `Payroll for ${r.month_name} prepared for ${r.totals.employees ?? 0} employees.`;
  });

  return (
    <>
      <PageHeader title="Payroll dashboard" subtitle={<>Module 4 · salary structures and statutory rules from the HO salary sheet (FY 2026-27) · <PolicyBadge approved={policy.approved} /></>} />
      {!policy.approved && (
        <Notice kind="warn">
          The payroll policy is a <strong>draft</strong> until APIS approves it. You can prepare and check payroll now; payslips carry a
          DRAFT mark and are <strong>not</strong> shared with employees. <Link to="/payroll/policy">Payroll policy</Link>
        </Notice>
      )}
      <div className="kpi-grid kpi-grid-4">
        <KpiCard label="Active employees" value={master.active} hint={`${master.employees} in the salary master`} />
        <KpiCard label="Monthly CTC" value={rupees(master.monthly_ctc)} tone="brand" hint="fixed, from the salary master" />
        <KpiCard label={latest ? `Net pay · ${latest.month_name}` : "Net pay"} value={latest ? rupees(latest.totals.amounts?.net_pay) : "—"}
          hint={latest ? <RunBadge status={latest.status} /> : "no run yet"} />
        <KpiCard label="Checks to clear" value={latest ? (latest.totals.errors ?? 0) : "—"} tone={latest?.totals.errors ? "fail" : "ok"}
          hint={latest ? `${Object.values(latest.totals.checks ?? {}).reduce((a, b) => a + b, 0)} notes in the latest run` : undefined} />
      </div>

      <div className="grid-2">
        <Card title="Ready for payroll?">
          <ul className="readiness">
            {readiness.map((r) => (
              <li key={r.label}>
                <Badge kind={r.ok === null ? "warn" : r.ok ? "ok" : "fail"}>{r.ok === null ? "Awaiting APIS" : r.ok ? "Ready" : "To do"}</Badge>
                <span><strong>{r.label}</strong><span className="muted small"> — {r.detail}</span>{r.to && <> · <Link to={r.to}>open</Link></>}</span>
              </li>
            ))}
          </ul>
        </Card>
        <Card title="Prepare a month">
          {canRun ? (
            <>
              <p className="small muted">
                Payroll uses the salary master, this month's attendance (LOP from Head Office and Field Sales days
                {policy.cutoff_day ? `, up to day ${policy.cutoff_day}` : ""}) and the inputs you enter (TDS, variable, arrears, loans).
              </p>
              <div className="pay-inline">
                <Field label="Month"><input type="month" value={chosen} onChange={(e) => setMonth(e.target.value)} /></Field>
                <button type="button" className="btn btn-primary" disabled={act.busy || !chosen || !master.active || runs.some((r) => r.month === chosen)} onClick={start}>
                  {act.busy ? "Preparing…" : "Prepare payroll"}
                </button>
              </div>
              {chosen && runs.some((r) => r.month === chosen) && <p className="small muted">This month already has a run: open it below.</p>}
              {!chosen && <p className="small muted">The last two months already have runs: pick another month.</p>}
              <ActionMessages error={act.error} message={act.message} />
            </>
          ) : <p className="muted small">Preparing payroll needs the Payroll Officer or Administrator role.</p>}
        </Card>
      </div>

      <Card title="Payroll runs">
        <DataTable rows={runs} rowKey={(r) => String(r.id)} pageSize={12} empty="No payroll prepared yet."
          columns={[
            { header: "Month", render: (r) => <Link to={`/payroll/run?id=${r.id}`}>{r.month_name}</Link>, value: (r) => r.month },
            { header: "Status", render: (r) => <RunBadge status={r.status} />, value: (r) => r.status },
            { header: "Employees", render: (r) => r.totals.employees ?? 0, value: (r) => r.totals.employees ?? 0 },
            { header: "Gross", render: (r) => rupees((r.totals.amounts?.gross_earned ?? 0) + (r.totals.amounts?.reimbursement_earned ?? 0)), value: (r) => r.totals.amounts?.gross_earned ?? 0 },
            { header: "Deductions", render: (r) => rupees(r.totals.amounts?.total_deductions), value: (r) => r.totals.amounts?.total_deductions ?? 0 },
            { header: "Net pay", render: (r) => <strong>{rupees(r.totals.amounts?.net_pay)}</strong>, value: (r) => r.totals.amounts?.net_pay ?? 0 },
            { header: "Errors", render: (r) => (r.totals.errors ? <Badge kind="fail">{r.totals.errors}</Badge> : "0"), value: (r) => r.totals.errors ?? 0 },
            { header: "Policy", render: (r) => (r.policy_approved ? `v${r.policy_version}` : <Badge kind="warn">v{r.policy_version} draft</Badge>), value: (r) => r.policy_version },
            { header: "Payslips", render: (r) => {
                const p = r.payslips ?? {};
                const sent = (p.SENT ?? 0) + (p.SAVED ?? 0) + (p.TEST ?? 0);
                return r.status === "LOCKED" ? <Link to={`/payroll/payslips?id=${r.id}`}>{sent} shared{p.PENDING ? ` · ${p.PENDING} pending` : ""}</Link> : <span className="muted">after lock</span>;
              }, sortable: false },
            { header: "Last step", render: (r) => when(r.locked_at ?? r.approved_at ?? r.submitted_at ?? r.calculated_at), value: (r) => r.calculated_at ?? "" },
          ]} />
      </Card>
    </>
  );
}
