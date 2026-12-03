import { useEffect, useState } from "react";
import { api, apiUrl } from "../../api/client";
import { useAction, useApi } from "../../api/useApi";
import { useAuth } from "../../auth/AuthContext";
import { ActionMessages, Badge, Card, DataTable, ErrorNotice, Field, KpiCard, Loading, PageHeader } from "../../components/ui";
import { Amount, UploadForm, rupees, when } from "./common";

interface Emp {
  code: string; name: string; department: string | null; designation: string | null; category: string | null; cadre: string | null;
  grade: string | null; gender: string | null; location: string | null; email: string | null; bank_name: string | null;
  bank_account: string | null; ifsc: string | null; pan: string | null; uan: string | null; pf_number: string | null; esi_number: string | null;
  min_wages: number; ctc: number; employer_nps: number; employer_pf_ctc: number; employer_esic_ctc: number; mediclaim: number; gift: number;
  lta: number; monthly_tds: number; vpf_percent: number; nps_percent: number; basic: number | null; cea: number | null; nps_amount: number | null;
  variable_percent: number | null; pf_applicable: boolean; pf_on_full_basic: boolean; esic_flag: boolean; mediclaim_opt_out: boolean;
  is_active: boolean; date_of_joining: string | null; date_of_leaving: string | null; reimbursements: Record<string, number>;
  source: string; updated_by: string | null; updated_at: string | null;
}
interface Master { employees: Emp[]; reimbursements: { key: string; label: string }[] }
interface SheetResult { sheet: string; month_hint: string | null; rows: number; added: number; updated: number; unchanged: number;
  deactivated: number; warnings: string[]; run_id?: number; inputs?: { applied: number } }

const missing = (e: Emp) => [!e.email && "email", (!e.bank_account || !e.ifsc) && "bank", !e.pan && "PAN"].filter(Boolean) as string[];

