import { api } from "../api/client";
import { useAction, useApi } from "../api/useApi";
import { useAuth } from "../auth/AuthContext";
import { ActionMessages, Badge, DataTable, ErrorNotice, Loading, Notice, PageHeader, type BadgeKind } from "../components/ui";
import { when } from "./CommandCentrePage";

interface Run {
  id: number; status: string; started_at: string | null; finished_at: string | null; seconds: number | null; fetched: number; inserted: number;
  updated: number; unchanged: number; rejected: number; unmatched: number; error_kind: string | null; error: string | null; triggered_by: string;
  target_from: string | null; target_to: string | null; sync_type?: string;
  details: { warning?: string; duplicate_codes?: string[]; newly_missing?: number; free_text_remarks_dropped?: number; no_longer_returned?: number;
    field?: string; with_manager?: number; fields?: string[] } | null;
}
interface ApiState { label: string; core?: boolean; status: string; next_due: string | null; last_run: Run | null; last_success: Run | null }
interface SyncCentre { token_configured: boolean; schedule: string; apis: Record<string, ApiState>; history: (Run & { sync_type?: string })[] }

const TYPE_LABEL: Record<string, string> = { EMPLOYEES: "Employee master", ATTENDANCE: "Attendance", DAY_STATUS: "Day status", HOLIDAYS: "Holidays",
  REPORTING_LINES: "Reporting managers", LOOKUPS: "Categories & lists", SALARY: "Latest salary" };

function runType(r: Run): string {
  const t = r.sync_type ?? (r.target_from ? "ATTENDANCE" : "EMPLOYEES");
  if (t === "HOLIDAYS") return `Holidays ${r.target_from?.slice(0, 4) ?? ""}`;
  if (t === "EMPLOYEES" || t === "REPORTING_LINES" || t === "LOOKUPS" || t === "SALARY") return TYPE_LABEL[t];
  return `${TYPE_LABEL[t] ?? t} ${r.target_from ?? ""}${r.target_to && r.target_to !== r.target_from ? ` – ${r.target_to}` : ""}`;
}

const KIND: Record<string, BadgeKind> = { SUCCESS: "ok", FAILED: "fail", RUNNING: "info", NEVER_RUN: "warn", NOT_SET_UP: "warn" };

function ApiCard({ api: a }: { api: ApiState }) {
  const run = a.last_run;
  const ok = a.last_success;
  return (
    <section className="panel" aria-label={a.label}>
      <div className="panel-head"><h2>{a.label}</h2><Badge kind={KIND[a.status] ?? "info"}>{a.status.replace(/_/g, " ").toLowerCase()}</Badge></div>
      <dl className="facts">
        <div><dt>Last successful</dt><dd>{when(ok?.finished_at)}</dd></div>
        <div><dt>Next due</dt><dd>{a.next_due ? when(a.next_due) : "after the first successful sync"}</dd></div>
        <div><dt>Received</dt><dd className="num">{ok ? ok.fetched : "—"}</dd></div>
        <div><dt>Inserted / updated / unchanged</dt><dd className="num">{ok ? `${ok.inserted} / ${ok.updated} / ${ok.unchanged}` : "—"}</dd></div>
        <div><dt>Rejected (duplicates, incomplete)</dt><dd className="num">{ok ? ok.rejected : "—"}</dd></div>
        {ok && ok.unmatched > 0 && <div><dt>Unmatched</dt><dd className="num">{ok.unmatched}</dd></div>}
        <div><dt>Duration</dt><dd>{ok?.seconds !== null && ok?.seconds !== undefined ? `${ok.seconds} s` : "—"}</dd></div>
        <div><dt>Last error</dt><dd>{run && run.status === "FAILED" ? `${run.error_kind ?? "error"}: ${run.error ?? ""}` : "none"}</dd></div>
      </dl>
      {ok?.details?.warning && <Notice kind="warn">{ok.details.warning}</Notice>}
      {a.core === false && a.status === "NEVER_RUN" && (
        <Notice kind="info">Added in P11 from the Pocket HRMS API reference. Runs with the scheduled sync; nothing in Module 1 depends on it yet.</Notice>
      )}
      {ok?.details?.field && <p className="muted small">Field {ok.details.field}: {ok.details.with_manager ?? 0} employee(s) have a manager.</p>}
      {!!ok?.details?.fields?.length && <p className="muted small">Lists: {ok.details.fields.join(", ")}</p>}
      {!!ok?.details?.free_text_remarks_dropped && (
        <Notice kind="info">{ok.details.free_text_remarks_dropped} remark(s) were free text, not an application status, and were not stored.</Notice>
      )}
      {!!ok?.details?.duplicate_codes?.length && (
        <Notice kind="warn">Duplicate codes kept as one record, for HR to confirm: {ok.details.duplicate_codes.join(", ")}</Notice>
      )}
    </section>
  );
}

