/**
 * Live / Day / History views for the Head Office and Plant and Field Sales panels.
 *   Live     Pocket HRMS punches right now (auto-refreshed), against the average of the 14 days before today.
 *   Day      the processed day (Module 1 file or Bizom reports): rendered by the page, passed in.
 *   History  processed days over a range against the period before it, as a chart or a table.
 */
import { useState, type ReactNode } from "react";
import type { ApiError } from "../../api/client";
import { useApi, withQuery } from "../../api/useApi";
import { DataTable, ErrorNotice, Loading, Notice } from "../../components/ui";
import { ChartOrTable, MultiTrend, SERIES, StatTile } from "../../components/viz";
import { formatDate } from "../../format";
import { Kpi, type Delta } from "./Kpi";
import { minutesAgo, useLive, type Live } from "./LiveToday";

export type Mode = "live" | "day" | "history";

const iso = (d: Date) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
/** The day `n` days before today (0 = today). */
const daysAgo = (n: number) => { const d = new Date(); d.setDate(d.getDate() - n); return iso(d); };
const avg = (v: (number | null | undefined)[]) => {
  const n = v.filter((x): x is number => typeof x === "number");
  return n.length ? Math.round((n.reduce((a, b) => a + b, 0) / n.length) * 10) / 10 : null;
};
const diff = (a: number | null | undefined, b: number | null | undefined) =>
  a === null || a === undefined || b === null || b === undefined ? null : Math.round((a - b) * 10) / 10;
const pct = (v: number | null | undefined) => (v === null || v === undefined ? "–" : `${v}%`);

export function ModeTabs({ label, mode, setMode, modes }: {
  label: string; mode: Mode; setMode: (m: Mode) => void; modes: [Mode, string][];
}) {
  return (
    <div className="live-scope cc-modes" role="group" aria-label={label}>
      {modes.map(([k, l]) => (
        <button key={k} type="button" aria-pressed={mode === k} className={mode === k ? "on" : ""} onClick={() => setMode(k)}>{l}</button>
      ))}
    </div>
  );
}

interface PocketDay { date: string; partial: boolean; late: number; present_pct: number | null }
interface PocketHistory { days: PocketDay[]; summary: { present_pct: number | null; late_per_day: number | null };
  previous: { present_pct: number | null; late_per_day: number | null } }

/** Live KPIs from Pocket HRMS for one scope ("" = Head Office and Plant), each opening the people behind it. */
export function LiveKpis({ scope, open, empty, live }: {
  scope: string; open: (title: string, path: string) => void; empty?: ReactNode;
  /** the page's own live request for the same scope: shared, so the numbers are the same everywhere and fetched once */
  live?: { data: Live | null; error: ApiError | null };
}) {
  const own = useLive(scope, "location", "", !live);
  const { data, error } = live ?? own;
  const ref = useApi<PocketHistory>(withQuery("/v1/command-centre/history", { from: daysAgo(14), to: daysAgo(1), category: scope }));
  if (!data) return error ? <ErrorNotice error={error} /> : <Loading lines={3} />;
  if (data.expected === 0 && empty) return <>{empty}</>;
  const past = (ref.data?.days ?? []).filter((d) => !d.partial);
  const avgPct = avg(past.map((d) => d.present_pct));
  const avgLate = avg(past.map((d) => d.late));
  const vs = "the 14-day average";
  const dPct: Delta | undefined = data.is_today && avgPct !== null && data.present_pct != null
    ? { by: diff(data.present_pct, avgPct), vs, goodWhen: "up", unit: " pts" } : undefined;
  const dLate: Delta | undefined = data.is_today && avgLate !== null ? { by: diff(data.late, avgLate), vs, goodWhen: "down" } : undefined;
  const c = data.counts;
  const people = (title: string, params: Record<string, string>) =>
    () => open(title, withQuery("/v1/command-centre/live/people", { category: scope, date: data.is_today ? undefined : data.date ?? undefined, ...params }));
  return (
    <>
      {!data.is_today && <Notice>No punches for today yet. Showing {data.date ? formatDate(data.date) : "the latest day"}.</Notice>}
      <div className="kpis">
        <Kpi label={data.is_today ? "Present now" : "Present"} value={data.present_pct} unit="%" decimals={1} delta={dPct}
          trend={[...past.map((d) => d.present_pct), data.present_pct]} hint={`${c.in_office + c.left + c.on_duty} of ${data.expected - c.off}`} />
        <Kpi label={data.labels.in_office} value={c.in_office} tone="ok" onOpen={people(data.labels.in_office, { state: "in_office" })} />
        <Kpi label={data.labels.left} value={c.left} onOpen={people(data.labels.left, { state: "left" })} />
        <Kpi label="Leave / on duty" value={c.leave + c.on_duty} hint={`${c.leave} leave · ${c.on_duty} on duty`}
          onOpen={people("On leave", { state: "leave" })} />
        <Kpi label={data.labels.not_in} value={c.not_in} tone={c.not_in ? "fail" : undefined} onOpen={people(data.labels.not_in, { state: "not_in" })} />
        <Kpi label={`Late, after ${data.late_after ?? "the limit"}`} value={data.late} tone={data.late ? "warn" : undefined} delta={dLate}
          trend={[...past.map((d) => d.late), data.late]} onOpen={people("Late arrivals", { late: "true" })} />
      </div>
      <p className="muted small cc-live-foot">
        <span className="live-dot" aria-hidden="true" /> Pocket HRMS · punches synced {minutesAgo(data.synced.attendance)} · {data.expected} people
        {data.median_in ? ` · typical first punch ${data.median_in}` : ""}{avgPct !== null ? ` · 14-day average ${avgPct}%` : ""}
      </p>
    </>
  );
}

