import { useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { api, apiUrl } from "../../api/client";
import { useAction, useApi } from "../../api/useApi";
import { useAuth } from "../../auth/AuthContext";
import { useConfirm } from "../../components/feedback";
import { ActionMessages, Badge, Card, DataTable, ErrorNotice, Field, KpiCard, Loading, Notice, PageHeader, Toolbar, type BadgeKind } from "../../components/ui";
import { Amount, RunBadge, when, type Run } from "./common";

interface Row { code: string; name: string | null; department: string | null; net_pay: number | null; email: string | null;
  status: string; attempts: number; note: string | null; sent_at: string | null; sent_by: string | null }
interface Payslips { run: Run; rows: Row[]; status: Record<string, number>; blockers: string[] }
interface PolicyResp { policy: { payslips: { enabled: boolean; auto_send_on_approval: boolean; password_protect: boolean; password_rule: string; subject: string } } }
interface SendResult { sent: Record<string, number>; status: Record<string, number>; mode: string; testing_address: boolean }

const KIND: Record<string, BadgeKind> = { SENT: "ok", SAVED: "info", TEST: "info", PENDING: "warn", FAILED: "fail", SKIPPED: "warn" };
const LABEL: Record<string, string> = { SENT: "Sent", SAVED: "Saved (test mode)", TEST: "Sent to testing address", PENDING: "Not sent yet",
  FAILED: "Failed", SKIPPED: "No email" };
const RULE: Record<string, string> = { PAN: "employee's PAN", CODE: "employee code", PAN_OR_CODE: "PAN, or employee code when no PAN" };

/** Share each employee's salary slip with them by email, once the month is locked under an approved policy. */
export function PayslipsPage() {
  const [params, setParams] = useSearchParams();
  const runs = useApi<{ runs: Run[] }>("/v1/payroll/runs");
  const locked = (runs.data?.runs ?? []).filter((r) => r.status === "LOCKED");
  const id = params.get("id") ?? (locked[0] ? String(locked[0].id) : null);
  const data = useApi<Payslips>(id ? `/v1/payroll/runs/${id}/payslips` : null);
  const policy = useApi<PolicyResp>("/v1/payroll/policy");
  const { hasPermission } = useAuth();
  const canSend = hasPermission("APPROVE_PAYROLL");
  const act = useAction();
  const ask = useConfirm();
  const [picked, setPicked] = useState<Set<string>>(new Set());
  const [only, setOnly] = useState("");

  const d = data.data;
  const st = d?.status ?? {};
  const delivered = (st.SENT ?? 0) + (st.SAVED ?? 0) + (st.TEST ?? 0);
  const waiting = (st.PENDING ?? 0) + (st.FAILED ?? 0);
  const rows = (d?.rows ?? []).filter((r) => !only || r.status === only);
  const ps = policy.data?.policy.payslips;

  const send = (codes?: string[], resend = false) => act.run(() => api.post<SendResult>(`/v1/payroll/runs/${id}/payslips/send`, { codes: codes ?? null, resend }), (r) => {
    data.reload();
    setPicked(new Set());
    const n = Object.values(r.sent).reduce((a, b) => a + b, 0);
    return n ? `${n} payslip(s) processed (${Object.entries(r.sent).map(([k, v]) => `${LABEL[k] ?? k}: ${v}`).join(", ")}). Email mode: ${r.mode}.` : "Nothing to send: everyone has their payslip.";
  });

  const toggle = (code: string) => setPicked((p) => { const n = new Set(p); if (n.has(code)) n.delete(code); else n.add(code); return n; });

  return (
    <>
      <PageHeader title="Payslip sharing" subtitle="Each employee receives their own salary slip (PDF) by email · Module 4" />
      {runs.error && <ErrorNotice error={runs.error} />}
      {runs.data && !locked.length && (
        <Notice kind="info">No locked payroll month yet. Payslips can be shared once a month is approved and locked on the <Link to="/payroll/run">Payroll run</Link> page.</Notice>
      )}
      {locked.length > 0 && (
        <Toolbar>
          <Field label="Month">
            <select value={id ?? ""} onChange={(e) => { setParams({ id: e.target.value }); setPicked(new Set()); }}>
              {locked.map((r) => <option key={r.id} value={r.id}>{r.month_name}</option>)}
            </select>
          </Field>
          <Field label="Show">
            <select value={only} onChange={(e) => setOnly(e.target.value)}>
              <option value="">Everyone</option>
              {Object.keys(st).map((k) => <option key={k} value={k}>{LABEL[k] ?? k} ({st[k]})</option>)}
            </select>
          </Field>
        </Toolbar>
      )}
      {data.error && <ErrorNotice error={data.error} />}
      {data.loading && !d && id && <Loading lines={4} />}
      {d && (
        <>
          {d.blockers.length > 0 && <Notice kind="warn">{d.blockers.join(" ")} {!d.run.policy_approved && <Link to="/payroll/policy">Payroll policy</Link>}</Notice>}
          <div className="kpi-grid kpi-grid-4">
            <KpiCard label="Employees" value={d.rows.length} hint={<RunBadge status={d.run.status} />} />
            <KpiCard label="Payslips shared" value={delivered} tone={delivered && delivered === d.rows.length - (st.SKIPPED ?? 0) ? "ok" : "info"} hint={st.SAVED ? "test mode: saved to the outbox" : undefined} />
            <KpiCard label="Waiting" value={waiting} tone={st.FAILED ? "fail" : waiting ? "warn" : "ok"} hint={st.FAILED ? `${st.FAILED} failed` : undefined} />
            <KpiCard label="No email address" value={st.SKIPPED ?? 0} tone={st.SKIPPED ? "warn" : "ok"} hint="add it in the salary master" />
          </div>
          <Card title="Send">
            {ps && (
              <p className="small muted">
                Subject “{ps.subject.replace("{month_name}", d.run.month_name)}” · PDF {ps.password_protect ? `password protected (password: ${RULE[ps.password_rule]}; the email says what it is made of, never the password itself)` : "not password protected"}
                {" "}· {ps.auto_send_on_approval ? "sent automatically when a month is locked" : "sent when you press Send"} · each employee gets their payslip once; resending is a deliberate choice.
                {" "}Email settings (test / live, sender) are under <Link to="/settings">Settings</Link>. Scheduled: <code>python main.py payslips</code>.
              </p>
            )}
            <ActionMessages error={act.error} message={act.message} />
            {canSend ? (
              <div className="pay-actions">
                <button type="button" className="btn btn-primary" disabled={act.busy || d.blockers.length > 0 || !waiting} onClick={async () => {
                  if (await ask({ title: `Send ${waiting} payslip(s) for ${d.run.month_name}?`, message: "Each employee receives only their own payslip, at the email address in the salary master.", confirmLabel: "Send payslips" })) send();
                }}>{act.busy ? "Sending…" : `Send ${waiting} waiting payslip(s)`}</button>
                <button type="button" className="btn btn-ghost" disabled={act.busy || d.blockers.length > 0 || !picked.size} onClick={async () => {
                  if (await ask({ title: `Send again to ${picked.size} employee(s)?`, message: "They have already been sent their payslip; they will receive it a second time.", confirmLabel: "Send again" })) send([...picked], true);
                }}>Send again to selected ({picked.size})</button>
              </div>
            ) : <p className="muted small">Sending payslips needs the Administrator role (APPROVE_PAYROLL).</p>}
          </Card>
          <Card title={`Payslips · ${d.run.month_name}`}>
            <DataTable rows={rows} rowKey={(r) => r.code} search pageSize={50} exportName={`payslips-${d.run.month}`} empty="Nobody matches."
              columns={[
                { header: "", render: (r) => <input type="checkbox" aria-label={`Select ${r.code}`} checked={picked.has(r.code)} disabled={!r.email} onChange={() => toggle(r.code)} />, sortable: false },
                { header: "Code", render: (r) => r.code },
                { header: "Name", render: (r) => r.name ?? "—" },
                { header: "Department", render: (r) => r.department ?? "—" },
                { header: "Net pay", render: (r) => (r.net_pay === null ? "—" : <Amount v={r.net_pay} />), value: (r) => r.net_pay ?? 0 },
                { header: "Email", render: (r) => r.email ?? <Badge kind="warn">missing</Badge>, value: (r) => r.email ?? "" },
                { header: "Status", render: (r) => <Badge kind={KIND[r.status] ?? "info"}>{LABEL[r.status] ?? r.status}</Badge>, value: (r) => r.status },
                { header: "Sent", render: (r) => (r.sent_at ? `${when(r.sent_at)} · ${r.sent_by}` : "—"), value: (r) => r.sent_at ?? "" },
                { header: "Note", render: (r) => <span className="small muted">{r.note ?? ""}</span> },
                { header: "Payslip", render: (r) => <a href={apiUrl(`/v1/payroll/runs/${d.run.id}/payslips/${r.code}.pdf`)} target="_blank" rel="noreferrer">View PDF</a>, sortable: false },
              ]} />
          </Card>
        </>
      )}
    </>
  );
}
