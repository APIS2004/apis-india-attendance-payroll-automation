import { useState } from "react";
import { useApi } from "../api/useApi";
import { Card, DataTable, ErrorNotice, Field, Loading, PageHeader, Toolbar } from "../components/ui";
import { withQuery } from "../api/useApi";

interface Entry { id: number; at: string; username: string | null; action: string; outcome: string; detail: unknown }
interface AuditPage { actions: string[]; more: boolean; next_before_id: number | null; entries: Entry[] }

const describe = (d: unknown): string => {
  if (!d || typeof d !== "object") return d ? String(d) : "";
  const o = d as Record<string, unknown>;
  if (typeof o.route === "string") return `${o.method} ${o.route}${o.params && Object.keys(o.params as object).length ? ` ${JSON.stringify(o.params)}` : ""} → ${o.status}`;
  return Object.entries(o).map(([k, v]) => `${k.replace(/_/g, " ")}: ${v === null || v === undefined ? "—" : typeof v === "object" ? JSON.stringify(v) : String(v)}`).join(" · ");
};

/** Administration › Audit log: who did what and when (read-only; details were redacted when written). */
export function AuditLogPage() {
  const [action, setAction] = useState("");
  const [outcome, setOutcome] = useState("");
  const [user, setUser] = useState("");
  const [before, setBefore] = useState<number | null>(null);
  const log = useApi<AuditPage>(withQuery("/v1/admin/audit", { action, outcome, username: user.trim(), before_id: before ?? undefined, limit: 100 }));
  return (
    <>
      <PageHeader title="Audit log" subtitle="Sign-ins, uploads, email sends, settings, users and every Field Sales change - newest first" />
      <Card>
        <Toolbar>
          <Field label="Action">
            <select value={action} onChange={(e) => { setAction(e.target.value); setBefore(null); }}>
              <option value="">All</option>
              {(log.data?.actions ?? []).map((a) => <option key={a} value={a}>{a}</option>)}
            </select>
          </Field>
          <Field label="Outcome">
            <select value={outcome} onChange={(e) => { setOutcome(e.target.value); setBefore(null); }}>
              <option value="">All</option><option value="SUCCESS">Success</option><option value="FAILED">Failed</option><option value="DENIED">Denied</option>
            </select>
          </Field>
          <Field label="User"><input value={user} onChange={(e) => { setUser(e.target.value); setBefore(null); }} placeholder="User ID" /></Field>
        </Toolbar>
        {log.error && <ErrorNotice error={log.error} />}
        {log.loading && !log.data ? <Loading /> : log.data && (
          <>
            <DataTable rows={log.data.entries} rowKey={(e) => String(e.id)} pageSize={25} exportName="audit_log" columns={[
              { header: "When", render: (e) => new Date(e.at).toLocaleString("en-IN"), value: (e) => e.at },
              { header: "User", render: (e) => e.username ?? "—", value: (e) => e.username ?? "" },
              { header: "Action", render: (e) => e.action, value: (e) => e.action },
              { header: "Outcome", render: (e) => <span className={`badge badge-${e.outcome === "SUCCESS" ? "ok" : e.outcome === "DENIED" ? "warn" : "fail"}`}>{e.outcome}</span>, value: (e) => e.outcome },
              { header: "Detail", render: (e) => <span className="small">{describe(e.detail)}</span> },
            ]} />
            <Toolbar>
              {before !== null && <button type="button" className="btn btn-ghost btn-small" onClick={() => setBefore(null)}>Newest</button>}
              {log.data.more && <button type="button" className="btn btn-ghost btn-small" onClick={() => setBefore(log.data!.next_before_id)}>Older entries</button>}
            </Toolbar>
          </>
        )}
      </Card>
    </>
  );
}