interface ModuleDay { date: string; employees: number; attendance_pct: number | null; present: number; absent: number; late: number;
  half_day_leave: number; missing_punch?: number; needs_checking?: number; complete?: boolean }
interface ModuleSummary { days: number; attendance_pct: number | null; present_per_day: number | null; absent_per_day: number | null;
  late_per_day: number | null; missing_punch_per_day: number | null; needs_checking_per_day: number | null; complete_days: number }
interface ModuleHistoryData { from: string; to: string; days: ModuleDay[]; summary: ModuleSummary; previous: ModuleSummary & { from: string; to: string } }

const PRESETS: [number, string][] = [[7, "7 days"], [30, "30 days"], [90, "90 days"]];

/** Processed days over a range: Module 1 (with Pocket HRMS present % beside it) or Bizom, as tiles plus a chart or a table. */
export function ModuleHistory({ module, onPickDay }: { module: "ho" | "sales"; onPickDay: (date: string) => void }) {
  const [preset, setPreset] = useState(30);
  const from = daysAgo(preset - 1), to = daysAgo(0);
  const { data, error, loading } = useApi<ModuleHistoryData>(withQuery("/v1/command-centre/module-history", { module, from, to }));
  const pocket = useApi<PocketHistory>(module === "ho" ? withQuery("/v1/command-centre/history", { from, to, category: "" }) : null);
  const name = module === "ho" ? "Module 1" : "Bizom";
  const controls = (
    <div className="live-scope" role="group" aria-label={`${name} history range`}>
      {PRESETS.map(([n, l]) => <button key={n} type="button" aria-pressed={preset === n} className={preset === n ? "on" : ""} onClick={() => setPreset(n)}>{l}</button>)}
    </div>
  );
  if (!data) return <div className="cc-mh">{controls}{error ? <ErrorNotice error={error} /> : <Loading lines={4} />}</div>;
  const s = data.summary, p = data.previous;
  const pk = module === "ho" ? pocket.data : null;
  const pkDays = new Map((pk?.days ?? []).filter((d) => !d.partial).map((d) => [d.date, d.present_pct] as const));
  const byDate = new Map(data.days.map((d) => [d.date, d] as const));
  const dates = [...new Set([...byDate.keys(), ...pkDays.keys()])].sort();
  const vsHint = p.days ? `vs ${formatDate(p.from)} to ${formatDate(p.to)}` : "no earlier days processed";
  const tiles = module === "ho" ? (
    <>
      <StatTile label="Attendance (Module 1)" value={s.attendance_pct} unit="%" change={diff(s.attendance_pct, p.attendance_pct)} hint={`${s.days} processed days · ${vsHint}`} />
      <StatTile label="Present (Pocket punches)" value={pk?.summary.present_pct ?? null} unit="%" change={diff(pk?.summary.present_pct, pk?.previous.present_pct)} hint="Head Office and Plant, from the punches" />
      <StatTile label="Absent per day" value={s.absent_per_day} change={diff(s.absent_per_day, p.absent_per_day)} goodWhen="down" />
      <StatTile label="Late per day" value={s.late_per_day} change={diff(s.late_per_day, p.late_per_day)} goodWhen="down" />
      <StatTile label="Missing punch per day" value={s.missing_punch_per_day} change={diff(s.missing_punch_per_day, p.missing_punch_per_day)} goodWhen="down" />
    </>
  ) : (
    <>
      <StatTile label="Attendance" value={s.attendance_pct} unit="%" change={diff(s.attendance_pct, p.attendance_pct)} hint={`${s.days} Bizom days · ${vsHint}`} />
      <StatTile label="Present per day" value={s.present_per_day} change={diff(s.present_per_day, p.present_per_day)} />
      <StatTile label="Absent per day" value={s.absent_per_day} change={diff(s.absent_per_day, p.absent_per_day)} goodWhen="down" />
      <StatTile label="Needs checking per day" value={s.needs_checking_per_day} change={diff(s.needs_checking_per_day, p.needs_checking_per_day)} goodWhen="down" />
      <StatTile label="All 3 reports" value={s.complete_days} unit={` of ${s.days}`} hint="days with every Bizom report" />
    </>
  );
  const series = module === "ho"
    ? [{ name: "Module 1 attendance", values: dates.map((d) => byDate.get(d)?.attendance_pct ?? null), color: SERIES[0] },
       { name: "Pocket present", values: dates.map((d) => pkDays.get(d) ?? null), color: SERIES[1] }]
    : [{ name: "Field Sales attendance", values: dates.map((d) => byDate.get(d)?.attendance_pct ?? null), color: SERIES[1] }];
  const rows = dates.map((d) => ({ date: d, m: byDate.get(d) ?? null, pocket: pkDays.get(d) ?? null }));
  const num = (v: number | undefined | null) => (v === undefined || v === null ? "–" : v);
  const table = (
    <DataTable rows={rows} rowKey={(r) => r.date} pageSize={10} exportName={`${module === "ho" ? "module1" : "bizom"}-history`}
      columns={[
        { header: "Day", render: (r) => formatDate(r.date), value: (r) => r.date },
        { header: "Attendance", render: (r) => pct(r.m?.attendance_pct), value: (r) => r.m?.attendance_pct ?? -1 },
        ...(module === "ho" ? [{ header: "Pocket present", render: (r: typeof rows[number]) => pct(r.pocket), value: (r: typeof rows[number]) => r.pocket ?? -1 }] : []),
        { header: "Present", render: (r) => num(r.m?.present), value: (r) => r.m?.present ?? -1 },
        { header: "Absent", render: (r) => num(r.m?.absent), value: (r) => r.m?.absent ?? -1 },
        { header: "Late", render: (r) => num(r.m?.late), value: (r) => r.m?.late ?? -1 },
        ...(module === "ho"
          ? [{ header: "Missing punch", render: (r: typeof rows[number]) => num(r.m?.missing_punch), value: (r: typeof rows[number]) => r.m?.missing_punch ?? -1 }]
          : [{ header: "Needs checking", render: (r: typeof rows[number]) => num(r.m?.needs_checking), value: (r: typeof rows[number]) => r.m?.needs_checking ?? -1 },
             { header: "Reports", render: (r: typeof rows[number]) => (r.m ? (r.m.complete ? "3 of 3" : "incomplete") : "–"), value: (r: typeof rows[number]) => (r.m?.complete ? 1 : 0) }]),
      ]} />
  );
  return (
    <div className={loading ? "cc-mh dim" : "cc-mh"}>
      {controls}
      {!dates.length ? <Notice>No {name} days processed in this range.</Notice> : (
        <>
          <div className="kpi-grid cc-mh-tiles">{tiles}</div>
          <ChartOrTable label={`${name} history`} table={table}
            chart={dates.length > 1
              ? <MultiTrend dates={dates} series={series} unit="%" height={220} label={`${name} attendance by day`}
                  onSelect={(d) => byDate.has(d) && onPickDay(d)} />
              : <p className="muted small">A trend appears after two days.</p>} />
          <p className="muted small">Click a day on the chart to open it.{module === "ho" ? " Module 1 is the processed file; Pocket present is straight from the punches." : ""}</p>
        </>
      )}
    </div>
  );
}