/** Salary master: who is paid what (CTC structure, statutory options) and the details on the payslip (bank, PAN, UAN). */
export function SalaryMasterPage() {
  const data = useApi<Master>("/v1/payroll/employees");
  const { hasPermission } = useAuth();
  const canEdit = hasPermission("RUN_PAYROLL");
  const act = useAction();
  const [month, setMonth] = useState("");
  const [deactivate, setDeactivate] = useState(false);
  const [show, setShow] = useState("active");
  const [edit, setEdit] = useState<string | null>(null);
  const [last, setLast] = useState<SheetResult | null>(null);

  const emps = data.data?.employees ?? [];
  const active = emps.filter((e) => e.is_active);
  const rows = emps.filter((e) => (show === "all" ? true : show === "active" ? e.is_active : show === "left" ? !e.is_active : missing(e).length > 0 && e.is_active));

  return (
    <>
      <PageHeader title="Salary master" subtitle="Fixed salary per the compensation structure, statutory options and payslip details · Module 4" />
      {data.error && <ErrorNotice error={data.error} />}
      {data.loading && !data.data && <Loading lines={4} />}
      {data.data && (
        <>
          <div className="kpi-grid kpi-grid-4">
            <KpiCard label="Active employees" value={active.length} hint={`${emps.length - active.length} inactive`} />
            <KpiCard label="Monthly CTC" value={rupees(active.reduce((s, e) => s + e.ctc, 0))} tone="brand" />
            <KpiCard label="PF members" value={active.filter((e) => e.pf_applicable).length} hint={`${active.filter((e) => e.pf_on_full_basic).length} on full Basic (VPF)`} />
            <KpiCard label="Details missing" value={active.filter((e) => missing(e).length).length} tone={active.some((e) => missing(e).length) ? "warn" : "ok"} hint="email, bank or PAN" />
          </div>
          {canEdit && (
            <div className="grid-2">
              <Card title="1. Import the HO salary sheet">
                <p className="small muted">APIS's monthly “HO Employee's Salary Sheet” (.xlsx, password protected is fine). Columns are matched by their headings.
                  CTC, cadre, grade, minimum wage, reimbursements, VPF and NPS update the master; choose a month to also take that month's paid days, TDS, variable, arrears and recoveries into its draft run.</p>
                <UploadForm label="Salary sheet" busy={act.busy} button="Import sheet" onSubmit={(form) => {
                  if (month) form.set("month", month);
                  form.set("deactivate_missing", deactivate ? "true" : "false");
                  act.run(() => api.upload<SheetResult>("/v1/payroll/employees/import-sheet", form), (r) => {
                    setLast(r);
                    data.reload();
                    return `${r.rows} rows read: ${r.added} added, ${r.updated} updated, ${r.unchanged} unchanged${r.inputs ? `; month inputs for ${r.inputs.applied}` : ""}.`;
                  });
                }}>
                  <Field label="Also use for month (optional)" hint="creates or updates that month's DRAFT run"><input type="month" value={month} onChange={(e) => setMonth(e.target.value)} /></Field>
                  <label className="check"><input type="checkbox" checked={deactivate} onChange={(e) => setDeactivate(e.target.checked)} /> Mark people not in the sheet inactive</label>
                </UploadForm>
                {last && (
                  <p className="small">Sheet “{last.sheet}”{last.month_hint ? ` (${last.month_hint})` : ""}: {last.added} added, {last.updated} updated, {last.unchanged} unchanged{last.deactivated ? `, ${last.deactivated} made inactive` : ""}.
                    {last.warnings.map((w) => <span key={w} className="muted"> {w}.</span>)}</p>
                )}
              </Card>
              <Card title="2. Employee details for the payslip">
                <p className="small muted">Email, gender, bank, IFSC, PAN, UAN, EPF and ESI numbers are not in the salary sheet (and Pocket HRMS's bank endpoint is not used by decision).
                  Download the list, fill it in, upload it back.</p>
                <p><a className="btn btn-ghost" href={apiUrl("/v1/payroll/employees-details/template")}>Download details workbook</a></p>
                <UploadForm label="Filled details workbook" busy={act.busy} button="Import details" onSubmit={(form) =>
                  act.run(() => api.upload<{ updated: number; not_in_salary_master: string[]; errors: string[] }>("/v1/payroll/employees-details/import", form), (r) => {
                    data.reload();
                    return `${r.updated} employees updated${r.not_in_salary_master.length ? `; not in the salary master: ${r.not_in_salary_master.slice(0, 6).join(", ")}` : ""}${r.errors.length ? `; ${r.errors.length} rows not saved: ${r.errors[0]}` : ""}.`;
                  })} />
              </Card>
            </div>
          )}
          <ActionMessages error={act.error} message={act.message} />
          <Card title="Employees" actions={
            <select value={show} onChange={(e) => setShow(e.target.value)} aria-label="Show">
              <option value="active">Active</option><option value="missing">Active, details missing</option><option value="left">Inactive</option><option value="all">All</option>
            </select>}>
            <DataTable rows={rows} rowKey={(e) => e.code} search pageSize={50} exportName="salary-master" empty="No employees yet: import the HO salary sheet."
              columns={[
                { header: "Code", render: (e) => <button type="button" className="link-btn" onClick={() => setEdit(e.code)}>{e.code}</button>, value: (e) => e.code },
                { header: "Name", render: (e) => e.name },
                { header: "Department", render: (e) => e.department ?? "—" },
                { header: "Grade", render: (e) => `${e.cadre ?? ""} ${e.grade ?? ""}`.trim() || "—" },
                { header: "CTC / month", render: (e) => <Amount v={e.ctc} />, value: (e) => e.ctc },
                { header: "PF", render: (e) => (!e.pf_applicable ? "No" : e.pf_on_full_basic ? `Full Basic ${e.vpf_percent}%` : "Capped"), value: (e) => (e.pf_applicable ? 1 : 0) },
                { header: "NPS", render: (e) => (e.nps_amount ? rupees(e.nps_amount) : e.nps_percent ? `${e.nps_percent}%` : "—") },
                { header: "TDS / month", render: (e) => (e.monthly_tds ? <Amount v={e.monthly_tds} /> : "—"), value: (e) => e.monthly_tds },
                { header: "Email", render: (e) => e.email ?? <Badge kind="warn">missing</Badge>, value: (e) => e.email ?? "" },
                { header: "Bank", render: (e) => (e.bank_account ? `${e.bank_name ?? ""} ${e.bank_account}` : <Badge kind="warn">missing</Badge>), value: (e) => e.bank_account ?? "" },
                { header: "PAN", render: (e) => e.pan ?? <Badge kind="warn">missing</Badge>, value: (e) => e.pan ?? "" },
                { header: "Source", render: (e) => <span className="muted small">{e.source.toLowerCase()} · {when(e.updated_at)}</span>, value: (e) => e.updated_at ?? "" },
              ]} />
          </Card>
        </>
      )}
      {edit && data.data && <EditDialog code={edit} reimbursements={data.data.reimbursements} canEdit={canEdit} onClose={() => setEdit(null)} onSaved={data.reload} />}
    </>
  );
}

type Detail = { employee: Emp; history: { action: string; changes: Record<string, [unknown, unknown]>; source: string; actor: string; at: string }[];
  structure: Record<string, number> };

const TEXT_FIELDS: [keyof Emp, string][] = [["name", "Name"], ["department", "Department"], ["designation", "Designation"], ["category", "Category"],
  ["cadre", "Cadre"], ["grade", "Grade"], ["gender", "Gender"], ["location", "Work location"], ["email", "Email"], ["bank_name", "Bank name"],
  ["bank_account", "Bank account"], ["ifsc", "IFSC"], ["pan", "PAN"], ["uan", "UAN"], ["pf_number", "EPF account no"], ["esi_number", "ESI no"]];
const NUM_FIELDS: [keyof Emp, string, string?][] = [["ctc", "CTC per month"], ["min_wages", "Minimum wage"], ["employer_pf_ctc", "Employer PF in CTC"],
  ["employer_nps", "Employer NPS in CTC"], ["employer_esic_ctc", "Employer ESIC in CTC"], ["mediclaim", "Mediclaim"], ["gift", "Gift reimbursement"],
  ["lta", "LTA"], ["monthly_tds", "Default TDS per month"], ["nps_percent", "NPS % of Basic"], ["vpf_percent", "PF % on full Basic"]];
const OVERRIDES: [keyof Emp, string][] = [["basic", "Basic (fixed)"], ["cea", "CEA (fixed)"], ["variable_percent", "Variable % of CTC"], ["nps_amount", "NPS (fixed amount)"]];
const FLAGS: [keyof Emp, string][] = [["pf_applicable", "PF member"], ["pf_on_full_basic", "PF on full Basic (VPF)"], ["esic_flag", "ESIC (sheet flag)"],
  ["mediclaim_opt_out", "Mediclaim opt-out"], ["is_active", "Active"]];

function EditDialog({ code, reimbursements, canEdit, onClose, onSaved }: { code: string; reimbursements: { key: string; label: string }[]; canEdit: boolean; onClose: () => void; onSaved: () => void }) {
  const [reveal, setReveal] = useState(false);
  const d = useApi<Detail>(`/v1/payroll/employees/${code}${reveal ? "?reveal=true" : ""}`);
  const act = useAction();
  const [form, setForm] = useState<Record<string, unknown>>({});
  useEffect(() => { if (d.data) setForm({ ...d.data.employee }); }, [d.data]);
  useEffect(() => {
    const k = (e: KeyboardEvent) => { if (e.key === "Escape") onClose(); };
    window.addEventListener("keydown", k);
    return () => window.removeEventListener("keydown", k);
  }, [onClose]);
  const set = (k: string, v: unknown) => setForm((f) => ({ ...f, [k]: v }));
  const save = () => act.run(async () => {
    const body: Record<string, unknown> = {};
    for (const [k] of [...TEXT_FIELDS, ...NUM_FIELDS, ...OVERRIDES, ...FLAGS]) body[k] = form[k];
    body.date_of_joining = form.date_of_joining || null;
    body.date_of_leaving = form.date_of_leaving || null;
    body.reimbursements = form.reimbursements;
    const r = await api.put<{ changed: string[] }>(`/v1/payroll/employees/${code}`, body);
    d.reload();
    onSaved();
    return r;
  }, (r) => (r.changed.length ? `Saved: ${r.changed.join(", ")}.` : "Nothing changed."));
  const s = d.data?.structure;
  return (
    <div className="modal-scrim" onClick={onClose}>
      <div className="modal pay-line" role="dialog" aria-modal="true" aria-label={`Salary master ${code}`} onClick={(e) => e.stopPropagation()}>
        <button type="button" className="x" onClick={onClose} aria-label="Close">✕</button>
        {d.error && <ErrorNotice error={d.error} />}
        {!d.data && d.loading && <Loading lines={4} />}
        {d.data && (
          <>
            <h3>{d.data.employee.name} · {code}</h3>
            {s && (
              <div className="pay-facts">
                <div><span>Basic</span><b>{rupees(s.basic)}</b></div><div><span>HRA</span><b>{rupees(s.hra)}</b></div>
                <div><span>CEA</span><b>{rupees(s.cea)}</b></div><div><span>Special</span><b>{rupees(s.special)}</b></div>
                <div><span>Gross earnings</span><b>{rupees(s.gross_earnings)}</b></div><div><span>Reimbursements</span><b>{rupees(s.reimbursement_total)}</b></div>
                <div><span>Variable held from CTC</span><b>{rupees(s.variable_holdback)}</b></div>
              </div>
            )}
            <fieldset disabled={!canEdit} className="pay-policy" style={{ border: 0, padding: 0 }}>
              <div className="form-grid">
                {TEXT_FIELDS.map(([k, label]) => <Field key={k} label={label}><input type="text" value={String(form[k] ?? "")} onChange={(e) => set(k, e.target.value)} /></Field>)}
                <Field label="Date of joining"><input type="date" value={String(form.date_of_joining ?? "")} onChange={(e) => set("date_of_joining", e.target.value)} /></Field>
                <Field label="Date of leaving"><input type="date" value={String(form.date_of_leaving ?? "")} onChange={(e) => set("date_of_leaving", e.target.value)} /></Field>
                {NUM_FIELDS.map(([k, label]) => <Field key={k} label={label}><input type="number" step="any" min={0} value={String(form[k] ?? 0)} onChange={(e) => set(k, e.target.value === "" ? 0 : Number(e.target.value))} /></Field>)}
                {OVERRIDES.map(([k, label]) => <Field key={k} label={label} hint="empty = by the rules"><input type="number" step="any" min={0} value={form[k] === null || form[k] === undefined ? "" : String(form[k])} onChange={(e) => set(k, e.target.value === "" ? null : Number(e.target.value))} /></Field>)}
                {reimbursements.map((r) => {
                  const cur = (form.reimbursements as Record<string, number>) ?? {};
                  return <Field key={r.key} label={r.label}><input type="number" step="any" min={0} value={String(cur[r.key] ?? 0)} onChange={(e) => set("reimbursements", { ...cur, [r.key]: Number(e.target.value || 0) })} /></Field>;
                })}
              </div>
              <div className="pay-inline">
                {FLAGS.map(([k, label]) => <label key={k} className="check"><input type="checkbox" checked={!!form[k]} onChange={(e) => set(k, e.target.checked)} /> {label}</label>)}
              </div>
            </fieldset>
            <ActionMessages error={act.error} message={act.message} />
            <div className="modal-actions pay-actions">
              {!reveal && <button type="button" className="btn btn-ghost btn-small" onClick={() => setReveal(true)}>Show full bank account and PAN</button>}
              {canEdit && <button type="button" className="btn btn-primary" disabled={act.busy} onClick={save}>{act.busy ? "Saving…" : "Save"}</button>}
            </div>
            {d.data.history.length > 0 && (
              <details className="small"><summary>Change history ({d.data.history.length})</summary>
                <ul className="pay-trail">{d.data.history.map((h, i) => (
                  <li key={i}><span className="muted">{when(h.at)} · {h.actor} · {h.source.toLowerCase()}</span>
                    <span>{Object.entries(h.changes).map(([f, [a, b]]) => `${f}: ${a ?? "—"} → ${b ?? "—"}`).join("; ")}</span></li>))}</ul>
              </details>
            )}
          </>
        )}
      </div>
    </div>
  );
}
