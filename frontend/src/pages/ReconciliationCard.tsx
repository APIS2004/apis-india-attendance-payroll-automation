import { useEffect } from "react";
import { useLocation } from "react-router-dom";
import { apiUrl } from "../api/client";
import { useApi } from "../api/useApi";
import { Card, DataTable, ErrorNotice, Loading } from "../components/ui";

interface Section<T> { available: boolean; note?: string; checked: number; counts: Record<string, number>; items: T[] }
export interface IdentityItem { code: string; name: string; kind: string; explanation: string; file_value: string | null; pocket_value: string | null }
export interface PunchItem {
  code: string; name: string; kind: string; explanation: string; file_in: string | null; file_out: string | null;
  api_in: string | null; api_out: string | null; in_minutes: number | null; out_minutes: number | null; status: string;
}
export interface DayStatusItem {
  code: string; name: string; kind: string; explanation: string; status: string; pocket_status: string | null;
  file_shift: string | null; pocket_shift: string | null; file_application: string | null; pocket_application: string | null;
}
export interface DayStatusSection extends Section<DayStatusItem> {
  api_only?: number;
  status_matrix: { module1: string; pocket: string; count: number }[];
  application_matrix: { module1: string; apply_type: string; apply_status: string; count: number }[];
}
export interface Reconciliation {
  date: string; employees: number; identity: Section<IdentityItem>;
  punches: Section<PunchItem> & { api_only?: number; api_only_codes?: string[] };
  day_status?: DayStatusSection;
}

const KIND: Record<string, string> = {
  NOT_IN_POCKET: "Not in Pocket HRMS", INACTIVE_IN_POCKET: "Not active in Pocket HRMS", NAME: "Name differs",
  DEPARTMENT: "Department differs", CATEGORY: "Category differs", IN_DIFFERS: "In time differs", OUT_DIFFERS: "Out time differs",
  BOTH_DIFFER: "In and out differ", ONLY_IN_FILE: "Only in the file", ONLY_IN_API: "Only in the API", NOT_IN_API: "No API record",
  SHIFT_DIFFERS: "Shift differs", APPLICATION_ONLY_IN_POCKET: "Application only in Pocket HRMS",
  APPLICATION_ONLY_IN_FILE: "Application only in the files", NOT_IN_DAY_STATUS: "No day-status record",
};
const STATUS_LABEL = (s: string) => s.replace(/_/g, " ").toLowerCase();

function DayStatusPart({ d }: { d: DayStatusSection }) {
  return (
    <>
      <p className="muted small">Pocket HRMS Get Attendance for the same day. The tables show how Module 1's statuses line up with
        Pocket HRMS's own day status and applications. HR uses them to approve a mapping before any day is built from the API;
        nothing is mapped automatically.</p>
      <div className="cc-grid">
        <DataTable rows={d.status_matrix} rowKey={(m) => `${m.module1}|${m.pocket}`} pageSize={10} exportName="day-status-matrix" columns={[
          { header: "Module 1 status", render: (m) => STATUS_LABEL(m.module1), value: (m) => m.module1 },
          { header: "Pocket HRMS status", render: (m) => m.pocket, value: (m) => m.pocket },
          { header: "People", render: (m) => m.count, value: (m) => m.count },
        ]} />
        <DataTable rows={d.application_matrix} rowKey={(m) => `${m.module1}|${m.apply_type}|${m.apply_status}`} pageSize={10}
          exportName="day-application-matrix" columns={[
            { header: "Module 1 status", render: (m) => STATUS_LABEL(m.module1), value: (m) => m.module1 },
            { header: "Pocket HRMS application", render: (m) => m.apply_type, value: (m) => m.apply_type },
            { header: "Application status", render: (m) => m.apply_status || "—", value: (m) => m.apply_status },
            { header: "People", render: (m) => m.count, value: (m) => m.count },
          ]} />
      </div>
      {d.items.length === 0 ? <p className="muted">No shift or application differences for the {d.checked} people.</p> : (
        <DataTable rows={d.items} rowKey={(i) => `${i.code}|${i.kind}`} pageSize={8} columns={[
          { header: "Code", render: (i) => i.code, value: (i) => i.code }, { header: "Name", render: (i) => i.name },
          { header: "Difference", render: (i) => <span className="badge badge-info">{KIND[i.kind] ?? i.kind}</span>, value: (i) => i.kind },
          { header: "In the files", render: (i) => (i.kind === "SHIFT_DIFFERS" ? i.file_shift : i.file_application) ?? STATUS_LABEL(i.status) },
          { header: "Pocket HRMS", render: (i) => (i.kind === "SHIFT_DIFFERS" ? i.pocket_shift : i.pocket_application ?? i.pocket_status) ?? "—" },
        ]} />
      )}
    </>
  );
}
const mins = (m: number | null) => (m == null || m === 0 ? "" : ` (${m > 0 ? "+" : ""}${m} min)`);

