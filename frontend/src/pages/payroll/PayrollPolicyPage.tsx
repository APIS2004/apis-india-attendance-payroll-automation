import { useEffect, useState } from "react";
import { api } from "../../api/client";
import { useAction, useApi } from "../../api/useApi";
import { useAuth } from "../../auth/AuthContext";
import { useConfirm } from "../../components/feedback";
import { ActionMessages, Card, ErrorNotice, Field, Loading, Notice, PageHeader } from "../../components/ui";
import { PolicyBadge, when } from "./common";

interface Policy {
  company: { name: string; address: string };
  structure: { basic_percent_of_ctc: number; hra_percent_of_basic: number; cea_by_cadre: Record<string, number>;
    variable_rules: { categories: string[]; grades: string[]; percent: number }[]; no_variable_designations: string[] };
  statutory: { pf_rate_percent: number; pf_ceilings: { effective_from: string; wage_ceiling: number }[]; esic_gross_limit: number;
    esic_employee_percent: number; esic_employer_percent: number; tds_mode: string; professional_tax: Record<string, number> };
  policy: { cutoff_day: number; lop: { absent: number; half_day: number; missing_punch: number; unpaid_leave_types: string[]; field_sales_absent: number };
    approvers: { step: string; usernames: string[] }[]; maker_checker: boolean; meal_voucher_deducted: boolean; net_change_alert_percent: number };
  payslips: { enabled: boolean; auto_send_on_approval: boolean; password_protect: boolean; password_rule: string; subject: string;
    reply_to: string | null; bcc: string[] };
  approved: boolean; approved_by: string | null; approved_at: string | null; approval_reference: string | null; version: number;
}

const list = (v: string) => v.split(",").map((x) => x.trim()).filter(Boolean);

