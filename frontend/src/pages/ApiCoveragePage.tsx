// API mode (Pocket HRMS): what the APIs deliver right now for each attendance input, and what is still manual.
// Live from the stored sync results (GET /v1/api-mode/coverage), refreshed every minute.
import { useEffect } from "react";
import { Link } from "react-router-dom";
import { useApi } from "../api/useApi";
import { Badge, Card, ErrorNotice, KpiCard, Loading, Notice, PageHeader } from "../components/ui";
import { formatDateTime } from "../format";

type Status = "API" | "PARTIAL" | "MANUAL" | "MISSING";
interface Sync { type: string; status: string; at: string | null; stale: boolean; error: string | null }
interface Row {
  key: string; area: string; need: string; replaces: string; source: string; status: Status;
  have: number | null; of: number | null; pct: number | null; last_sync: Sync | null; note: string;
}
interface Coverage {
  generated_at: string; rows: Row[]; summary: Record<Status, number>;
  readiness: { mode: string; ready: boolean; blockers: string[]; still_manual: string[] };
}

const STATUS: Record<Status, { label: string; kind: "ok" | "warn" | "info" | "fail" }> = {
  API: { label: "From API", kind: "ok" },
  PARTIAL: { label: "API, incomplete", kind: "warn" },
  MANUAL: { label: "Manual", kind: "info" },
  MISSING: { label: "Missing", kind: "fail" },
};
const MODE: Record<string, string> = { off: "Off (files only)", parallel: "Parallel run (compare only)", on: "On (built from Pocket HRMS)" };

function SyncCell({ sync }: { sync: Sync | null }) {
  if (!sync) return <span className="muted">—</span>;
  if (sync.status === "NEVER") return <span className="muted">Never synced</span>;
  return (
    <span className={sync.status !== "SUCCESS" || sync.stale ? "cov-bad" : undefined}>
      {sync.at ? formatDateTime(sync.at) : "—"}
      {sync.status !== "SUCCESS" ? ` · ${sync.status.toLowerCase()}` : sync.stale ? " · out of date" : ""}
    </span>
  );
}

function CoverageCell({ row }: { row: Row }) {
  if (row.have === null || row.of === null) return <span className="muted">—</span>;
  return (
    <div className="cov-meter" title={`${row.have} of ${row.of}`}>
      <span>{row.have.toLocaleString("en-IN")} of {row.of.toLocaleString("en-IN")}{row.pct !== null ? ` (${row.pct}%)` : ""}</span>
      {row.pct !== null && <span className="cov-bar" aria-hidden="true"><span style={{ width: `${Math.min(100, row.pct)}%` }} /></span>}
    </div>
  );
}

export function ApiCoveragePage() {
  const cov = useApi<Coverage>("/v1/api-mode/coverage");
  const { reload } = cov;
  useEffect(() => {
    const t = setInterval(reload, 60_000);
    return () => clearInterval(t);
  }, [reload]);
  const d = cov.data;
  const areas = d ? [...new Set(d.rows.map((r) => r.area))] : [];

  return (
    <>
      <PageHeader title="API mode (Pocket HRMS)"
        subtitle="What the APIs deliver right now for each attendance input, and what is still manual. Updates every minute."
        actions={<Link className="btn btn-ghost btn-small" to="/api-mode/settings">API mode settings</Link>} />
      {cov.error && <ErrorNotice error={cov.error} />}
      {cov.loading && !d && <Loading lines={6} />}
      {d && (
        <>
          <div className="kpi-grid kpi-grid-4">
            <KpiCard label="From API" value={d.summary.API} tone="ok" />
            <KpiCard label="API, incomplete" value={d.summary.PARTIAL} tone={d.summary.PARTIAL ? "warn" : undefined} />
            <KpiCard label="Manual" value={d.summary.MANUAL} tone="info" />
            <KpiCard label="Missing" value={d.summary.MISSING} tone={d.summary.MISSING ? "fail" : undefined}
              hint={`as of ${formatDateTime(d.generated_at)}`} />
          </div>

          <Card title="HO/Plant without daily uploads">
            <p>API mode is <strong>{MODE[d.readiness.mode] ?? d.readiness.mode}</strong>.{" "}
              {d.readiness.ready
                ? "Pocket HRMS covers the Attendance Summary and On Duty inputs. HR can switch API mode On in the settings."
                : "Before HR switches API mode On:"}</p>
            {!d.readiness.ready && <ul>{d.readiness.blockers.map((b) => <li key={b}>{b}</li>)}</ul>}
            <p className="small muted">Still manual whatever the mode: {d.readiness.still_manual.join(" · ")}.</p>
          </Card>

          {areas.map((area) => (
            <Card key={area} title={area}>
              <div className="table-wrap">
                <table className="data-table cov-table">
                  <thead>
                    <tr><th scope="col">Input</th><th scope="col">Source</th><th scope="col">Status</th><th scope="col">Coverage</th>
                      <th scope="col">Last sync</th></tr>
                  </thead>
                  <tbody>
                    {d.rows.filter((r) => r.area === area).map((r) => (
                      <tr key={r.key}>
                        <td><strong>{r.need}</strong><span className="cov-sub">Replaces: {r.replaces}</span>
                          {r.note && <span className="cov-sub">{r.note}</span>}</td>
                        <td>{r.source}</td>
                        <td><Badge kind={STATUS[r.status].kind}>{STATUS[r.status].label}</Badge></td>
                        <td><CoverageCell row={r} /></td>
                        <td><SyncCell sync={r.last_sync} /></td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </Card>
          ))}
          {d.summary.MANUAL > 0 && (
            <Notice kind="info">Manual inputs stay possible on Data upload, the routing masters and Staff &amp; routing.
              Each manual value is shown with its source, so HR can see what came from Pocket HRMS and what was typed.</Notice>
          )}
        </>
      )}
    </>
  );
}
