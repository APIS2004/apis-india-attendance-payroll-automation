import { useState, type ReactNode } from "react";
import { Link, useNavigate } from "react-router-dom";
import { useApi, withQuery } from "../api/useApi";
import { LineChart } from "../components/charts";
import { Badge, DataTable, ErrorNotice, Loading, Notice, PageHeader, type BadgeKind, type Column } from "../components/ui";
import { formatDate as fmtDate, formatDateTime } from "../format";

interface Named { name: string; count: number }
interface Attention { key: string; title: string; count: number; severity: "fail" | "warn" | "info"; source: string; rule: string; date: string | null; link: string }
interface ModuleState { module: string; name: string; status: "ok" | "warn" | "fail" | "pending"; detail: string; link: string }
interface ApiStatus { label: string; status: string; next_due: string | null; last_success: { finished_at: string | null; fetched: number } | null }
interface Summary {
  generated_at: string;
  workforce: { synced: boolean; last_synced: string | null; total: number; active: number; inactive: number; missing_from_pocket: number;
    by_category: Named[]; by_department: Named[]; by_location: Named[]; by_hod: Named[] };
  attendance: null | { source: string; date: string; employees: number; tracked: number; attendance_pct: number | null; present: number; absent: number;
    half_day: number; leave: number; on_duty: number; wfh: number; missing_punch: number; late: number; left_early: number;
    by_hod: { name: string; employees: number; attendance_pct: number | null }[]; trend: { date: string; attendance_pct: number | null; absent?: number; late?: number; missing_punch?: number; present?: number }[];
    by_location?: GroupRow[]; location_source?: string | null; by_manager?: GroupRow[]; manager_source?: string };
  punches: null | { source: string; date: string; records: number; both_punches: number; single_punch: number; no_punch: number; unmatched: number };
  sales: { source: string; sales_workforce_pocket: number; latest: null | { date: string; people: number; attendance_pct: number | null; present: number;
    absent: number; needs_checking: number; complete: boolean; missing_reports: string[];
    pocket_match?: { available: boolean; matched: number; unmatched: number; counts: Record<string, number> }; files: { report_id: string; name: string; uploaded: boolean }[] } };
  sync: { token_configured: boolean; apis: Record<string, ApiStatus> };
  data_health: { conflicts: Record<string, number>; conflicts_total: number };
  modules: ModuleState[];
  attention: Attention[];
}
export interface Drill { title: string; path: string; source?: string }
interface PersonRow { code: string; name: string | null; department?: string | null; hod?: string | null; status?: string; in?: string | null;
  out?: string | null; designation?: string | null; location?: string | null; category?: string | null; detail?: string; kind?: string; flags?: string[] }

const MODULE_KIND: Record<ModuleState["status"], BadgeKind> = { ok: "ok", warn: "warn", fail: "fail", pending: "info" };
const MODULE_WORD: Record<ModuleState["status"], string> = { ok: "Healthy", warn: "Attention", fail: "Action needed", pending: "Pending configuration" };
const CONFLICT_LABEL: Record<string, string> = {
  NOT_IN_POCKET: "Not in Pocket HRMS", STATUS: "Status differs", NAME: "Name differs", DEPARTMENT: "Department differs",
  DUPLICATE_CODE: "Duplicate code", MISSING_FROM_POCKET: "No longer in Pocket HRMS", HOD: "HOD differs",
};

export function when(iso: string | null | undefined): string {
  return iso ? formatDateTime(iso) : "never";
}

/** A key number that opens the list of people behind it. */
interface Delta { by: number | null; vs: string; goodWhen: "up" | "down"; unit?: string }

/** "+2 vs 12-Nov" against the previous processed day; colour AND arrow AND words say whether it is better. */
function DeltaMini({ d }: { d: Delta }) {
  if (d.by === null) return null;
  const dir = d.by === 0 ? "flat" : d.by > 0 ? "up" : "down";
  const cls = dir === "flat" ? "flat" : dir === d.goodWhen ? "good" : "bad";
  return (
    <span className={`delta-mini delta ${cls}`} title={`Change against ${d.vs}`}>
      <span aria-hidden="true">{dir === "up" ? "▲" : dir === "down" ? "▼" : "■"}</span> {d.by > 0 ? "+" : ""}{d.by}{d.unit ?? ""}
      <span className="sr-only"> against {d.vs}{cls === "good" ? ", better" : cls === "bad" ? ", worse" : ""}</span>
    </span>
  );
}