/** Rules payroll is calculated with, and APIS's approval of them. Any change makes the policy a draft again. */
export function PayrollPolicyPage() {
  const data = useApi<{ policy: Policy }>("/v1/payroll/policy");
  const { hasPermission } = useAuth();
  const canEdit = hasPermission("APPROVE_PAYROLL");
  const act = useAction();
  const ask = useConfirm();
  const [p, setP] = useState<Policy | null>(null);
  const [ref, setRef] = useState("");
  useEffect(() => { if (data.data) setP(structuredClone(data.data.policy)); }, [data.data]);

  if (data.loading && !data.data) return <><PageHeader title="Payroll policy" /><Loading lines={5} /></>;
  if (data.error) return <><PageHeader title="Payroll policy" /><ErrorNotice error={data.error} /></>;
  if (!p || !data.data) return null;
  const saved = data.data.policy;
  const dirty = JSON.stringify(p) !== JSON.stringify(saved);
  const up = (fn: (d: Policy) => void) => setP((cur) => { const n = structuredClone(cur!); fn(n); return n; });
  const num = (v: string) => (v === "" ? 0 : Number(v));

  const save = () => act.run(async () => {
    const r = await api.put<{ policy: Policy }>("/v1/payroll/policy", { company: p.company, structure: p.structure, statutory: p.statutory, policy: p.policy, payslips: p.payslips });
    data.reload();
    return r.policy;
  }, (r) => (r.approved ? "Saved." : `Saved as version ${r.version}: a draft until APIS approves it.`));
  const approve = async () => {
    if (!(await ask({ title: `Record APIS approval of version ${saved.version}?`, message: "Payroll calculated from now on uses an approved policy, and payslips of locked months can be shared with employees. Runs already calculated keep the policy they were calculated with; recalculate draft runs to use it.", confirmLabel: "Record approval" }))) return;
    await act.run(() => api.post("/v1/payroll/policy/approve", { reference: ref || null }), () => { data.reload(); setRef(""); return "APIS approval recorded."; });
  };

  return (
    <>
      <PageHeader title="Payroll policy" subtitle={<>Version {saved.version} · <PolicyBadge approved={saved.approved} />{saved.approved && <> · approved by {saved.approved_by} on {when(saved.approved_at)}{saved.approval_reference ? ` (${saved.approval_reference})` : ""}</>}</>} />
      <Notice kind="info">
        Salary structure and statutory rules start from APIS's HO salary sheet (FY 2026-27). Cut-off, LOP rules and approvers are
        <strong> to be approved by APIS</strong>: until then payroll can be prepared, but payslips are DRAFT and are not sent. Any change below makes the policy a new draft version.
      </Notice>
      {canEdit && !saved.approved && !dirty && (
        <Card title="Record APIS approval">
          <div className="pay-inline">
            <Field label="Approval reference" hint="e.g. note number / email date"><input type="text" maxLength={300} value={ref} onChange={(e) => setRef(e.target.value)} /></Field>
            <button type="button" className="btn btn-primary" disabled={act.busy} onClick={approve}>Approve version {saved.version}</button>
          </div>
        </Card>
      )}
      <ActionMessages error={act.error} message={act.message} />
      <form className="pay-policy" onSubmit={(e) => { e.preventDefault(); save(); }}>
        <fieldset disabled={!canEdit}>
          <legend>Payroll policy (awaiting APIS)</legend>
          <div className="form-grid">
            <Field label="Attendance cut-off day" hint="0 = whole month; else days after it are paid and adjusted next month">
              <input type="number" min={0} max={31} value={p.policy.cutoff_day} onChange={(e) => up((d) => { d.policy.cutoff_day = num(e.target.value); })} /></Field>
            <Field label="LOP for an absent day"><input type="number" step="0.5" min={0} max={1} value={p.policy.lop.absent} onChange={(e) => up((d) => { d.policy.lop.absent = num(e.target.value); })} /></Field>
            <Field label="LOP for a half day"><input type="number" step="0.5" min={0} max={1} value={p.policy.lop.half_day} onChange={(e) => up((d) => { d.policy.lop.half_day = num(e.target.value); })} /></Field>
            <Field label="LOP for a missing punch" hint="0 = flagged only"><input type="number" step="0.5" min={0} max={1} value={p.policy.lop.missing_punch} onChange={(e) => up((d) => { d.policy.lop.missing_punch = num(e.target.value); })} /></Field>
            <Field label="LOP for a Field Sales absent day"><input type="number" step="0.5" min={0} max={1} value={p.policy.lop.field_sales_absent} onChange={(e) => up((d) => { d.policy.lop.field_sales_absent = num(e.target.value); })} /></Field>
            <Field label="Unpaid leave types" hint="comma separated, e.g. LWP, LOP"><input type="text" value={p.policy.lop.unpaid_leave_types.join(", ")} onChange={(e) => up((d) => { d.policy.lop.unpaid_leave_types = list(e.target.value); })} /></Field>
            <Field label="Alert when net pay changes by (%)"><input type="number" min={0} value={p.policy.net_change_alert_percent} onChange={(e) => up((d) => { d.policy.net_change_alert_percent = num(e.target.value); })} /></Field>
          </div>
          {p.policy.approvers.map((a, i) => (
            <div className="form-grid" key={i}>
              <Field label={`Approval step ${i + 1}`}><input type="text" value={a.step} onChange={(e) => up((d) => { d.policy.approvers[i].step = e.target.value; })} /></Field>
              <Field label="Approver user names" hint="comma separated; empty = any Administrator"><input type="text" value={a.usernames.join(", ")} onChange={(e) => up((d) => { d.policy.approvers[i].usernames = list(e.target.value); })} /></Field>
            </div>
          ))}
          <div className="pay-inline">
            <label className="check"><input type="checkbox" checked={p.policy.maker_checker} onChange={(e) => up((d) => { d.policy.maker_checker = e.target.checked; })} /> Approver must not be the person who submitted</label>
            <label className="check"><input type="checkbox" checked={p.policy.meal_voucher_deducted} onChange={(e) => up((d) => { d.policy.meal_voucher_deducted = e.target.checked; })} /> Meal vouchers issued as vouchers (shown as earning and deduction)</label>
          </div>
        </fieldset>

        <fieldset disabled={!canEdit}>
          <legend>Payslip sharing</legend>
          <div className="pay-inline">
            <label className="check"><input type="checkbox" checked={p.payslips.enabled} onChange={(e) => up((d) => { d.payslips.enabled = e.target.checked; })} /> Share payslips with employees</label>
            <label className="check"><input type="checkbox" checked={p.payslips.auto_send_on_approval} onChange={(e) => up((d) => { d.payslips.auto_send_on_approval = e.target.checked; })} /> Send automatically when a month is locked</label>
            <label className="check"><input type="checkbox" checked={p.payslips.password_protect} onChange={(e) => up((d) => { d.payslips.password_protect = e.target.checked; })} /> Password-protect the PDF</label>
          </div>
          <div className="form-grid">
            <Field label="PDF password">
              <select value={p.payslips.password_rule} onChange={(e) => up((d) => { d.payslips.password_rule = e.target.value; })}>
                <option value="PAN">PAN in capitals</option><option value="CODE">Employee code</option><option value="PAN_OR_CODE">PAN, else employee code</option>
              </select></Field>
            <Field label="Email subject" hint="{month_name} = e.g. October 2026"><input type="text" value={p.payslips.subject} onChange={(e) => up((d) => { d.payslips.subject = e.target.value; })} /></Field>
            <Field label="Reply-to (HR mailbox)"><input type="email" value={p.payslips.reply_to ?? ""} onChange={(e) => up((d) => { d.payslips.reply_to = e.target.value || null; })} /></Field>
            <Field label="BCC (comma separated)"><input type="text" value={p.payslips.bcc.join(", ")} onChange={(e) => up((d) => { d.payslips.bcc = list(e.target.value); })} /></Field>
          </div>
        </fieldset>

        <fieldset disabled={!canEdit}>
          <legend>Statutory rules (PF, ESIC, TDS)</legend>
          <div className="form-grid">
            <Field label="PF rate (%)"><input type="number" step="any" value={p.statutory.pf_rate_percent} onChange={(e) => up((d) => { d.statutory.pf_rate_percent = num(e.target.value); })} /></Field>
            <Field label="ESIC applies below fixed gross of"><input type="number" value={p.statutory.esic_gross_limit} onChange={(e) => up((d) => { d.statutory.esic_gross_limit = num(e.target.value); })} /></Field>
            <Field label="ESIC employee (%)"><input type="number" step="any" value={p.statutory.esic_employee_percent} onChange={(e) => up((d) => { d.statutory.esic_employee_percent = num(e.target.value); })} /></Field>
            <Field label="ESIC employer (%)"><input type="number" step="any" value={p.statutory.esic_employer_percent} onChange={(e) => up((d) => { d.statutory.esic_employer_percent = num(e.target.value); })} /></Field>
          </div>
          {p.statutory.pf_ceilings.map((c, i) => (
            <div className="pay-inline" key={i}>
              <Field label="PF wage ceiling from"><input type="date" value={c.effective_from} onChange={(e) => up((d) => { d.statutory.pf_ceilings[i].effective_from = e.target.value; })} /></Field>
              <Field label="Ceiling (₹)"><input type="number" value={c.wage_ceiling} onChange={(e) => up((d) => { d.statutory.pf_ceilings[i].wage_ceiling = num(e.target.value); })} /></Field>
              {p.statutory.pf_ceilings.length > 1 && <button type="button" className="btn btn-ghost btn-small" onClick={() => up((d) => { d.statutory.pf_ceilings.splice(i, 1); })}>Remove</button>}
            </div>
          ))}
          <button type="button" className="btn btn-ghost btn-small" onClick={() => up((d) => { d.statutory.pf_ceilings.push({ effective_from: new Date().toISOString().slice(0, 10), wage_ceiling: 25000 }); })}>Add a PF ceiling change</button>
          <p className="small muted">TDS: entered each month per employee (default from the salary master, or imported with the salary sheet). Automatic TDS projection awaits APIS finance's rules. Professional tax: none for Delhi.</p>
        </fieldset>

        <fieldset disabled={!canEdit}>
          <legend>Salary structure (from CTC)</legend>
          <div className="form-grid">
            <Field label="Basic (% of CTC)" hint="never below the minimum wage"><input type="number" step="any" value={p.structure.basic_percent_of_ctc} onChange={(e) => up((d) => { d.structure.basic_percent_of_ctc = num(e.target.value); })} /></Field>
            <Field label="HRA (% of Basic)"><input type="number" step="any" value={p.structure.hra_percent_of_basic} onChange={(e) => up((d) => { d.structure.hra_percent_of_basic = num(e.target.value); })} /></Field>
            {Object.entries(p.structure.cea_by_cadre).map(([cadre, v]) => (
              <Field key={cadre} label={`CEA for cadre ${cadre}`}><input type="number" value={v} onChange={(e) => up((d) => { d.structure.cea_by_cadre[cadre] = num(e.target.value); })} /></Field>
            ))}
            <Field label="No variable for designations" hint="comma separated"><input type="text" value={p.structure.no_variable_designations.join(", ")} onChange={(e) => up((d) => { d.structure.no_variable_designations = list(e.target.value); })} /></Field>
          </div>
          {p.structure.variable_rules.map((r, i) => (
            <div className="pay-inline" key={i}>
              <Field label="Variable for categories"><input type="text" value={r.categories.join(", ")} onChange={(e) => up((d) => { d.structure.variable_rules[i].categories = list(e.target.value); })} /></Field>
              <Field label="grades"><input type="text" value={r.grades.join(", ")} onChange={(e) => up((d) => { d.structure.variable_rules[i].grades = list(e.target.value); })} /></Field>
              <Field label="% of CTC"><input type="number" step="any" value={r.percent} onChange={(e) => up((d) => { d.structure.variable_rules[i].percent = num(e.target.value); })} /></Field>
            </div>
          ))}
          <p className="small muted">Special Allowance is the balance of CTC after the held-back amounts (variable, employer PF / NPS / ESIC, mediclaim, gift), Basic, HRA, CEA, LTA and reimbursements. Every component is prorated by paid days.</p>
        </fieldset>

        <fieldset disabled={!canEdit}>
          <legend>Company on the payslip</legend>
          <div className="form-grid">
            <Field label="Company name"><input type="text" value={p.company.name} onChange={(e) => up((d) => { d.company.name = e.target.value; })} /></Field>
            <Field label="Address line"><input type="text" value={p.company.address} onChange={(e) => up((d) => { d.company.address = e.target.value; })} /></Field>
          </div>
        </fieldset>
        {canEdit && (
          <div className="pay-actions">
            <button type="submit" className="btn btn-primary" disabled={act.busy || !dirty}>{act.busy ? "Saving…" : "Save changes"}</button>
            <button type="button" className="btn btn-ghost" disabled={!dirty} onClick={() => setP(structuredClone(saved))}>Undo changes</button>
            {dirty && saved.approved && <span className="small muted">Saving creates version {saved.version + 1}, which needs APIS approval again.</span>}
          </div>
        )}
      </form>
    </>
  );
}
