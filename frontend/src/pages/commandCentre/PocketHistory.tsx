/**
 * History from the synced Pocket HRMS tables: any range up to 92 days against the same-length period before it.
 * Daily composition, present % and late trends, a group x day heat map and the people with repeated lateness or absence.
 */
import { useState } from "react";
import { useApi, withQuery } from "../../api/useApi";
import { DataTable, ErrorNotice, Loading, Notice } from "../../components/ui";
import { ChartFrame, ChartOrTable, Columns, HBarList, Heatmap, SERIES, StackedColumns, StatTile, TrendChart } from "../../components/viz";
import { formatDate } from "../../format";
import { SCOPES, STATE_COLORS, type LiveState } from "./LiveToday";

interface Day { date: string; weekday: string; partial: boolean; expected: number; working: number; counts: Record<LiveState, number>;
  late: number; present_pct: number | null; median_in: string | null }
interface Summary { days: number; present_pct: number | null; late: number; late_per_day: number | null; absent_days: number;
  leave_days: number; on_duty_days: number; median_in: string | null }
interface LatePerson { code: string; name: string; department: string | null; location: string | null; late_days: number; avg_late_min: number; typical_in: string | null }
interface AbsentPerson { code: string; name: string; department: string | null; location: string | null; absent_days: number; leave_days: number; worked_days: number }
interface History {
  from: string; to: string; group: string; late_after: string; first_day: string | null; pocket_sales: number;
  days: Day[]; summary: Summary; previous: Summary & { from: string; to: string };
  heatmap: { dates: string[]; groups: string[]; values: (number | null)[][]; averages: (number | null)[]; people?: number[] };
  late_people: LatePerson[]; absent_people: AbsentPerson[];
}

const PRESETS: [number, string][] = [[7, "7 days"], [30, "30 days"], [90, "90 days"]];
const GROUPS: [string, string][] = [["location", "Location"], ["department", "Department"], ["manager", "Reporting manager"], ["category", "Category"]];
const STACK: [LiveState, string][] = [["in_office", "Present"], ["on_duty", "On duty"], ["leave", "On leave"], ["not_in", "Absent"], ["off", "Week off / holiday"]];

const iso = (d: Date) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
const back = (days: number) => { const d = new Date(); d.setDate(d.getDate() - days + 1); return iso(d); };
const diff = (a: number | null | undefined, b: number | null | undefined) =>
  a === null || a === undefined || b === null || b === undefined ? null : Math.round((a - b) * 10) / 10;
/** Edit distance, for spotting the same name spelt two ways in Pocket HRMS (e.g. SAHAANPUR and SAHARANPUR). */
function distance(a: string, b: string): number {
  const d = Array.from({ length: a.length + 1 }, (_, i) => [i, ...Array(b.length).fill(0)]);
  for (let j = 1; j <= b.length; j++) d[0][j] = j;
  for (let i = 1; i <= a.length; i++)
    for (let j = 1; j <= b.length; j++) d[i][j] = Math.min(d[i - 1][j] + 1, d[i][j - 1] + 1, d[i - 1][j - 1] + (a[i - 1] === b[j - 1] ? 0 : 1));
  return d[a.length][b.length];
}
export function lookAlikes(names: string[]): [string, string][] {
  const norm = (n: string) => n.toUpperCase().replace(/[^A-Z0-9]/g, "");
  const out: [string, string][] = [];
  for (let i = 0; i < names.length; i++)
    for (let j = i + 1; j < names.length; j++) {
      const a = norm(names[i]), b = norm(names[j]);
      if (a.length >= 5 && b.length >= 5 && a !== b && distance(a, b) <= (Math.min(a.length, b.length) >= 8 ? 2 : 1)) out.push([names[i], names[j]]);
    }
  return out;
}

const short = (isoDay: string) => new Date(`${isoDay}T00:00:00`).toLocaleDateString("en-IN", { day: "2-digit", month: "short" });