export function SyncCentrePage() {
  const { data, error, loading, reload } = useApi<SyncCentre>("/v1/sync-centre");
  const { hasPermission } = useAuth();
  const { busy, error: actError, message, run } = useAction();
  const canSync = hasPermission("MANAGE_EMPLOYEES");

  async function syncNow(what: "employees" | "attendance" | "day-status" | "holidays" | "reporting-lines" | "lookups" | "all") {
    const path = what === "all" ? "/v1/staff/sync" : `/v1/staff/sync/${what}`;
    const res = await run(() => api.post<{ status: string }>(path, {}),
      (r) => (r.status === "SUCCESS" ? "Synchronisation completed." : "Synchronisation finished with errors - see the log below."));
    if (res) reload();
  }

  return (
    <>
      <PageHeader title="Data synchronisation centre"
        subtitle={data ? `Pocket HRMS · automatic ${data.schedule}; the employee master about hourly, attendance and day status 07:00–22:00 IST, holidays daily` : "Pocket HRMS"}
        actions={canSync && data?.token_configured ? (
          <>
            <button type="button" className="btn btn-ghost btn-small" disabled={busy} onClick={() => void syncNow("employees")}>Sync employees</button>
            <button type="button" className="btn btn-ghost btn-small" disabled={busy} onClick={() => void syncNow("attendance")}>Sync attendance</button>
            <button type="button" className="btn btn-ghost btn-small" disabled={busy} onClick={() => void syncNow("day-status")}>Sync day status</button>
            <button type="button" className="btn btn-ghost btn-small" disabled={busy} onClick={() => void syncNow("holidays")}>Sync holidays</button>
            <button type="button" className="btn btn-ghost btn-small" disabled={busy} onClick={() => void syncNow("reporting-lines")}>Sync managers</button>
            <button type="button" className="btn btn-ghost btn-small" disabled={busy} onClick={() => void syncNow("lookups")}>Sync lists</button>
            <button type="button" className="btn btn-primary btn-small" disabled={busy} onClick={() => void syncNow("all")}>{busy ? "Synchronising…" : "Sync now"}</button>
          </>
        ) : undefined} />
      <ActionMessages error={actError} message={message} />
      {loading && !data && <Loading lines={5} />}
      {error && <ErrorNotice error={error} />}
      {data && !data.token_configured && (
        <Notice kind="warn">The Pocket HRMS token is not configured on this server (POCKET_HRMS_AUTH_TOKEN in the server's .env). Nothing is synchronised.</Notice>
      )}
      {data && (
        <>
          <div className="cc-grid">{Object.entries(data.apis).map(([k, a]) => <ApiCard key={k} api={a} />)}</div>
          <section className="panel" aria-labelledby="hist-h">
            <div className="panel-head"><h2 id="hist-h">Synchronisation history</h2><span className="muted small">last {data.history.length} runs · kept 30 days</span></div>
            <DataTable rows={data.history} rowKey={(r) => String(r.id)} pageSize={20} exportName="pocket-hrms-sync-history"
              empty="No synchronisation has run yet."
              columns={[
                { header: "Started", render: (r) => when(r.started_at), value: (r) => r.started_at ?? "" },
                { header: "Type", render: (r) => runType(r), value: (r) => runType(r) },
                { header: "Status", render: (r) => <Badge kind={KIND[r.status] ?? "info"}>{r.status.toLowerCase()}</Badge>, value: (r) => r.status },
                { header: "Received", render: (r) => r.fetched, value: (r) => r.fetched },
                { header: "New", render: (r) => r.inserted, value: (r) => r.inserted },
                { header: "Updated", render: (r) => r.updated, value: (r) => r.updated },
                { header: "Rejected", render: (r) => r.rejected, value: (r) => r.rejected },
                { header: "Seconds", render: (r) => r.seconds ?? "—", value: (r) => r.seconds ?? 0 },
                { header: "By", render: (r) => r.triggered_by },
                { header: "Error", render: (r) => (r.error_kind ? `${r.error_kind}${r.error ? `: ${r.error}` : ""}` : "") },
              ]} />
          </section>
        </>
      )}
    </>
  );
}
