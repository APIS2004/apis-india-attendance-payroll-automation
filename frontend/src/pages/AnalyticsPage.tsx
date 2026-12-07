import { useState } from "react";
import { useNavigate } from "react-router-dom";
import { useApi, withQuery } from "../api/useApi";
import { DataTable, ErrorNotice, Loading, Notice, PageHeader } from "../components/ui";
import { ChartFrame, ColumnChart, GroupedColumns, Heatmap, SERIES, StatTile, TrendChart, fmtMonth } from "../components/viz";
import { formatDate } from "../format";
import { DrillPanel, type Drill } from "./CommandCentrePage";

interface Cmp { current: number | null; previous: number | null; change: number | null }
interface Fc { available: boolean; reason: string | null; method: string; points: { date: string; value: number; low: number; high: number; n: number }[];
  backtest?: { mae: number | null; days: number } }
interface HoDay { date: string; attendance_pct: number | null; employees: number; tracked: number; absent: number; missing_punch: number; leave: number; late: number; left_early: number; avg_in_time: string | null }
interface HoAnalytics {
  source: string; scope: string; from: string; to: string; days: HoDay[]; summary: Record<"attendance_pct" | "absent" | "late" | "missing_punch", Cmp>;
  previous_period: { from: string; to: string; days: number }; best_day: HoDay | null; worst_day: HoDay | null;
  weekday: { weekday: string; average: number; days: number }[];
  heatmap: { groups: string[]; dates: string[]; values: (number | null)[][]; averages: (number | null)[] } | null; forecast: Fc;
}
interface SalesDay { date: string; attendance_pct: number | null; people: number; absent: number; late: number; needs_checking: number; complete: boolean; off_day: string | null }
interface SalesAnalytics { source: string; from: string; to: string; days: SalesDay[]; summary: Record<"attendance_pct" | "absent" | "needs_checking", Cmp>;
  incomplete_days: number; weekday: { weekday: string; average: number; days: number }[]; forecast: Fc }
interface Workforce { available: boolean; reason?: string; source?: string; months: { month: string; joiners: number; leavers: number; headcount: number }[];
  active?: number; total?: number; joining_date_coverage?: number; by_category?: { name: string; count: number }[] }
interface Scope { value: string; label: string; kind: "company" | "category" | "hod" }

const RANGES = [30, 90, 180, 365] as const;
type Tab = "ho" | "sales" | "workforce";

function ForecastNote({ f }: { f: Fc }) {
  if (!f.available) return <p className="muted small">Projection not shown: {f.reason}</p>;
  return (
    <p className="muted small viz-note">
      <strong>Projection</strong> for the next {f.points.length} working days: {f.method}
      {f.backtest?.mae !== null && f.backtest?.mae !== undefined && <> Backtest on the last {f.backtest.days} days: on average {f.backtest.mae} points off.</>}
    </p>
  );
}