function Metric({ label, value, hint, tone, onOpen, delta }: { label: string; value: ReactNode; hint?: ReactNode; tone?: BadgeKind; onOpen?: () => void; delta?: Delta }) {
  const body = (
    <>
      <span className="metric-label">{label}</span>
      <span className={`metric-value${tone ? ` tone-${tone}` : ""}`}>{value ?? "—"}{delta && <DeltaMini d={delta} />}</span>
      {hint && <span className="metric-hint">{hint}</span>}
    </>
  );
  return onOpen ? <button type="button" className="metric metric-link" onClick={onOpen}>{body}</button> : <div className="metric">{body}</div>;
}

/** Ranked counts; each row opens its people. */
function BarList({ items, onOpen, empty = "No data" }: { items: Named[]; onOpen: (name: string) => void; empty?: string }) {
  if (!items.length) return <p className="muted small">{empty}</p>;
  const max = Math.max(...items.map((i) => i.count), 1);
  return (
    <ul className="barlist">
      {items.map((i) => (
        <li key={i.name}>
          <button type="button" onClick={() => onOpen(i.name)}>
            <span className="barlist-name">{i.name}</span>
            <span className="barlist-track"><span style={{ width: `${(100 * i.count) / max}%` }} /></span>
            <span className="barlist-count num">{i.count}</span>
          </button>
        </li>
      ))}
    </ul>
  );
}

export function DrillPanel({ drill, onClose }: { drill: Drill; onClose: () => void }) {
  const { data, error, loading } = useApi<{ total: number; rows: PersonRow[]; source: string; date?: string }>(drill.path);
  const conflict = drill.path.includes("/conflicts");
  const columns: Column<PersonRow>[] = conflict
    ? [{ header: "Code", render: (r) => r.code }, { header: "Check", render: (r) => CONFLICT_LABEL[r.kind ?? ""] ?? r.kind }, { header: "Detail", render: (r) => r.detail }]
    : [{ header: "Code", render: (r) => r.code }, { header: "Name", render: (r) => r.name ?? "—" },
      { header: "Department", render: (r) => r.department ?? "—" }, { header: "HOD", render: (r) => r.hod ?? "—" },
      ...(drill.path.includes("/attendance")
        ? [{ header: "Status", render: (r: PersonRow) => (r.status ?? "").replace(/_/g, " ") }, { header: "In", render: (r: PersonRow) => r.in ?? "—" },
           { header: "Out", render: (r: PersonRow) => r.out ?? "—" }]
        : [{ header: "Designation", render: (r: PersonRow) => r.designation ?? "—" }, { header: "Location", render: (r: PersonRow) => r.location ?? "—" },
           { header: "Status", render: (r: PersonRow) => r.status ?? "—" }])];
  return (
    <div className="modal-scrim" role="presentation" onClick={onClose}>
      <div className="modal drill" role="dialog" aria-modal="true" aria-label={drill.title} onClick={(e) => e.stopPropagation()}>
        <div className="modal-head">
          <div>
            <h2>{drill.title}</h2>
            {data && <p className="muted small">{data.total} record(s) · Source: {data.source}{data.date ? ` · ${fmtDate(data.date)}` : ""}</p>}
          </div>
          <button type="button" className="btn btn-ghost btn-small" onClick={onClose}>Close</button>
        </div>
        {loading && <Loading lines={4} />}
        {error && <ErrorNotice error={error} />}
        {data && <DataTable rows={data.rows} columns={columns} rowKey={(r) => `${r.code}-${r.kind ?? ""}`} search exportName={drill.title}
          pageSize={25} empty="Nobody in this list." />}
      </div>
    </div>
  );
}

interface GroupRow { name: string; employees: number; tracked: number; attendance_pct: number | null; absent: number; missing_punch: number }