export function PocketHistory({ open, openDay }: { open: (title: string, path: string) => void; openDay: (d: string) => void }) {
  const [range, setRange] = useState<{ from: string; to: string; preset: number | null }>({ from: back(30), to: iso(new Date()), preset: 30 });
  const [scope, setScope] = useState("");
  const [group, setGroup] = useState("location");
  const { data, error, loading } = useApi<History>(withQuery("/v1/command-centre/history", { from: range.from, to: range.to, category: scope, group }));
  const groupLabel = GROUPS.find(([k]) => k === group)?.[1] ?? "Group";
  const people = (params: Record<string, string | undefined>) => withQuery("/v1/command-centre/live/people", { category: scope, ...params });

  const controls = (
    <div className="hist-controls">
      <div className="live-scope" role="group" aria-label="History range">
        {PRESETS.map(([n, l]) => (
          <button key={n} type="button" aria-pressed={range.preset === n} className={range.preset === n ? "on" : ""}
            onClick={() => setRange({ from: back(n), to: iso(new Date()), preset: n })}>{l}</button>
        ))}
      </div>
      <label className="live-day"><span>From</span>
        <input type="date" value={range.from} max={range.to} aria-label="History from" onChange={(e) => e.target.value && setRange({ ...range, from: e.target.value, preset: null })} />
      </label>
      <label className="live-day"><span>To</span>
        <input type="date" value={range.to} min={range.from} max={iso(new Date())} aria-label="History to" onChange={(e) => e.target.value && setRange({ ...range, to: e.target.value, preset: null })} />
      </label>
      <select value={scope} onChange={(e) => setScope(e.target.value)} aria-label="Who to include in history">
        {SCOPES.map(([k, l]) => <option key={k || "default"} value={k}>{l}</option>)}
      </select>
    </div>
  );

  if (!data) return <>{controls}{error ? <ErrorNotice error={error} /> : <Loading lines={5} />}</>;
  const s = data.summary, p = data.previous;
  const days = data.days;
  const labels = days.map((d) => `${d.weekday} ${short(d.date)}`);
  return (
    <div className={loading ? "hist dim" : "hist"}>
      {controls}
      {error && <ErrorNotice error={error} />}
      {!days.length ? (
        <Notice>Pocket HRMS has no attendance in this range.{data.first_day ? ` The first synced day is ${formatDate(data.first_day)}.` : ""}</Notice>
      ) : (
        <>
          <div className="kpi-grid hist-kpis">
            <StatTile label="Present" value={s.present_pct} unit="%" change={diff(s.present_pct, p.present_pct)}
              hint={`${s.days} working days · ${p.days ? `vs ${formatDate(p.from)} to ${formatDate(p.to)}` : "no earlier period synced"}`} />
            <StatTile label="Late per day" value={s.late_per_day} change={diff(s.late_per_day, p.late_per_day)} goodWhen="down"
              hint={`${s.late} late arrivals, after ${data.late_after}`} />
            <StatTile label="Absent (person-days)" value={s.absent_days} change={p.days ? s.absent_days - p.absent_days : null} goodWhen="down"
              hint="no punch and no leave or on duty" />
            <StatTile label="Leave (person-days)" value={s.leave_days} hint={`${s.on_duty_days} on duty`} />
            <div className="metric stat-tile">
              <span className="metric-label">Typical first punch</span>
              <span className="metric-value">{s.median_in ?? "–"}</span>
              <span className="metric-hint">median{p.median_in ? ` · earlier period ${p.median_in}` : ""}</span>
            </div>
          </div>

          <ChartFrame title="Where everyone was, day by day" subtitle="Present includes came-and-left · click a day to open it in Live"
            table={<DataTable rows={days} rowKey={(d) => d.date} pageSize={10} exportName="pocket-hrms-daily"
              columns={[{ header: "Day", render: (d) => `${d.weekday} ${formatDate(d.date)}${d.partial ? " (so far)" : ""}`, value: (d) => d.date },
                { header: "Expected", render: (d) => d.expected, value: (d) => d.expected },
                { header: "Present", render: (d) => d.counts.in_office + d.counts.left, value: (d) => d.counts.in_office + d.counts.left },
                { header: "On duty", render: (d) => d.counts.on_duty, value: (d) => d.counts.on_duty },
                { header: "Leave", render: (d) => d.counts.leave, value: (d) => d.counts.leave },
                { header: "Absent", render: (d) => d.counts.not_in, value: (d) => d.counts.not_in },
                { header: "Off", render: (d) => d.counts.off, value: (d) => d.counts.off },
                { header: "Late", render: (d) => d.late, value: (d) => d.late },
                { header: "Present %", render: (d) => (d.present_pct === null ? "–" : `${d.present_pct}%`), value: (d) => d.present_pct ?? -1 },
                { header: "First punch (median)", render: (d) => d.median_in ?? "–", value: (d) => d.median_in ?? "" }]} />}>
            <StackedColumns labels={labels} label="Where everyone was, by day" hatch={days.map((d) => d.partial)}
              onSelect={(i) => openDay(days[i].date)}
              series={STACK.map(([k, name]) => ({ key: k, name, color: STATE_COLORS[k],
                values: days.map((d) => (k === "in_office" ? d.counts.in_office + d.counts.left : d.counts[k])) }))} />
          </ChartFrame>

          <div className="hist-pair">
            <ChartFrame title="Present %" subtitle="present and on duty, of those not on week off · today is in Live, above"
              table={<DataTable rows={days} rowKey={(d) => d.date} pageSize={10}
                columns={[{ header: "Day", render: (d) => formatDate(d.date), value: (d) => d.date },
                  { header: "Present %", render: (d) => (d.present_pct === null ? "–" : `${d.present_pct}%`), value: (d) => d.present_pct ?? -1 }]} />}>
              <TrendChart points={days.filter((d) => !d.partial).map((d) => ({ date: d.date, value: d.present_pct }))} label="Present %" onSelect={openDay} height={220} />
            </ChartFrame>
            <ChartFrame title={`Late arrivals, after ${data.late_after}`} subtitle="click a day to see who"
              table={<DataTable rows={days} rowKey={(d) => d.date} pageSize={10}
                columns={[{ header: "Day", render: (d) => formatDate(d.date), value: (d) => d.date }, { header: "Late", render: (d) => d.late, value: (d) => d.late }]} />}>
              <Columns label="Late arrivals by day" unit=" late" height={220}
                bars={days.map((d) => ({ label: short(d.date), value: d.late, color: SERIES[1], note: d.date, ...(d.partial ? { label: `${short(d.date)} (so far)` } : {}) }))}
                onSelect={(b) => b.note && open(`Late on ${formatDate(b.note)}`, people({ date: b.note, late: "true" }))} />
            </ChartFrame>
          </div>

          <ChartFrame title={`Present % by ${groupLabel.toLowerCase()} and day`} subtitle="lowest average first · click a cell to see who was absent"
            actions={<select value={group} onChange={(e) => setGroup(e.target.value)} aria-label="Heat map rows">
              {GROUPS.map(([k, l]) => <option key={k} value={k}>{l}</option>)}</select>}
            table={<DataTable rows={data.heatmap.groups.map((g, i) => ({ g, avg: data.heatmap.averages[i] }))} rowKey={(r) => r.g} pageSize={15}
              columns={[{ header: groupLabel, render: (r) => r.g, value: (r) => r.g },
                { header: "Average present", render: (r) => (r.avg === null ? "–" : `${r.avg}%`), value: (r) => r.avg ?? -1 }]} />}>
            {lookAlikes(data.heatmap.groups).length > 0 && (
              <Notice kind="warn">
                These look like the same {groupLabel.toLowerCase()} spelt two ways in Pocket HRMS:{" "}
                {lookAlikes(data.heatmap.groups).map(([a, b]) => `${a} / ${b}`).join(", ")}. Correct it in the Pocket HRMS employee master and
                the rows join up after the next sync.
              </Notice>
            )}
            <Heatmap groups={data.heatmap.groups} dates={data.heatmap.dates} values={data.heatmap.values} averages={data.heatmap.averages}
              groupLabel={groupLabel} people={data.heatmap.people}
              onCell={(g, d) => open(`${groupLabel}: ${g}, absent on ${formatDate(d)}`, people({ date: d, group, name: g, state: "not_in" }))} />
          </ChartFrame>

          <div className="hist-pair">
            <section className="panel" aria-labelledby="late-p-h">
              <div className="panel-head"><h2 id="late-p-h">Late most often</h2><span className="muted small">{formatDate(data.from)} to {formatDate(data.to)}</span></div>
              <ChartOrTable label="Late most often"
                chart={<HBarList label="Late days per person" limit={10} color={SERIES[1]}
                  rows={data.late_people.map((r) => ({ label: r.name, value: r.late_days, display: `${r.late_days} day${r.late_days === 1 ? "" : "s"}`,
                    sub: `${r.code} · ${r.department ?? "–"} · about ${r.avg_late_min} min late, usually in at ${r.typical_in ?? "–"}` }))} />}
                table={<DataTable rows={data.late_people} rowKey={(r) => r.code} pageSize={8} exportName="late-most-often" empty="Nobody was late."
                columns={[{ header: "Name", render: (r) => <span><strong>{r.name}</strong><br /><span className="muted small">{r.code} · {r.department ?? "–"}</span></span>, value: (r) => r.name },
                  { header: "Late days", render: (r) => r.late_days, value: (r) => r.late_days },
                  { header: "Avg minutes late", render: (r) => r.avg_late_min, value: (r) => r.avg_late_min },
                  { header: "Typical in", render: (r) => r.typical_in ?? "–", value: (r) => r.typical_in ?? "" }]} />} />
            </section>
            <section className="panel" aria-labelledby="abs-p-h">
              <div className="panel-head"><h2 id="abs-p-h">Absent most often</h2><span className="muted small">no punch, no leave or on duty</span></div>
              <ChartOrTable label="Absent most often"
                chart={<HBarList label="Days absent, on leave and worked per person" limit={10}
                  legend={[{ name: "Absent", color: STATE_COLORS.not_in }, { name: "On leave", color: STATE_COLORS.leave }, { name: "Worked", color: STATE_COLORS.in_office }]}
                  rows={data.absent_people.map((r) => ({ label: r.name, value: r.absent_days, display: `${r.absent_days} absent`, sub: `${r.code} · ${r.department ?? "–"}`,
                    segments: [{ key: "a", name: "Absent days", value: r.absent_days, color: STATE_COLORS.not_in },
                               { key: "l", name: "Leave days", value: r.leave_days, color: STATE_COLORS.leave },
                               { key: "w", name: "Worked days", value: r.worked_days, color: STATE_COLORS.in_office }] }))} />}
                table={<DataTable rows={data.absent_people} rowKey={(r) => r.code} pageSize={8} exportName="absent-most-often" empty="Nobody was absent."
                columns={[{ header: "Name", render: (r) => <span><strong>{r.name}</strong><br /><span className="muted small">{r.code} · {r.department ?? "–"}</span></span>, value: (r) => r.name },
                  { header: "Absent days", render: (r) => r.absent_days, value: (r) => r.absent_days },
                  { header: "Leave days", render: (r) => r.leave_days, value: (r) => r.leave_days },
                  { header: "Worked days", render: (r) => r.worked_days, value: (r) => r.worked_days }]} />} />
            </section>
          </div>
          <p className="muted small">Source: Pocket HRMS APIs (synced). Days Pocket HRMS has no data for are left out, not counted as absent; today counts as "so far".</p>
        </>
      )}
    </div>
  );
}