/** Reports & Analytics: trends, patterns, comparisons and labelled projections - all from stored module data. */
export function AnalyticsPage() {
  const [tab, setTab] = useState<Tab>("ho");
  const [days, setDays] = useState<number>(90);
  const [scope, setScope] = useState("ALL");
  const [drill, setDrill] = useState<Drill | null>(null);
  const navigate = useNavigate();
  const scopes = useApi<Scope[]>("/v1/analytics/scopes");
  const ho = useApi<HoAnalytics>(tab === "ho" ? withQuery("/v1/analytics/attendance", { days, scope }) : null);
  const sales = useApi<SalesAnalytics>(tab === "sales" ? withQuery("/v1/analytics/sales", { days }) : null);
  const wf = useApi<Workforce>(tab === "workforce" ? withQuery("/v1/analytics/workforce", { months: Math.max(3, Math.min(36, Math.round(days / 30))) }) : null);
  const scopeLabel = scopes.data?.find((s) => s.value === scope)?.label ?? "Whole company";

  return (
    <div className="analytics">
      <PageHeader title="Analytics & forecast" subtitle="Trends, patterns and short projections from the stored attendance data - every number traceable to its module" />
      <div className="filter-row" role="toolbar" aria-label="Analytics filters">
        <div className="seg" role="group" aria-label="Period">
          {RANGES.map((r) => <button key={r} type="button" className={days === r ? "on" : ""} aria-pressed={days === r} onClick={() => setDays(r)}>
            {r === 365 ? "12 months" : `${r} days`}</button>)}
        </div>
        <div className="seg" role="tablist" aria-label="Area">
          {([["ho", "Head Office"], ["sales", "Field sales"], ["workforce", "Workforce"]] as const).map(([k, l]) => (
            <button key={k} type="button" role="tab" aria-selected={tab === k} className={tab === k ? "on" : ""} onClick={() => setTab(k)}>{l}</button>))}
        </div>
        {tab === "ho" && (
          <label className="field inline"><span className="field-label">Scope</span>
            <select value={scope} onChange={(e) => setScope(e.target.value)} aria-label="Scope">
              {(scopes.data ?? [{ value: "ALL", label: "Whole company", kind: "company" }]).map((s) => (
                <option key={s.value} value={s.value}>{s.kind === "hod" ? `HOD: ${s.label}` : s.label}</option>))}
            </select>
          </label>
        )}
      </div>

      {tab === "ho" && (ho.error ? <ErrorNotice error={ho.error} /> : !ho.data ? <Loading lines={6} /> : ho.data.days.length === 0
        ? <Notice>No Head Office day processed in this period.</Notice> : (
        <>
          <div className="kpi-grid">
            <StatTile label="Average attendance" value={ho.data.summary.attendance_pct.current} unit="%" change={ho.data.summary.attendance_pct.change}
              hint={`${ho.data.days.length} processed days · ${scopeLabel}`} />
            <StatTile label="Absent per day" value={ho.data.summary.absent.current} change={ho.data.summary.absent.change} goodWhen="down" />
            <StatTile label="Late arrivals per day" value={ho.data.summary.late.current} change={ho.data.summary.late.change} goodWhen="down" />
            <StatTile label="Missing punches per day" value={ho.data.summary.missing_punch.current} change={ho.data.summary.missing_punch.change} goodWhen="down" />
            {ho.data.forecast.available && (
              <StatTile label="Next working day (projection)" value={ho.data.forecast.points[0].value} unit="%"
                hint={`${formatDate(ho.data.forecast.points[0].date)} · range ${ho.data.forecast.points[0].low}–${ho.data.forecast.points[0].high}%`} />
            )}
          </div>
          <ChartFrame title="Attendance % by day" dim={ho.loading}
            subtitle={<>{scopeLabel} · {formatDate(ho.data.from)} – {formatDate(ho.data.to)} · compared with {formatDate(ho.data.previous_period.from)} – {formatDate(ho.data.previous_period.to)}</>}
            table={<DataTable rows={[...ho.data.days].reverse()} rowKey={(d) => d.date} pageSize={15} exportName="attendance_by_day" columns={[
              { header: "Date", render: (d) => formatDate(d.date), value: (d) => d.date },
              { header: "Attendance %", render: (d) => d.attendance_pct ?? "—", value: (d) => d.attendance_pct ?? -1 },
              { header: "Tracked", render: (d) => d.tracked, value: (d) => d.tracked }, { header: "Absent", render: (d) => d.absent, value: (d) => d.absent },
              { header: "Late", render: (d) => d.late, value: (d) => d.late }, { header: "Missing punch", render: (d) => d.missing_punch, value: (d) => d.missing_punch },
              { header: "Leave", render: (d) => d.leave, value: (d) => d.leave }, { header: "Avg in", render: (d) => d.avg_in_time ?? "—" },
            ]} />}>
            <TrendChart label="Attendance %" points={ho.data.days.map((d) => ({ date: d.date, value: d.attendance_pct }))}
              forecast={ho.data.forecast.points} onSelect={(d) => navigate(`/reports?from=${d}&to=${d}`)} />
            <ForecastNote f={ho.data.forecast} />
            {ho.data.best_day && ho.data.worst_day && (
              <p className="small">Best day <strong>{formatDate(ho.data.best_day.date)}</strong> ({ho.data.best_day.attendance_pct}%) · lowest
                <strong> {formatDate(ho.data.worst_day.date)}</strong> ({ho.data.worst_day.attendance_pct}%)</p>
            )}
          </ChartFrame>
          <div className="grid-2">
            <ChartFrame title="By weekday" subtitle="Average attendance % on each weekday in the period" dim={ho.loading}
              table={<DataTable rows={ho.data.weekday} rowKey={(w) => w.weekday} pageSize={0} columns={[
                { header: "Weekday", render: (w) => w.weekday }, { header: "Average %", render: (w) => w.average, value: (w) => w.average },
                { header: "Days", render: (w) => w.days, value: (w) => w.days }]} />}>
              <ColumnChart label="Average attendance by weekday" bars={ho.data.weekday.map((w) => ({ label: w.weekday, value: w.average, note: `${w.days} days` }))} />
            </ChartFrame>
            <ChartFrame title="Absent and late per day" subtitle="Counts per processed day" dim={ho.loading}
              table={<DataTable rows={[...ho.data.days].reverse()} rowKey={(d) => d.date} pageSize={10} columns={[
                { header: "Date", render: (d) => formatDate(d.date), value: (d) => d.date }, { header: "Absent", render: (d) => d.absent, value: (d) => d.absent },
                { header: "Late", render: (d) => d.late, value: (d) => d.late }]} />}>
              <GroupedColumns label="Absent and late per day" labels={ho.data.days.slice(-20).map((d) => formatDate(d.date).slice(0, 6))}
                series={[{ name: "Absent", values: ho.data.days.slice(-20).map((d) => d.absent) }, { name: "Late", values: ho.data.days.slice(-20).map((d) => d.late) }]} />
              {ho.data.days.length > 20 && <p className="muted small">Last 20 processed days; the table lists the whole period.</p>}
            </ChartFrame>
          </div>
          {ho.data.heatmap && (
            <ChartFrame title="HOD-wise attendance by day" subtitle="Lowest average first · darker = higher attendance" dim={ho.loading}
              table={<DataTable rows={ho.data.heatmap.groups.map((g, i) => ({ g, avg: ho.data!.heatmap!.averages[i], vals: ho.data!.heatmap!.values[i] }))}
                rowKey={(r) => r.g} pageSize={15} exportName="hod_attendance" columns={[
                  { header: "HOD", render: (r) => r.g, value: (r) => r.g }, { header: "Average %", render: (r) => r.avg ?? "—", value: (r) => r.avg ?? -1 },
                  { header: "Lowest day %", render: (r) => Math.min(...r.vals.filter((v): v is number => v !== null)), value: (r) => Math.min(...r.vals.filter((v): v is number => v !== null)) }]} />}>
              <Heatmap {...ho.data.heatmap} onCell={(g, d) => setDrill({ title: `${g}: absent on ${formatDate(d)}`,
                path: withQuery("/v1/command-centre/attendance", { date: d, status: "ABSENT", hod: g }) })} />
            </ChartFrame>
          )}
          <p className="muted small">Source: {ho.data.source}.</p>
        </>
      ))}

      {tab === "sales" && (sales.error ? <ErrorNotice error={sales.error} /> : !sales.data ? <Loading lines={6} /> : sales.data.days.length === 0
        ? <Notice>No Bizom day uploaded in this period.</Notice> : (
        <>
          <div className="kpi-grid">
            <StatTile label="Average attendance" value={sales.data.summary.attendance_pct.current} unit="%" change={sales.data.summary.attendance_pct.change}
              hint={`${sales.data.days.length} Bizom days`} />
            <StatTile label="Absent per day" value={sales.data.summary.absent.current} change={sales.data.summary.absent.change} goodWhen="down" />
            <StatTile label="Need checking per day" value={sales.data.summary.needs_checking.current} change={sales.data.summary.needs_checking.change} goodWhen="down" />
            <StatTile label="Incomplete days" value={sales.data.incomplete_days} hint="fewer than three Bizom reports" />
          </div>
          <ChartFrame title="Field sales attendance % by day" subtitle={`${formatDate(sales.data.from)} – ${formatDate(sales.data.to)} · off days left out`} dim={sales.loading}
            table={<DataTable rows={[...sales.data.days].reverse()} rowKey={(d) => d.date} pageSize={15} exportName="sales_attendance_by_day" columns={[
              { header: "Date", render: (d) => formatDate(d.date), value: (d) => d.date },
              { header: "Attendance %", render: (d) => d.attendance_pct ?? (d.off_day || "—"), value: (d) => d.attendance_pct ?? -1 },
              { header: "People", render: (d) => d.people, value: (d) => d.people }, { header: "Absent", render: (d) => d.absent, value: (d) => d.absent },
              { header: "Need checking", render: (d) => d.needs_checking, value: (d) => d.needs_checking },
              { header: "Reports", render: (d) => (d.complete ? "complete" : <span className="badge badge-warn">incomplete</span>), value: (d) => (d.complete ? 1 : 0) }]} />}>
            <TrendChart label="Field sales attendance %" points={sales.data.days.map((d) => ({ date: d.date, value: d.attendance_pct }))}
              forecast={sales.data.forecast.points} onSelect={(d) => navigate(`/sales/report?start=${d}&end=${d}`)} />
            <ForecastNote f={sales.data.forecast} />
          </ChartFrame>
          <ChartFrame title="By weekday" subtitle="Average attendance % on each weekday" dim={sales.loading}
            table={<DataTable rows={sales.data.weekday} rowKey={(w) => w.weekday} pageSize={0} columns={[
              { header: "Weekday", render: (w) => w.weekday }, { header: "Average %", render: (w) => w.average }, { header: "Days", render: (w) => w.days }]} />}>
            <ColumnChart label="Field sales attendance by weekday" bars={sales.data.weekday.map((w) => ({ label: w.weekday, value: w.average, note: `${w.days} days` }))} />
          </ChartFrame>
          <p className="muted small">Source: {sales.data.source}.</p>
        </>
      ))}

      {tab === "workforce" && (wf.error ? <ErrorNotice error={wf.error} /> : !wf.data ? <Loading lines={6} /> : !wf.data.available
        ? <Notice>{wf.data.reason}</Notice> : (
        <>
          <div className="kpi-grid">
            <StatTile label="Active employees" value={wf.data.active} hint={`${wf.data.total} in Pocket HRMS`} />
            <StatTile label="Joiners in the period" value={wf.data.months.reduce((a, m) => a + m.joiners, 0)} />
            <StatTile label="Leavers in the period" value={wf.data.months.reduce((a, m) => a + m.leavers, 0)} />
            <StatTile label="Joining date known" value={wf.data.joining_date_coverage} unit="%" hint="headcount line uses these employees only" />
          </div>
          <div className="grid-2">
            <ChartFrame title="Joiners and leavers by month" subtitle="From Pocket HRMS joining / last working dates"
              table={<DataTable rows={[...wf.data.months].reverse()} rowKey={(m) => m.month} pageSize={0} exportName="joiners_leavers" columns={[
                { header: "Month", render: (m) => fmtMonth(m.month), value: (m) => m.month }, { header: "Joiners", render: (m) => m.joiners, value: (m) => m.joiners },
                { header: "Leavers", render: (m) => m.leavers, value: (m) => m.leavers }, { header: "Headcount (month end)", render: (m) => m.headcount, value: (m) => m.headcount }]} />}>
              <GroupedColumns label="Joiners and leavers by month" labels={wf.data.months.map((m) => fmtMonth(m.month))}
                series={[{ name: "Joiners", values: wf.data.months.map((m) => m.joiners) }, { name: "Leavers", values: wf.data.months.map((m) => m.leavers) }]} />
            </ChartFrame>
            <ChartFrame title="Headcount at month end" subtitle="Employees with a known joining date"
              table={<DataTable rows={[...wf.data.months].reverse()} rowKey={(m) => m.month} pageSize={0} columns={[
                { header: "Month", render: (m) => fmtMonth(m.month), value: (m) => m.month }, { header: "Headcount", render: (m) => m.headcount, value: (m) => m.headcount }]} />}>
              <TrendChart label="Headcount" unit="" points={wf.data.months.map((m) => ({ date: `${m.month}-01`, value: m.headcount }))} height={220} monthly />
            </ChartFrame>
          </div>
          <ChartFrame title="Active workforce by category" subtitle="Pocket HRMS category"
            table={<DataTable rows={wf.data.by_category ?? []} rowKey={(c) => c.name} pageSize={0} columns={[
              { header: "Category", render: (c) => c.name }, { header: "Employees", render: (c) => c.count, value: (c) => c.count }]} />}>
            <ColumnChart label="Active workforce by category" unit="" color={SERIES[0]} domain={[0, Math.max(1, ...(wf.data.by_category ?? []).map((c) => c.count))]}
              bars={(wf.data.by_category ?? []).slice(0, 8).map((c) => ({ label: c.name.length > 12 ? `${c.name.slice(0, 11)}…` : c.name, value: c.count, note: c.name }))} />
          </ChartFrame>
          <p className="muted small">Source: {wf.data.source}.</p>
        </>
      ))}
      {drill && <DrillPanel drill={drill} onClose={() => setDrill(null)} />}
    </div>
  );
}