export function CommandCentrePage() {
  const { data, error, loading, reload } = useApi<Summary>("/v1/command-centre");
  const navigate = useNavigate();
  const [drill, setDrill] = useState<Drill | null>(null);
  const open = (title: string, path: string) => setDrill({ title, path });

  // One header for every state (loading, error, data), so the page does not re-mount its title when data arrives.
  const header = (
    <PageHeader title="Command Centre"
      subtitle={<>Workforce Intelligence | Attendance Operations | HR Analytics{data ? ` · updated ${when(data.generated_at)}` : ""}</>}
      actions={<button type="button" className="btn btn-ghost btn-small" onClick={reload} disabled={loading}>Refresh</button>} />
  );
  if (!data) return <div className="command-centre">{header}{error ? <ErrorNotice error={error} /> : <Loading lines={6} />}</div>;
  const { workforce: w, attendance: a, punches: p, sales, sync } = data;
  const sl = sales.latest;
  const prev = a && a.trend.length > 1 ? a.trend[a.trend.length - 2] : null;
  const cur = a && a.trend.length ? a.trend[a.trend.length - 1] : null;
  const dl = (k: "attendance_pct" | "absent" | "late" | "missing_punch" | "present", goodWhen: "up" | "down", unit = ""): Delta | undefined =>
    prev && cur && prev[k] !== undefined && cur[k] !== undefined && prev[k] !== null && cur[k] !== null
      ? { by: Math.round(((cur[k] as number) - (prev[k] as number)) * 10) / 10, vs: fmtDate(prev.date), goodWhen, unit } : undefined;
  const att = (status: string, flag?: string) => withQuery("/v1/command-centre/attendance", { date: a?.date, status, flag });
  const wf = (params: Record<string, string>) => withQuery("/v1/command-centre/workforce", params);

  return (
    <div className="command-centre">
      {header}
      {error && <ErrorNotice error={error} />}

      <section aria-label="Module status" className="module-strip">
        {data.modules.map((m) => (
          <Link key={m.module} to={m.link} className={`module-tile status-${m.status}`}>
            <span className="module-code">{m.module}</span>
            <span className="module-name">{m.name}</span>
            <Badge kind={MODULE_KIND[m.status]}>{MODULE_WORD[m.status]}</Badge>
            <span className="module-detail">{m.detail}</span>
          </Link>
        ))}
      </section>

      <div className="metric-groups">
        <section aria-labelledby="kf-wf" className="metric-group">
          <h2 id="kf-wf" className="metric-group-title">Workforce <span className="muted small">Pocket HRMS{w.synced ? "" : " · not synchronised yet"}</span></h2>
          <div className="metrics metrics-4">
            <Metric label="Total employees" value={w.synced ? w.total : "—"} hint="Pocket HRMS master"
              onOpen={w.synced ? () => open("All employees", wf({ state: "all" })) : undefined} />
            <Metric label="Active" value={w.synced ? w.active : "—"} tone="ok" onOpen={w.synced ? () => open("Active employees", wf({ state: "active" })) : undefined} />
            <Metric label="Inactive" value={w.synced ? w.inactive : "—"} onOpen={w.synced ? () => open("Inactive employees", wf({ state: "inactive" })) : undefined} />
            <Metric label="Sales workforce" value={w.synced ? sales.sales_workforce_pocket : "—"} hint="Active, category Sales"
              onOpen={w.synced ? () => open("Sales workforce", wf({ category: "Sales" })) : undefined} />
          </div>
        </section>
        <section aria-labelledby="kf-att" className="metric-group">
          <h2 id="kf-att" className="metric-group-title">Head Office attendance <span className="muted small">{a ? `${fmtDate(a.date)} · change vs previous processed day` : "no day processed yet"}</span></h2>
          <div className="metrics metrics-6">
            <Metric label="Attendance" value={a?.attendance_pct === null || a?.attendance_pct === undefined ? "—" : `${a.attendance_pct}%`}
              delta={dl("attendance_pct", "up", " pts")} hint="Trend and projection" onOpen={a ? () => navigate("/analytics") : undefined} />
            <Metric label="Present" value={a ? a.present + a.on_duty + a.wfh : "—"} tone="ok" delta={dl("present", "up")}
              hint="incl. on duty / WFH" onOpen={a ? () => open("Present", att("PRESENT")) : undefined} />
            <Metric label="Absent" value={a?.absent} tone={a?.absent ? "fail" : undefined} delta={dl("absent", "down")}
              onOpen={a ? () => open("Absent", att("ABSENT")) : undefined} />
            <Metric label="Half day" value={a?.half_day} onOpen={a ? () => open("Half day", att("HALF_DAY")) : undefined} />
            <Metric label="Missing punch" value={a?.missing_punch} tone={a?.missing_punch ? "warn" : undefined} delta={dl("missing_punch", "down")}
              onOpen={a ? () => open("Missing punch", att("MISSING_PUNCH")) : undefined} />
            <Metric label="Late arrivals" value={a?.late} tone={a?.late ? "warn" : undefined} delta={dl("late", "down")} onOpen={a ? () => open("Late arrivals", att("", "LATE")) : undefined} />
          </div>
        </section>
      </div>

      <div className="cc-grid">
        <section className="panel cc-attention" aria-labelledby="att-h">
          <div className="panel-head"><h2 id="att-h">HR attention required</h2><span className="muted small">{data.attention.length} item(s)</span></div>
          {data.attention.length === 0 ? <p className="muted">Nothing needs attention in the processed data.</p> : (
            <ul className="attention-list">
              {data.attention.map((i) => (
                <li key={i.key} className={`sev-${i.severity}`}>
                  <span className="att-count num">{i.count}</span>
                  <span className="att-body">
                    <strong>{i.title}</strong>
                    <span className="att-why">{i.rule}</span>
                    <span className="att-src">{i.source}{i.date ? ` · ${fmtDate(i.date)}` : ""}</span>
                  </span>
                  {i.key.startsWith("conflict_")
                    ? <button type="button" className="btn btn-ghost btn-small"
                        onClick={() => open(i.title, withQuery("/v1/command-centre/conflicts", { kind: i.key.slice(9).toUpperCase() }))}>View</button>
                    : <Link className="btn btn-ghost btn-small" to={i.link}>Open</Link>}
                </li>
              ))}
            </ul>
          )}
        </section>

        <section className="panel" aria-labelledby="dh-h">
          <div className="panel-head"><h2 id="dh-h">Data health</h2><Link to="/sync-centre" className="small">Sync centre</Link></div>
          <dl className="facts">
            {Object.entries(sync.apis).map(([k, api]) => (
              <div key={k}><dt>{api.label}</dt><dd><Badge kind={api.status === "SUCCESS" ? "ok" : api.status === "FAILED" ? "fail" : "warn"}>
                {api.status.replace(/_/g, " ").toLowerCase()}</Badge> last OK {when(api.last_success?.finished_at)}, next {when(api.next_due)}</dd></div>
            ))}
            <div><dt>Employee records</dt><dd>{w.total} synchronised{w.missing_from_pocket ? `, ${w.missing_from_pocket} no longer returned` : ""}</dd></div>
            <div><dt>Punch records</dt><dd>{p ? `${p.records} on ${fmtDate(p.date)} (${p.unmatched} unmatched)` : "none yet"}</dd></div>
            <div><dt>Bizom reports</dt><dd>{sl ? sl.files.map((f) => (
              <Badge key={f.report_id} kind={f.uploaded ? "ok" : "fail"}>{f.report_id} {f.uploaded ? "uploaded" : "missing"}</Badge>)) : "no day uploaded"}</dd></div>
            <div><dt>Data checks</dt><dd>{data.data_health.conflicts_total
              ? Object.entries(data.data_health.conflicts).map(([kind, n]) => (
                  <button key={kind} type="button" className="chip" onClick={() => open(CONFLICT_LABEL[kind] ?? kind, withQuery("/v1/command-centre/conflicts", { kind }))}>
                    {CONFLICT_LABEL[kind] ?? kind}: {n}</button>))
              : "no conflicts between Pocket HRMS and the local masters"}</dd></div>
          </dl>
        </section>
      </div>

      <div className="cc-grid three">
        <section className="panel" aria-labelledby="dept-h">
          <div className="panel-head"><h2 id="dept-h">Workforce by department</h2><span className="muted small">active</span></div>
          <BarList items={w.by_department} onOpen={(n) => open(`Department: ${n}`, wf({ department: n }))} empty="Not synchronised yet" />
        </section>
        <section className="panel" aria-labelledby="loc-h">
          <div className="panel-head"><h2 id="loc-h">Workforce by location</h2><span className="muted small">active</span></div>
          <BarList items={w.by_location} onOpen={(n) => open(`Location: ${n}`, wf({ location: n }))} empty="Not synchronised yet" />
        </section>
        <section className="panel" aria-labelledby="hodw-h">
          <div className="panel-head"><h2 id="hodw-h">Workforce by HOD</h2><span className="muted small">active</span></div>
          <BarList items={w.by_hod} onOpen={(n) => open(`HOD: ${n}`, wf({ hod: n }))} empty="Not synchronised yet" />
        </section>
      </div>

      <div className="cc-grid">
        <section className="panel" aria-labelledby="hoda-h">
          <div className="panel-head"><h2 id="hoda-h">HOD-wise attendance</h2>{a && <span className="muted small">{fmtDate(a.date)} · lowest first</span>}</div>
          {!a ? <Notice>No Head Office day processed yet.</Notice> : (
            <DataTable rows={a.by_hod} rowKey={(r) => r.name} pageSize={10}
              columns={[{ header: "HOD", render: (r) => <button type="button" className="link-btn" onClick={() => open(`${r.name}: absent`, withQuery("/v1/command-centre/attendance", { date: a.date, status: "ABSENT", hod: r.name }))}>{r.name}</button>, value: (r) => r.name },
                        { header: "Employees", render: (r) => r.employees, value: (r) => r.employees },
                        { header: "Attendance %", render: (r) => r.attendance_pct === null ? "—" : `${r.attendance_pct}%`, value: (r) => r.attendance_pct ?? -1 }]} />
          )}
        </section>
        <section className="panel" aria-labelledby="trend-h">
          <div className="panel-head"><h2 id="trend-h">Attendance trend</h2><span className="muted small">Head Office, last processed days</span></div>
          {a && a.trend.length > 1
            ? <LineChart title="Attendance %" labels={a.trend.map((t) => fmtDate(t.date))} values={a.trend.map((t) => t.attendance_pct)} unit="%" />
            : <p className="muted small">A trend appears after two processed days.</p>}
          {sl && <p className="small">Sales {fmtDate(sl.date)}: {sl.present} present, {sl.absent} absent, {sl.needs_checking} need checking
            {sl.attendance_pct !== null ? ` · ${sl.attendance_pct}%` : ""} · <Link to="/sales">Sales attendance</Link></p>}
        </section>
      </div>

      {a && (
        <div className="cc-grid">
          <GroupPanel id="loc-h" title="Location-wise attendance" date={a.date} rows={a.by_location ?? []} source={a.location_source}
            label="Location" empty="Locations come from the Pocket HRMS employee master - not synchronised yet."
            onOpen={(n) => open(`Location: ${n}`, withQuery("/v1/command-centre/attendance", { date: a.date, location: n }))} />
          <GroupPanel id="mgr-h" title="Reporting-manager summary" date={a.date} rows={a.by_manager ?? []} source={a.manager_source}
            label="Reporting manager" empty="No reporting managers in the routing master."
            onOpen={(n) => open(`Reporting manager: ${n}`, withQuery("/v1/command-centre/attendance", { date: a.date, manager: n }))} />
        </div>
      )}

      {drill && <DrillPanel drill={drill} onClose={() => setDrill(null)} />}
    </div>
  );
}

function GroupPanel({ id, title, date, rows, source, label, empty, onOpen }: {
  id: string; title: string; date: string; rows: GroupRow[]; source?: string | null; label: string; empty: string; onOpen: (name: string) => void;
}) {
  return (
    <section className="panel" aria-labelledby={id}>
      <div className="panel-head"><h2 id={id}>{title}</h2><span className="muted small">{fmtDate(date)} · lowest first{source ? ` · ${source}` : ""}</span></div>
      {rows.length === 0 ? <p className="muted small">{empty}</p> : (
        <DataTable rows={rows} rowKey={(r) => r.name} pageSize={8} columns={[
          { header: label, render: (r) => <button type="button" className="link-btn" onClick={() => onOpen(r.name)}>{r.name}</button>, value: (r) => r.name },
          { header: "Employees", render: (r) => r.employees, value: (r) => r.employees },
          { header: "Attendance %", render: (r) => (r.attendance_pct === null ? "—" : `${r.attendance_pct}%`), value: (r) => r.attendance_pct ?? -1 },
          { header: "Absent", render: (r) => r.absent, value: (r) => r.absent },
          { header: "Missing punch", render: (r) => r.missing_punch, value: (r) => r.missing_punch },
        ]} />
      )}
    </section>
  );
}