/** Module 1 day vs Pocket HRMS (phase P6). Information for HR only: it never changes the day's statuses, counts or emails. */
export function ReconciliationCard({ date }: { date: string }) {
  const rec = useApi<Reconciliation>(date ? `/v1/days/${date}/reconciliation` : null);
  const { hash } = useLocation();
  useEffect(() => {
    if (hash === "#reconcile" && rec.data) document.getElementById("reconcile")?.scrollIntoView?.({ block: "start" });
  }, [hash, rec.data]);
  const r = rec.data;
  const any = r && ((r.identity.available && r.identity.items.length) || (r.punches.available && r.punches.items.length)
    || (r.day_status?.available && r.day_status.items.length));
  return (
    <div id="reconcile">
      <Card title="Check against Pocket HRMS" actions={any
        ? <a className="btn btn-ghost btn-small" href={apiUrl(`/v1/days/${date}/reconciliation`, { format: "csv" })}>CSV</a> : undefined}>
        {rec.error && <ErrorNotice error={rec.error} />}
        {rec.loading || !r ? <Loading /> : (
          <>
            <p className="muted small">The day's statuses, counts and emails come from the uploaded files and are not changed by this
              check. Differences are data-quality items for HR to correct in Pocket HRMS or the employee master.</p>
            <h4>Employee master</h4>
            {!r.identity.available ? <p className="muted">{r.identity.note}</p>
              : r.identity.items.length === 0 ? <p className="muted">All {r.identity.checked} people match Pocket HRMS.</p> : (
                <DataTable rows={r.identity.items} rowKey={(i) => `${i.code}|${i.kind}`} pageSize={8} columns={[
                  { header: "Code", render: (i) => i.code, value: (i) => i.code }, { header: "Name", render: (i) => i.name },
                  { header: "Difference", render: (i) => <span className={`badge badge-${i.kind === "NAME" ? "info" : "warn"}`}>{KIND[i.kind] ?? i.kind}</span>, value: (i) => i.kind },
                  { header: "In the day", render: (i) => i.file_value ?? "—" }, { header: "Pocket HRMS", render: (i) => i.pocket_value ?? "—" },
                ]} />
              )}
            <h4>Punches</h4>
            {!r.punches.available ? <p className="muted">{r.punches.note}</p>
              : r.punches.items.length === 0 ? <p className="muted">All {r.punches.checked} people's punches match the Pocket HRMS API.</p> : (
                <>
                  <p className="muted small">{r.punches.counts.MATCH ?? 0} of {r.punches.checked} match.
                    {r.punches.api_only ? ` ${r.punches.api_only} more people are in the API but not in the file.` : ""}</p>
                  <DataTable rows={r.punches.items} rowKey={(i) => `${i.code}|${i.kind}`} pageSize={8} columns={[
                    { header: "Code", render: (i) => i.code, value: (i) => i.code }, { header: "Name", render: (i) => i.name },
                    { header: "Difference", render: (i) => <span className="badge badge-info">{KIND[i.kind] ?? i.kind}</span>, value: (i) => i.kind },
                    { header: "File in / out", render: (i) => `${i.file_in ?? "–"} / ${i.file_out ?? "–"}` },
                    { header: "API in / out", render: (i) => `${i.api_in ?? "–"}${mins(i.in_minutes)} / ${i.api_out ?? "–"}${mins(i.out_minutes)}` },
                    { header: "Day status", render: (i) => i.status },
                  ]} />
                </>
              )}
            {r.day_status && (
              <>
                <h4>Day status (Pocket HRMS Get Attendance)</h4>
                {!r.day_status.available ? <p className="muted">{r.day_status.note}</p> : <DayStatusPart d={r.day_status} />}
              </>
            )}
          </>
        )}
      </Card>
    </div>
  );
}
