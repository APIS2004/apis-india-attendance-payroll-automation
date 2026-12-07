/** Live today, straight from the Pocket HRMS APIs (auto-synced every 10 minutes); this panel re-reads it every minute. */
import { useEffect, useState } from "react";
import { useApi, withQuery } from "../../api/useApi";
import { DataTable, ErrorNotice, Loading, Notice, type Column } from "../../components/ui";
import { ChartOrTable, Columns, HBarList, SERIES } from "../../components/viz";
import { formatDate, formatDateTime } from "../../format";

export type LiveState = "in_office" | "left" | "on_duty" | "leave" | "off" | "not_in";
export interface LiveGroup { name: string; expected: number; arrived: number; in_office: number; on_duty: number; leave: number; not_in: number;
  late: number; present_pct: number | null }
export interface Live {
  source: string; today: string; date: string | null; is_today: boolean; categories: string[] | null; group: string; every_minutes: number | null;
  pocket_sales?: number;
  synced: { attendance: string | null; day_status: string | null; employees: string | null }; available_categories: string[];
  expected: number; counts: Record<LiveState, number>; labels: Record<LiveState, string>; present_pct?: number | null; late: number;
  late_after?: string; median_in?: string | null; arrivals: { label: string; count: number; late?: boolean }[]; groups: LiveGroup[];
  /** always by employee category, whatever the grouping: the hero's Head Office and Plant columns */
  by_category?: LiveGroup[];
}

const ORDER: LiveState[] = ["in_office", "left", "on_duty", "leave", "off", "not_in"];
const GROUPS: [string, string][] = [["location", "Location"], ["department", "Department"], ["manager", "Reporting manager"], ["category", "Category"]];
/** "" = Head Office and Plant. The Sales people who sit in the Head Office and punch in Pocket HRMS count as Head Office
 * (the rest of Sales is Bizom); "pocket_sales" shows only them. */
export const SCOPES: [string, string][] = [["", "Head Office and Plant"], ["Head Office", "Head Office"], ["Plant", "Plant"],
  ["pocket_sales", "Sales at Head Office"], ["all", "Everyone in Pocket"]];
const REFRESH_MS = 60_000;
/** Validated categorical slots (dataviz palette: adjacent CVD and normal-vision checks pass); "off" is the neutral gray. */
export const STATE_COLORS: Record<LiveState, string> = {
  in_office: "#008a17", left: "#00b894", on_duty: "#257de0", leave: "#f2a600", off: "#b9c1d1", not_in: "#ec4647",
};
const LATE_COLOR = SERIES[1];

export function minutesAgo(iso: string | null | undefined, now = Date.now()): string {
  if (!iso) return "never";
  const m = Math.round((now - new Date(iso).getTime()) / 60000);
  return m < 1 ? "just now" : m < 60 ? `${m} min ago` : m < 48 * 60 ? `${Math.round(m / 60)} h ago` : formatDateTime(iso);
}

/** Live view from Pocket HRMS, refreshed every minute for today. enabled = false: no request (the caller shares another one). */
export function useLive(scope: string, group: string, day = "", enabled = true) {
  const state = useApi<Live>(enabled ? withQuery("/v1/command-centre/live", { category: scope, group, date: day || undefined }) : null);
  const { reload } = state;
  useEffect(() => {
    if (day || !enabled) return;                       // a past day does not change: no polling
    const t = window.setInterval(() => { if (document.visibilityState !== "hidden") reload(); }, REFRESH_MS);
    return () => window.clearInterval(t);
  }, [reload, day, enabled]);
  return state;
}

/** "about 11:25" for the next automatic sync, from the last one and the interval. */
export function nextSync(last: string | null | undefined, every: number | null | undefined, now = Date.now()): string | null {
  if (!last || !every) return null;
  let t = new Date(last).getTime() + every * 60_000;
  while (t < now) t += every * 60_000;
  return new Date(t).toLocaleTimeString("en-IN", { hour: "2-digit", minute: "2-digit", hour12: false });
}

