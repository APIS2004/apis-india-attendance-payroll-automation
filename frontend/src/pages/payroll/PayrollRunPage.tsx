import { useEffect, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { api, apiUrl } from "../../api/client";
import { useAction, useApi } from "../../api/useApi";
import { useAuth } from "../../auth/AuthContext";
import { useConfirm } from "../../components/feedback";
import { ActionMessages, Card, DataTable, ErrorNotice, Field, KpiCard, Loading, Notice, PageHeader, Toolbar } from "../../components/ui";
import {
  Amount, Checks, PolicyBadge, RunBadge, RunSteps, UploadForm, days, rupees, when,
  type Inputs, type LineDetail, type Run, type RunDetail,
} from "./common";

const ACTION_LABEL: Record<string, string> = {
  CREATED: "Run created", CALCULATED: "Calculated", INPUTS_CHANGED: "Inputs changed", INPUTS_IMPORTED: "Inputs imported",
  SUBMITTED: "Submitted for approval", APPROVED: "Approved", REJECTED: "Sent back", LOCKED: "Locked", PAYSLIPS_SENT: "Payslips shared",
  DELETED: "Deleted",
};

/** One payroll month: progress, totals, checks, employees, month inputs, approval and the trail. */
export function PayrollRunPage() {
  const [params, setParams] = useSearchParams();
  const runs = useApi<{ runs: Run[] }>("/v1/payroll/runs");
  const id = params.get("id") ?? (runs.data?.runs[0] ? String(runs.data.runs[0].id) : null);
  const detail = useApi<RunDetail>(id ? `/v1/payroll/runs/${id}` : null);
  const { hasPermission } = useAuth();
  const canRun = hasPermission("RUN_PAYROLL");
  const canApprove = hasPermission("APPROVE_PAYROLL");
  const act = useAction();
  const ask = useConfirm();
  const [only, setOnly] = useState("");
  const [open, setOpen] = useState<string | null>(null);
  const [comment, setComment] = useState("");

  const d = detail.data;
  const reload = () => { detail.reload(); runs.reload(); };

  if (runs.loading && !runs.data) return <><PageHeader title="Payroll run" /><Loading lines={4} /></>;
  if (runs.error) return <><PageHeader title="Payroll run" /><ErrorNotice error={runs.error} /></>;
  if (!runs.data?.runs.length) {
    return (
      <>
        <PageHeader title="Payroll run" />
        <Notice kind="info">No payroll prepared yet. Start a month on the <Link to="/payroll">Payroll dashboard</Link>.</Notice>
      </>
    );
  }

  const step = (path: string, success: string, body: object = {}) =>
    act.run(() => api.post<Run>(`/v1/payroll/runs/${id}/${path}`, body), () => { setComment(""); reload(); return success; });

  const lines = (d?.lines ?? []).filter((l) =>
    !only ? true : only === "__errors" ? l.checks.some((c) => c.level === "ERROR") : only === "__lop" ? l.lop_days > 0
      : l.checks.some((c) => c.code === only));
  const run = d?.run;
  const a = run?.totals.amounts ?? {};

  return (
    <>
      <PageHeader title={run ? `Payroll · ${run.month_name}` : "Payroll run"}
        subtitle={run && <><RunBadge status={run.status} /> <PolicyBadge approved={run.policy_approved} /> · attendance counted up to {run.attendance_to ?? "—"} · calculated {when(run.calculated_at)}</>}
        actions={run && <a className="btn btn-ghost" href={apiUrl(`/v1/payroll/runs/${run.id}/export`)}>Download Excel</a>} />
      <Toolbar>
        <Field label="Month">
          <select value={id ?? ""} onChange={(e) => { setParams({ id: e.target.value }); setOnly(""); }}>
            {runs.data.runs.map((r) => <option key={r.id} value={r.id}>{r.month_name} · {r.status.toLowerCase()}</option>)}
          </select>
        </Field>
        {d && (
          <Field label="Show">
            <select value={only} onChange={(e) => setOnly(e.target.value)}>
              <option value="">Everyone ({d.lines.length})</option>
              <option value="__errors">Errors to fix</option>
              <option value="__lop">With loss of pay</option>
              {Object.entries(d.check_counts).map(([k, n]) => <option key={k} value={k}>{d.check_labels[k]} ({n})</option>)}
            </select>
          </Field>
        )}
      </Toolbar>
      {detail.error && <ErrorNotice error={detail.error} />}
      {detail.loading && !d && <Loading lines={5} />}
      {d && run && (
        <>
          <RunSteps run={run} />
          {!run.policy_approved && (
            <Notice kind="warn">Calculated with payroll policy version {run.policy_version}, which APIS has not approved yet: payslips of this run stay DRAFT and are not shared.</Notice>
          )}
          <div className="kpi-grid kpi-grid-4">
            <KpiCard label="Employees" value={run.totals.employees ?? 0} hint={`${days(a.lop_days ?? 0)} LOP days in total`} />
            <KpiCard label="Gross pay" value={rupees((a.gross_earned ?? 0) + (a.reimbursement_earned ?? 0))} hint={`salary ${rupees(a.gross_earned)} + reimbursements ${rupees(a.reimbursement_earned)}`} />
            <KpiCard label="Deductions" value={rupees((a.total_deductions ?? 0) + (a.meal_voucher ?? 0))} hint={`TDS ${rupees(a.ded_tds)} · PF ${rupees(a.ded_pf)} · ESIC ${rupees(a.ded_esic)} · NPS ${rupees(a.ded_nps)}`} />
            <KpiCard label="Net pay (bank)" value={rupees(a.net_pay)} tone="brand" hint={`employer PF ${rupees(a.employer_pf)} · ESIC ${rupees(a.employer_esic)}`} />
          </div>

          <Card title="Next step">
            <ActionMessages error={act.error} message={act.message} />
            {run.status === "DRAFT" && (
              <>
                {(run.totals.errors ?? 0) > 0 && <Notice kind="fail">{run.totals.errors} error(s) must be fixed before the run can be submitted. <button type="button" className="link-btn" onClick={() => setOnly("__errors")}>Show them</button></Notice>}
                {(run.totals.attendance_without_salary_master_count ?? 0) > 0 && (
                  <Notice kind="warn">{run.totals.attendance_without_salary_master_count} people have attendance this month but no salary master row
                    ({run.totals.attendance_without_salary_master?.slice(0, 8).join(", ")}{(run.totals.attendance_without_salary_master_count ?? 0) > 8 ? "…" : ""}). <Link to="/payroll/master">Salary master</Link></Notice>
                )}
                {canRun ? (
                  <div className="pay-actions">
                    <button type="button" className="btn btn-ghost" disabled={act.busy} onClick={() => step("calculate", "Recalculated with the latest salary master, attendance and policy.")}>Recalculate</button>
                    <input type="text" placeholder="Note for the approver (optional)" value={comment} onChange={(e) => setComment(e.target.value)} maxLength={1000} />
                    <button type="button" className="btn btn-primary" disabled={act.busy || (run.totals.errors ?? 0) > 0}
                      onClick={() => step("submit", "Submitted for approval.", { comment })}>Submit for approval</button>
                    <button type="button" className="btn btn-danger" disabled={act.busy} onClick={async () => {
                      if (await ask({ title: `Delete the ${run.month_name} draft?`, message: "The month's inputs are removed too. The salary master is not changed.", danger: true, confirmLabel: "Delete draft" })) {
                        await act.run(() => api.delete(`/v1/payroll/runs/${run.id}`), () => { setParams({}); runs.reload(); return "Draft deleted."; });
                      }
                    }}>Delete draft</button>
                  </div>
                ) : <p className="muted small">Waiting for the payroll officer to submit.</p>}
                {canRun && (
                  <details className="small" style={{ marginTop: ".8rem" }}>
                    <summary>Import month inputs (TDS, variable, arrears, loans, paid days) from Excel</summary>
                    <p className="muted small">Columns: Employee Code, and any of Paid Days, LOP Adjustment, Variable, Arrear, TDS, Loan, Advance, Other Deductions, Remarks. The HO salary sheet itself can also be imported on the Salary master page with this month chosen.</p>
                    <UploadForm label="Inputs workbook" busy={act.busy} button="Import inputs" onSubmit={(form) =>
                      act.run(() => api.upload<{ applied: number; not_in_run: string[]; errors: string[] }>(`/v1/payroll/runs/${run.id}/inputs/import`, form),
                        (r) => { reload(); return `Inputs applied for ${r.applied} employees${r.not_in_run.length ? `; not in this run: ${r.not_in_run.join(", ")}` : ""}${r.errors.length ? `; ${r.errors.length} rows with errors` : ""}.`; })} />
                  </details>
                )}
              </>
            )}
            {run.status === "SUBMITTED" && (
              canApprove ? (
                <div className="pay-actions">
                  <input type="text" placeholder="Comment (required to send back)" value={comment} onChange={(e) => setComment(e.target.value)} maxLength={1000} />
                  <button type="button" className="btn btn-primary" disabled={act.busy} onClick={() => step("approve", "Approved.", { comment })}>Approve</button>
                  <button type="button" className="btn btn-ghost" disabled={act.busy || !comment.trim()} onClick={() => step("reject", "Sent back to draft.", { comment })}>Send back</button>
                  <span className="muted small">Submitted by {run.submitted_by}; the approver must be someone else.</span>
                </div>
              ) : <p className="muted small">Submitted by {run.submitted_by} on {when(run.submitted_at)}; waiting for an approver.</p>
            )}
            {run.status === "APPROVED" && (
              canApprove ? (
                <div className="pay-actions">
                  <button type="button" className="btn btn-primary" disabled={act.busy} onClick={async () => {
                    if (await ask({ title: `Lock ${run.month_name}?`, message: "A locked run is final: figures can no longer change, and payslips can be shared with employees.", confirmLabel: "Lock payroll" })) {
                      await step("lock", "Locked. Payslips are ready to share.");
                    }
                  }}>Lock payroll</button>
                  <input type="text" placeholder="Reason to send back" value={comment} onChange={(e) => setComment(e.target.value)} maxLength={1000} />
                  <button type="button" className="btn btn-ghost" disabled={act.busy || !comment.trim()} onClick={() => step("reject", "Sent back to draft.", { comment })}>Send back</button>
                </div>
              ) : <p className="muted small">Approved by {run.approved_by}; waiting to be locked.</p>
            )}
            {run.status === "LOCKED" && (
              <p>Locked by {run.locked_by} on {when(run.locked_at)}. {d.payslip_blockers.length ? d.payslip_blockers.join(" ") : <Link to={`/payroll/payslips?id=${run.id}`}>Share payslips with employees →</Link>}</p>
            )}
          </Card>

          <Card title="Employees">
            <DataTable rows={lines} rowKey={(l) => l.code} search pageSize={50} exportName={`payroll-${run.month}`} empty="Nobody matches."
              columns={[
                { header: "Code", render: (l) => <button type="button" className="link-btn" onClick={() => setOpen(l.code)}>{l.code}</button>, value: (l) => l.code },
                { header: "Name", render: (l) => l.name },
                { header: "Department", render: (l) => l.department ?? "—" },
                { header: "Grade", render: (l) => l.grade ?? "—" },
                { header: "Paid days", render: (l) => `${days(l.paid_days)} / ${l.total_days}`, value: (l) => l.paid_days },
                { header: "LOP", render: (l) => (l.lop_days ? days(l.lop_days) : "—"), value: (l) => l.lop_days },
                { header: "Gross", render: (l) => <Amount v={l.gross_earned + l.reimbursement_earned} />, value: (l) => l.gross_earned + l.reimbursement_earned },
                { header: "Deductions", render: (l) => <Amount v={l.total_deductions} />, value: (l) => l.total_deductions },
                { header: "Net pay", render: (l) => <Amount v={l.net_pay} strong />, value: (l) => l.net_pay },
                { header: "Checks", render: (l) => <Checks checks={l.checks} />, value: (l) => l.checks.map((c) => c.code).join(",") },
              ]} />
          </Card>

          <Card title="Trail">
            <ul className="pay-trail">
              {d.events.slice().reverse().map((e, i) => (
                <li key={i}><span className="muted small">{when(e.at)}</span>
                  <span><strong>{ACTION_LABEL[e.action] ?? e.action}</strong> · {e.actor}{e.comment ? ` — “${e.comment}”` : ""}</span></li>
              ))}
            </ul>
          </Card>
        </>
      )}
      {open && d && <LineDialog runId={d.run.id} code={open} editable={d.run.status === "DRAFT" && canRun} onClose={() => setOpen(null)} onSaved={reload} />}
    </>
  );
}

const INPUT_FIELDS: { key: keyof Inputs; label: string; hint?: string }[] = [
  { key: "tds", label: "TDS (income tax)" },
  { key: "variable_pay", label: "Variable paid this month" },
  { key: "arrear", label: "Arrear / extra", hint: "negative to recover" },
  { key: "loan", label: "Loan recovery" },
  { key: "advance", label: "Salary advance recovery" },
  { key: "other_deductions", label: "Other deductions" },
  { key: "lop_adjustment", label: "LOP adjustment (days)", hint: "e.g. last month's LOP after the cut-off" },
  { key: "paid_days_override", label: "Paid days (override)", hint: "empty = from attendance" },
];

function LineDialog({ runId, code, editable, onClose, onSaved }: { runId: number; code: string; editable: boolean; onClose: () => void; onSaved: () => void }) {
  const line = useApi<LineDetail>(`/v1/payroll/runs/${runId}/lines/${code}`);
  const act = useAction();
  const [form, setForm] = useState<Record<string, string>>({});
  useEffect(() => {
    const k = (e: KeyboardEvent) => { if (e.key === "Escape") onClose(); };
    window.addEventListener("keydown", k);
    return () => window.removeEventListener("keydown", k);
  }, [onClose]);
  useEffect(() => {
    if (line.data) {
      const i = line.data.inputs;
      setForm(Object.fromEntries([...INPUT_FIELDS.map((f) => [f.key, i[f.key] === null || i[f.key] === undefined ? "" : String(i[f.key])]), ["remarks", i.remarks ?? ""]]));
    }
  }, [line.data]);
  const l = line.data;
  const r = l?.result;
  const dedRows: [string, number][] = r ? [["Income Tax", r.deductions.tds], ["Employee PF", r.deductions.pf], ["Employee ESIC", r.deductions.esic],
    ["NPS", r.deductions.nps], ["Loan", r.deductions.loan], ["Salary advance", r.deductions.advance], ["Other", r.deductions.other],
    ["Meal voucher", r.meal_voucher_deduction]] : [];
  const save = () => act.run(async () => {
    const body: Record<string, unknown> = { remarks: form.remarks || null };
    for (const f of INPUT_FIELDS) body[f.key] = form[f.key] === "" ? (f.key === "paid_days_override" ? null : 0) : Number(form[f.key]);
    const out = await api.put<LineDetail>(`/v1/payroll/runs/${runId}/lines/${code}/inputs`, body);
    line.reload();
    onSaved();
    return out;
  }, (o) => `Saved. Net pay is now ${rupees(o.net_pay)}.`);

  return (
    <div className="modal-scrim" onClick={onClose}>
      <div className="modal pay-line" role="dialog" aria-modal="true" aria-label={`Payroll ${code}`} onClick={(e) => e.stopPropagation()}>
        <button type="button" className="x" onClick={onClose} aria-label="Close">✕</button>
        {line.loading && !l && <Loading lines={4} />}
        {line.error && <ErrorNotice error={line.error} />}
        {l && r && (
          <>
            <h3>{l.name} · {l.code}</h3>
            <p className="muted small" style={{ marginTop: 0 }}>{l.designation ?? ""} · {l.department ?? ""} · grade {l.grade ?? "—"}</p>
            <div className="pay-facts">
              <div><span>Paid days</span><b>{days(l.paid_days)} of {l.total_days}</b></div>
              <div><span>LOP from attendance</span><b>{days(l.attendance.lop_days)}</b></div>
              <div><span>Days recorded</span><b>{l.attendance.recorded_days} (to {l.attendance.attendance_to})</b></div>
              <div><span>Not employed</span><b>{l.attendance.not_employed_days}</b></div>
              <div><span>Attendance</span><b>{Object.entries(l.attendance.statuses ?? {}).map(([k, v]) => `${k.replace(/_/g, " ").toLowerCase()} ${v}`).join(", ") || "none"}</b></div>
              <div><span>PF wage ceiling</span><b>{rupees(r.pf_wage_ceiling)}</b></div>
              <div><span>ESIC</span><b>{r.esic_applicable ? "applies" : "not applicable"}</b></div>
              <div><span>Employer PF / ESIC</span><b>{rupees(r.employer.pf)} / {rupees(r.employer.esic)}</b></div>
            </div>
            <div className="pay-net"><span>Net pay to bank</span><strong>{rupees(l.net_pay)}</strong></div>
            {l.checks.length > 0 && <ul className="plain-list small">{l.checks.map((c) => <li key={c.code}><Checks checks={[{ ...c, level: c.level === "INFO" ? "WARN" : c.level }]} /> {c.message}</li>)}</ul>}
            <div className="grid-2">
              <table className="pay-slip">
                <thead><tr><th>Earnings</th><th className="r">Fixed</th><th className="r">Earned</th></tr></thead>
                <tbody>{[...r.earnings, ...r.reimbursements].filter((e) => e.fixed || e.earned).map((e) => (
                  <tr key={e.key}><td>{e.label}</td><td className="r">{rupees(e.fixed)}</td><td className="r">{rupees(e.earned)}</td></tr>))}</tbody>
                <tfoot><tr><td>Total</td><td className="r">{rupees([...r.earnings, ...r.reimbursements].reduce((s, e) => s + e.fixed, 0))}</td><td className="r">{rupees(l.gross_earned + l.reimbursement_earned)}</td></tr></tfoot>
              </table>
              <table className="pay-slip">
                <thead><tr><th>Deductions</th><th className="r">Amount</th></tr></thead>
                <tbody>{dedRows.filter(([, v]) => v).map(([k, v]) => <tr key={k}><td>{k}</td><td className="r">{rupees(v)}</td></tr>)}</tbody>
                <tfoot><tr><td>Total</td><td className="r">{rupees(l.total_deductions + r.meal_voucher_deduction)}</td></tr></tfoot>
              </table>
            </div>
            <h3>Month inputs</h3>
            <div className="form-grid">
              {INPUT_FIELDS.map((f) => (
                <Field key={f.key} label={f.label} hint={f.hint}>
                  <input type="number" step="any" disabled={!editable} value={form[f.key] ?? ""} onChange={(e) => setForm({ ...form, [f.key]: e.target.value })} />
                </Field>
              ))}
              <Field label="Remarks"><input type="text" maxLength={300} disabled={!editable} value={form.remarks ?? ""} onChange={(e) => setForm({ ...form, remarks: e.target.value })} /></Field>
            </div>
            <ActionMessages error={act.error} message={act.message} />
            <div className="modal-actions pay-actions">
              <a className="btn btn-ghost" href={apiUrl(`/v1/payroll/runs/${runId}/payslips/${code}.pdf`)} target="_blank" rel="noreferrer">Preview payslip</a>
              {editable ? <button type="button" className="btn btn-primary" disabled={act.busy} onClick={save}>{act.busy ? "Saving…" : "Save and recalculate"}</button>
                : <span className="muted small">Inputs can be changed only while the run is a draft.</span>}
            </div>
          </>
        )}
      </div>
    </div>
  );
}
