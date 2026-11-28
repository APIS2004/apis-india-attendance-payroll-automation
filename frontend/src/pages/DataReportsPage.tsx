import { useState } from "react";
import { apiUrl } from "../api/client";
import { useApi, withQuery } from "../api/useApi";
import { Card, DataTable, ErrorNotice, Field, Loading, Notice, PageHeader } from "../components/ui";

interface SyncTotal { api: string; runs: number; SUCCESS: number; PARTIAL: number; FAILED: number; received: number; inserted: number; updated: number; rejected: number }
interface SyncRun { id: number; api: string; status: string; started_at: string | null; seconds: number | null; fetched: number; inserted: number; updated: number; rejected: number; error_kind: string | null }
interface DqItem { area: string; source: string; code: string | null; kind: string; detail: string; date: string | null }

const API_LABEL: Record<string, string> = { EMPLOYEES: "Employee Master API", ATTENDANCE: "Attendance API", DAY_STATUS: "Get Attendance API (day status)", HOLIDAYS: "Get Holidays API",
  REPORTING_LINES: "Get Employee Data API (managers)", LOOKUPS: "Categories & lists", SALARY: "Get Latest Salary API", FULL: "Full sync" };

/** Reports › Data sync & quality: Pocket HRMS synchronisation report and every open data-quality item, with Excel export. */
export function DataReportsPage() {
  const [days, setDays] = useState(7);
  const sync = useApi<{ totals: SyncTotal[]; runs: SyncRun[] }>(withQuery("/v1/reports/sync", { days }));
  const dq = useApi<{ total: number; by_area: Record<string, number>; items: DqItem[] }>("/v1/reports/data-quality");
  const [area, setArea] = useState("");
  const items = (dq.data?.items ?? []).filter((i) => !area || i.area === area);
  return (
    <>
      <PageHeader title="Data sync & quality" subtitle="From the Pocket HRMS sync log and the stored data - information for HR, not misconduct" />
      <Card title="Pocket HRMS synchronisation" actions={<>
        <Field label="Period"><select value={days} onChange={(e) => setDays(Number(e.target.value))}>
          {[1, 7, 14, 31].map((d) => <option key={d} value={d}>Last {d} day{d > 1 ? "s" : ""}</option>)}</select></Field>
        <a className="btn btn-ghost btn-small" href={apiUrl("/v1/reports/sync", { days, format: "xlsx" })}>Excel</a></>}>
        {sync.error && <ErrorNotice error={sync.error} />}
        {!sync.data ? <Loading /> : sync.data.runs.length === 0 ? <Notice>No synchronisation in this period.</Notice> : (
          <>
            <DataTable rows={sync.data.totals} rowKey={(t) => t.api} columns={[
              { header: "API", render: (t) => API_LABEL[t.api] ?? t.api }, { header: "Runs", render: (t) => t.runs },
              { header: "Successful", render: (t) => t.SUCCESS }, { header: "Partial", render: (t) => t.PARTIAL },
              { header: "Failed", render: (t) => t.FAILED }, { header: "Received", render: (t) => t.received },
              { header: "Inserted", render: (t) => t.inserted }, { header: "Updated", render: (t) => t.updated },
              { header: "Rejected", render: (t) => t.rejected },
            ]} />
            <DataTable rows={sync.data.runs} rowKey={(r) => String(r.id)} pageSize={10} columns={[
              { header: "Started", render: (r) => (r.started_at ? new Date(r.started_at).toLocaleString("en-IN") : "—"), value: (r) => r.started_at ?? "" },
              { header: "API", render: (r) => API_LABEL[r.api] ?? r.api, value: (r) => r.api },
              { header: "Status", render: (r) => <span className={`badge badge-${r.status === "SUCCESS" ? "ok" : r.status === "PARTIAL" ? "warn" : "fail"}`}>{r.status}</span>, value: (r) => r.status },
              { header: "Seconds", render: (r) => r.seconds ?? "—" }, { header: "Received", render: (r) => r.fetched },
              { header: "Inserted / updated", render: (r) => `${r.inserted} / ${r.updated}` }, { header: "Rejected", render: (r) => r.rejected },
              { header: "Error", render: (r) => r.error_kind ?? "" },
            ]} />
          </>
        )}
      </Card>
      <Card title={`Data quality${dq.data ? ` - ${dq.data.total} open item${dq.data.total === 1 ? "" : "s"}` : ""}`}
        actions={<a className="btn btn-ghost btn-small" href={apiUrl("/v1/reports/data-quality", { format: "xlsx" })}>Excel</a>}>
        {dq.error && <ErrorNotice error={dq.error} />}
        {!dq.data ? <Loading /> : dq.data.total === 0 ? <Notice kind="ok">No open data-quality items.</Notice> : (
          <>
            <div className="chips" role="group" aria-label="Area">
              <button type="button" className={`chip${area === "" ? " on" : ""}`} onClick={() => setArea("")}>All {dq.data.total}</button>
              {Object.entries(dq.data.by_area).map(([a, n]) => (
                <button key={a} type="button" className={`chip${area === a ? " on" : ""}`} onClick={() => setArea(a)}>{a} {n}</button>))}
            </div>
            <DataTable rows={items} rowKey={(i) => `${i.area}|${i.code}|${i.kind}|${i.detail}`} pageSize={15} search exportName="data_quality" columns={[
              { header: "Area", render: (i) => i.area, value: (i) => i.area }, { header: "Code", render: (i) => i.code ?? "—", value: (i) => i.code ?? "" },
              { header: "Kind", render: (i) => i.kind, value: (i) => i.kind }, { header: "Detail", render: (i) => i.detail },
              { header: "Date", render: (i) => i.date ?? "—", value: (i) => i.date ?? "" }, { header: "Source", render: (i) => <span className="small">{i.source}</span> },
            ]} />
          </>
        )}
      </Card>
    </>
  );
}