export function LiveToday({ live, error, scope, setScope, group, setGroup, open, day, setDay, onSync, syncing, onEditPocketSales }: {
  live: Live | null; error: Parameters<typeof ErrorNotice>[0]["error"] | null; scope: string; setScope: (s: string) => void;
  group: string; setGroup: (g: string) => void; open: (title: string, path: string) => void;
  day: string; setDay: (d: string) => void; onSync?: () => void; syncing?: boolean; onEditPocketSales?: () => void;
}) {
  const [, tick] = useState(0);                         // keep "x min ago" current between refreshes
  useEffect(() => { const t = window.setInterval(() => tick((n) => n + 1), 30_000); return () => window.clearInterval(t); }, []);
  const people = (params: Record<string, string | undefined>) =>
    withQuery("/v1/command-centre/live/people", { category: scope, date: day || undefined, ...params });
  if (!live) return error ? <ErrorNotice error={error} /> : <Loading lines={4} />;
  const total = Math.max(live.expected, 1);
  const lastSync = live.synced.attendance;
  const stale = !lastSync || Date.now() - new Date(lastSync).getTime() > 2 * 3600_000;
  const firstLate = live.arrivals.findIndex((a) => a.late);
  const groupLabel = GROUPS.find(([k]) => k === group)?.[1] ?? "Group";
  const cols: Column<LiveGroup>[] = [
    { header: groupLabel, render: (r) => <button type="button" className="link-btn" onClick={() => open(`${groupLabel}: ${r.name}`, people({ group, name: r.name }))}>{r.name}</button>, value: (r) => r.name },
    { header: "Expected", render: (r) => r.expected, value: (r) => r.expected },
    { header: "Punched in", render: (r) => r.arrived, value: (r) => r.arrived },
    { header: "On leave", render: (r) => r.leave, value: (r) => r.leave },
    { header: "Not in", render: (r) => r.not_in, value: (r) => r.not_in },
    { header: "Late", render: (r) => r.late, value: (r) => r.late },
    { header: "Present", render: (r) => <span className="cc-pct"><span className="cc-pct-bar"><span style={{ width: `${r.present_pct ?? 0}%` }}
      className={r.present_pct === null ? "" : r.present_pct >= 90 ? "ok" : r.present_pct >= 75 ? "warn" : "fail"} /></span>
      {r.present_pct === null ? "—" : `${r.present_pct}%`}</span>, value: (r) => r.present_pct ?? -1 },
  ];
  return (
    <>
      <div className="live-bar">
        <div className="live-scope" role="group" aria-label="Who to show">
          {SCOPES.map(([k, l]) => (
            <button key={k || "default"} type="button" aria-pressed={scope === k} className={scope === k ? "on" : ""} onClick={() => setScope(k)}>
              {l}{k === "pocket_sales" ? ` (${live.pocket_sales ?? 0})` : ""}
            </button>
          ))}
        </div>
        <div className="live-when">
          <label className="live-day">
            <span>Day</span>
            <input type="date" value={day || live.today} max={live.today} aria-label="Day to show live"
              onChange={(e) => setDay(e.target.value && e.target.value !== live.today ? e.target.value : "")} />
          </label>
          {day && <button type="button" className="btn btn-small" onClick={() => setDay("")}>Back to today</button>}
          {onEditPocketSales && <button type="button" className="link-btn small" onClick={onEditPocketSales}>Sales at Head Office</button>}
        </div>
      </div>
      <div className="live-status">
        <span className={`live-sync${stale ? " stale" : ""}`}>
          <span className="live-dot" aria-hidden="true" />
          Pocket HRMS synced {minutesAgo(lastSync)}
          {live.every_minutes ? ` · every ${live.every_minutes} min` : ""}
          {!day && nextSync(lastSync, live.every_minutes) ? ` · next about ${nextSync(lastSync, live.every_minutes)}` : ""}
        </span>
        {onSync && !day && <button type="button" className="btn btn-small" onClick={onSync} disabled={syncing}>{syncing ? "Syncing..." : "Sync now"}</button>}
      </div>
      {scope === "pocket_sales" && !live.pocket_sales && (
        <Notice>No Sales people at the Head Office are set yet.{onEditPocketSales && <> <button type="button" className="link-btn" onClick={onEditPocketSales}>Add them</button></>}</Notice>
      )}
      {!live.date && <Notice>Pocket HRMS has not sent any attendance yet.</Notice>}
      {live.date && !live.is_today && !day && (
        <Notice kind="warn">Pocket HRMS has sent nothing for today yet. Showing {formatDate(live.date)}, the latest day it has.</Notice>
      )}
      {day && live.date && <Notice>Showing {formatDate(live.date)} as Pocket HRMS has it now. "In office now" means punched in with no punch out recorded.</Notice>}
      {live.date && (
        <div className="live-grid">
          <div className="live-states">
            <div className="live-headline">
              <span><b>{live.counts.in_office + live.counts.left}</b> of {live.expected} punched in</span>
              {live.present_pct !== null && live.present_pct !== undefined && <span className="muted">{live.present_pct}% present incl. on duty</span>}
            </div>
            <div className="live-stack" role="group" aria-label="Where everyone is">
              {ORDER.map((k) => live.counts[k] > 0 && (
                <button key={k} type="button" style={{ flexGrow: live.counts[k], background: STATE_COLORS[k] }}
                  aria-label={`${live.labels[k]}: ${live.counts[k]} (${Math.round((100 * live.counts[k]) / total)}%)`}
                  title={`${live.labels[k]}: ${live.counts[k]} (${Math.round((100 * live.counts[k]) / total)}%)`}
                  onClick={() => open(live.labels[k], people({ state: k }))} />
              ))}
            </div>
            <ul className="live-legend">
              {ORDER.map((k) => (
                <li key={k}>
                  <button type="button" onClick={() => open(live.labels[k], people({ state: k }))} disabled={!live.counts[k]}>
                    <span className="sw" style={{ background: STATE_COLORS[k] }} aria-hidden="true" />
                    <span className="lg-label">{live.labels[k]}</span>
                    <span className="lg-n num">{live.counts[k]}<span className="lg-pct">{Math.round((100 * live.counts[k]) / total)}%</span></span>
                  </button>
                </li>
              ))}
            </ul>
            <div className="live-facts">
              <button type="button" className="kpi kpi-link" onClick={() => open(`Late (after ${live.late_after})`, people({ late: "true" }))} disabled={!live.late}>
                <span className="kpi-label">Late after {live.late_after}</span>
                <span className={`kpi-value${live.late ? " tone-warn" : ""}`}>{live.late}</span>
              </button>
              <div className="kpi">
                <span className="kpi-label">Typical first punch</span>
                <span className="kpi-value">{live.median_in ?? "–"}</span>
                <span className="kpi-hint">median of today</span>
              </div>
            </div>
          </div>
          <div className="live-arrivals">
            <h3>First punch, by half hour</h3>
            <Columns label={`First punch in by half hour, late after ${live.late_after}`} unit=" people"
              bars={live.arrivals.map((a) => ({ label: a.label, value: a.count, color: a.late ? LATE_COLOR : SERIES[0],
                note: a.late ? `late (after ${live.late_after})` : "on time" }))}
              marker={firstLate > 0 ? { before: firstLate, text: `late after ${live.late_after}` } : undefined}
              legend={[{ name: "On time", color: SERIES[0] }, { name: `Late, after ${live.late_after}`, color: LATE_COLOR }]}
              onSelect={(b) => open(`First punch ${b.label}`, people({ arrived: b.label }))} />
          </div>
          <div className="live-groups">
            <h3>By {groupLabel.toLowerCase()} <span className="muted small">· lowest present first · share of each group's people</span></h3>
            <ChartOrTable label={`Live by ${groupLabel.toLowerCase()}`}
              actions={<select value={group} onChange={(e) => setGroup(e.target.value)} aria-label="Group live attendance by">
                {GROUPS.map(([k, l]) => <option key={k} value={k}>{l}</option>)}</select>}
              chart={<HBarList label={`Live attendance by ${groupLabel.toLowerCase()}`} max={100}
                refs={[{ value: 75, label: "75%" }, { value: 90, label: "90%" }]}
                legend={[{ name: "Punched in", color: STATE_COLORS.in_office }, { name: "On duty", color: STATE_COLORS.on_duty },
                         { name: "On leave", color: STATE_COLORS.leave }, { name: day ? "Absent" : "Not punched in", color: STATE_COLORS.not_in }]}
                onSelect={(r) => open(`${groupLabel}: ${r.label}`, people({ group, name: r.label }))}
                rows={live.groups.map((g) => {
                  const share = (n: number) => Math.round((1000 * n) / Math.max(1, g.expected)) / 10;
                  return { label: g.name, value: g.present_pct ?? 0, display: g.present_pct === null ? "–" : `${g.present_pct}%`,
                    sub: `${g.arrived} of ${g.expected} in${g.late ? ` · ${g.late} late` : ""}`,
                    segments: [{ key: "in", name: "Punched in %", value: share(g.arrived), color: STATE_COLORS.in_office },
                               { key: "od", name: "On duty %", value: share(g.on_duty), color: STATE_COLORS.on_duty },
                               { key: "lv", name: "On leave %", value: share(g.leave), color: STATE_COLORS.leave },
                               { key: "ni", name: "Not in %", value: share(g.not_in), color: STATE_COLORS.not_in }] };
                })} />}
              table={<DataTable rows={live.groups} rowKey={(r) => r.name} pageSize={8} columns={cols} search={live.groups.length > 8}
                exportName={`live-by-${group}`} empty="Nobody in this group." />} />
          </div>
        </div>
      )}
      <p className="muted small live-src">Source: {live.source}. Lowest present first.</p>
    </>
  );
}
