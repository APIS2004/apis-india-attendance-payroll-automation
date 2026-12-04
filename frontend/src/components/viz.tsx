import { useEffect, useId, useMemo, useRef, useState, type KeyboardEvent, type ReactNode, type RefObject } from "react";

/** The element's real width in CSS pixels, so chart text stays 11px on a phone and in half-width cards. */
function useWidth<T extends HTMLElement>(fallback: number): [RefObject<T | null>, number] {
  const ref = useRef<T>(null);
  const [w, setW] = useState(fallback);
  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    const measure = () => { if (el.clientWidth > 0) setW(Math.round(el.clientWidth)); };
    measure();
    if (typeof ResizeObserver === "undefined") return;
    const ro = new ResizeObserver(measure);
    ro.observe(el);
    return () => ro.disconnect();
  }, []);
  return [ref, w];
}

/** Round axis steps (1, 2, 5, 10, 20, 25, 50 ...) so ticks read 70 / 80 / 90 / 100. */
function niceTicks(lo: number, hi: number, count = 4, integer = false): number[] {
  const raw = Math.max(1, (hi - lo) / count);
  const mag = 10 ** Math.floor(Math.log10(raw));
  const step = (integer ? [1, 2, 5, 10] : [1, 2, 2.5, 5, 10]).map((m) => m * mag).find((s) => s >= raw && (!integer || Number.isInteger(s))) ?? Math.ceil(raw);
  const out = [];
  for (let v = Math.ceil(lo / step) * step; v <= hi + 1e-9; v += step) out.push(Math.round(v * 100) / 100);
  return out;
}

/*
 * Interactive SVG charts for Reports & Analytics (phase P9). Rules (docs: dataviz method):
 *  - one y-axis per chart; thin marks (2px lines, 4px rounded bar ends at the baseline);
 *  - categorical slots in fixed order (validated: #257de0, #f47230, #00b894); sequential = one blue ramp light -> dark;
 *  - every chart has a hover / keyboard tooltip AND a table view (values never depend on hover or colour alone);
 *  - labels are rendered as React text (never innerHTML).
 */
export const SERIES = ["#257de0", "#f47230", "#00b894"] as const;
const BLUE_RAMP = ["#cce3fd", "#9dc8f7", "#6aabf1", "#338ced", "#2370cd", "#1757ac", "#0e3d7e"];
const GRID = "#e7e7e7";
const AXIS = "#c2c2c2";

const fmtShort = (iso: string) => {
  const d = new Date(`${iso}T00:00:00`);
  return d.toLocaleDateString("en-IN", { day: "2-digit", month: "short" });
};
/** "Sep 2026" for a month (first day ISO date or YYYY-MM). */
export const fmtMonth = (iso: string) => new Date(`${iso.slice(0, 7)}-01T00:00:00`).toLocaleDateString("en-IN", { month: "short", year: "numeric" });
const fmtLong = (iso: string) => {
  const d = new Date(`${iso}T00:00:00`);
  return d.toLocaleDateString("en-IN", { weekday: "short", day: "2-digit", month: "short", year: "numeric" });
};

/** Chart card body with a "Table" toggle: the accessible view of the same numbers. */
export function ChartFrame({ title, subtitle, table, children, actions, dim }: {
  title: string; subtitle?: ReactNode; table: ReactNode; children: ReactNode; actions?: ReactNode; dim?: boolean;
}) {
  const [asTable, setAsTable] = useState(false);
  const id = useId();
  return (
    <section className="panel viz-frame" aria-labelledby={id}>
      <div className="panel-head">
        <div><h2 id={id}>{title}</h2>{subtitle && <div className="muted small">{subtitle}</div>}</div>
        <div className="viz-actions">
          {actions}
          <div className="seg" role="group" aria-label={`${title}: view`}>
            <button type="button" className={asTable ? "" : "on"} aria-pressed={!asTable} onClick={() => setAsTable(false)}>Chart</button>
            <button type="button" className={asTable ? "on" : ""} aria-pressed={asTable} onClick={() => setAsTable(true)}>Table</button>
          </div>
        </div>
      </div>
      <div className={`viz-body${dim ? " dim" : ""}`}>{asTable ? <div className="viz-table">{table}</div> : children}</div>
    </section>
  );
}

export interface TrendPoint { date: string; value: number | null }
export interface ForecastPoint { date: string; value: number; low: number; high: number }

/**
 * Line over time with a crosshair tooltip (snaps to the nearest day), optional projection (dashed line + 80% band,
 * visibly separated from history) and click / Enter to open a day. Arrow keys move the crosshair.
 */
export function TrendChart({ points, forecast = [], unit = "%", label, onSelect, height = 260, domain, monthly = false }: {
  points: TrendPoint[]; forecast?: ForecastPoint[]; unit?: string; label: string; onSelect?: (date: string) => void;
  height?: number; domain?: [number, number]; monthly?: boolean;
}) {
  const tickLabel = (iso: string) => (monthly ? fmtMonth(iso) : fmtShort(iso));
  const [box, W] = useWidth<HTMLDivElement>(960);
  const H = height, L = 44, R = 56, T = 16, B = 30;
  const all = [...points.map((p) => p.date), ...forecast.map((f) => f.date)];
  const values = [...points.map((p) => p.value), ...forecast.flatMap((f) => [f.low, f.high])].filter((v): v is number => v !== null);
  const [lo, hi] = domain ?? (values.length
    ? [Math.max(0, Math.floor((Math.min(...values) - 5) / 5) * 5), Math.min(unit === "%" ? 100 : Infinity, Math.ceil((Math.max(...values) + 2) / 5) * 5)]
    : [0, 100]);
  const x = (i: number) => L + (all.length <= 1 ? (W - L - R) / 2 : (i * (W - L - R)) / (all.length - 1));
  const y = (v: number) => T + (H - T - B) * (1 - (v - lo) / Math.max(1, hi - lo));
  const [hover, setHover] = useState<number | null>(null);
  const svg = useRef<SVGSVGElement>(null);
  const ticks = useMemo(() => niceTicks(lo, hi, 4, unit !== "%"), [lo, hi, unit]);
  const xTicks = useMemo(() => {
    const n = Math.min(Math.max(2, Math.floor((W - L - R) / 90)), all.length);
    if (n <= 1) return all.map((_, i) => i);
    return Array.from({ length: n }, (_, k) => Math.round((k * (all.length - 1)) / (n - 1)));
  }, [all.length, W]); // eslint-disable-line react-hooks/exhaustive-deps

  if (!all.length) return <div ref={box}><p className="muted small">No data in this range.</p></div>;
  const path = (pts: { i: number; v: number | null }[]) => {
    let d = "", pen = false;
    for (const p of pts) {
      if (p.v === null) { pen = false; continue; }
      d += `${pen ? "L" : "M"}${x(p.i).toFixed(1)},${y(p.v).toFixed(1)}`;
      pen = true;
    }
    return d;
  };
  const hist = points.map((p, i) => ({ i, v: p.value }));
  const lastHist = [...hist].reverse().find((p) => p.v !== null);
  const fc = forecast.map((f, k) => ({ i: points.length + k, ...f }));
  const band = fc.length
    ? `M${fc.map((f) => `${x(f.i)},${y(f.high)}`).join("L")}L${[...fc].reverse().map((f) => `${x(f.i)},${y(f.low)}`).join("L")}Z` : "";
  const nearest = (clientX: number) => {
    const r = svg.current!.getBoundingClientRect();
    const px = ((clientX - r.left) / r.width) * W;
    let best = 0;
    all.forEach((_, i) => { if (Math.abs(x(i) - px) < Math.abs(x(best) - px)) best = i; });
    return best;
  };
  const key = (e: KeyboardEvent) => {
    if (e.key === "ArrowRight" || e.key === "ArrowLeft") {
      e.preventDefault();
      setHover((h) => Math.max(0, Math.min(all.length - 1, (h ?? all.length - 1) + (e.key === "ArrowRight" ? 1 : -1))));
    } else if ((e.key === "Enter" || e.key === " ") && hover !== null && hover < points.length && onSelect) {
      e.preventDefault(); onSelect(points[hover].date);
    }
  };
  const hp = hover === null ? null : hover < points.length ? { kind: "actual" as const, ...points[hover] } : { kind: "forecast" as const, ...forecast[hover - points.length] };
  const tipLeft = hover === null ? 0 : (x(hover) / W) * 100;

  return (
    <div className="viz-trend" ref={box}>
      <svg ref={svg} viewBox={`0 0 ${W} ${H}`} width={W} height={H} role="img" aria-label={`${label}, ${points.length} days${forecast.length ? `, projection ${forecast.length} days` : ""}`}
        tabIndex={0} onKeyDown={key} onPointerLeave={() => setHover(null)} onBlur={() => setHover(null)}
        onPointerMove={(e) => setHover(nearest(e.clientX))}
        onClick={(e) => { const i = nearest(e.clientX); if (i < points.length && onSelect) onSelect(points[i].date); }}
        style={{ cursor: onSelect ? "pointer" : "default" }}>
        {ticks.map((t) => (
          <g key={t}>
            <line x1={L} x2={W - R} y1={y(t)} y2={y(t)} stroke={GRID} strokeWidth={1} />
            <text x={L - 8} y={y(t) + 4} textAnchor="end" className="viz-tick">{t}{unit}</text>
          </g>
        ))}
        <line x1={L} x2={W - R} y1={H - B} y2={H - B} stroke={AXIS} strokeWidth={1} />
        {xTicks.map((i) => <text key={i} x={x(i)} y={H - 10} textAnchor="middle" className="viz-tick">{tickLabel(all[i])}</text>)}
        {fc.length > 0 && (
          <>
            <line x1={x(points.length - 0.5)} x2={x(points.length - 0.5)} y1={T} y2={H - B} stroke={AXIS} strokeDasharray="3 4" />
            <text x={x(points.length - 0.5) + 6} y={T + 10} className="viz-tick">Projection</text>
            <path d={band} fill={SERIES[0]} opacity={0.14} />
            <path d={path([...(lastHist ? [lastHist] : []), ...fc.map((f) => ({ i: f.i, v: f.value }))])} fill="none" stroke={SERIES[0]} strokeWidth={2} strokeDasharray="6 5" />
          </>
        )}
        <path d={path(hist)} fill="none" stroke={SERIES[0]} strokeWidth={2} strokeLinejoin="round" />
        {points.length <= 60 && hist.map((p) => p.v !== null && <circle key={p.i} cx={x(p.i)} cy={y(p.v)} r={2.5} fill={SERIES[0]} />)}
        {lastHist && lastHist.v !== null && (
          <text x={fc.length ? x(lastHist.i) - 6 : x(lastHist.i) + 8} y={fc.length ? y(lastHist.v) - 10 : y(lastHist.v) + 4}
            textAnchor={fc.length ? "end" : "start"} className="viz-direct">{lastHist.v}{unit}</text>
        )}
        {hover !== null && (
          <g pointerEvents="none">
            <line x1={x(hover)} x2={x(hover)} y1={T} y2={H - B} stroke="#666" strokeWidth={1} />
            {hp && hp.value !== null && <circle cx={x(hover)} cy={y(hp.value)} r={5} fill={SERIES[0]} stroke="#fff" strokeWidth={2} />}
          </g>
        )}
      </svg>
      {hp && (
        <div className={`viz-tip${tipLeft > 70 ? " left" : ""}`} style={{ left: `${tipLeft}%` }} role="status">
          <strong>{hp.value === null ? "no data" : `${hp.value}${unit}`}</strong>
          <span>{label}{hp.kind === "forecast" ? " - projection" : ""}</span>
          {hp.kind === "forecast" && <span className="muted">80% range {hp.low}–{hp.high}{unit}</span>}
          <span className="muted">{monthly ? fmtMonth(hp.date) : fmtLong(hp.date)}</span>
          {hp.kind === "actual" && onSelect && <span className="muted">Click to open the day</span>}
        </div>
      )}
    </div>
  );
}

/** Vertical bars (e.g. average by weekday) with value labels and per-bar tooltips. */
export function ColumnChart({ bars, unit = "%", label, domain = [0, 100], color = SERIES[0] }: {
  bars: { label: string; value: number | null; note?: string }[]; unit?: string; label: string; domain?: [number, number]; color?: string;
}) {
  const [box, W] = useWidth<HTMLDivElement>(480);
  const H = 220, L = 8, B = 28, T = 22;
  const bw = Math.max(10, Math.min(36, (W - L * 2) / Math.max(1, bars.length) * 0.45));
  const [hover, setHover] = useState<number | null>(null);
  const y = (v: number) => T + (H - T - B) * (1 - (v - domain[0]) / Math.max(1, domain[1] - domain[0]));
  return (
    <div className="viz-trend" ref={box}>
      <svg viewBox={`0 0 ${W} ${H}`} width={W} height={H} role="img" aria-label={label}>
        <line x1={L} x2={W - L} y1={H - B} y2={H - B} stroke={AXIS} />
        {bars.map((b, i) => {
          const cx = L + ((i + 0.5) * (W - L * 2)) / bars.length;
          const v = b.value ?? domain[0];
          const top = y(v);
          return (
            <g key={b.label} role="img" tabIndex={0} onPointerEnter={() => setHover(i)} onPointerLeave={() => setHover(null)}
              onFocus={() => setHover(i)} onBlur={() => setHover(null)} aria-label={`${b.label}: ${b.value ?? "no data"}${unit}`}>
              <rect x={cx - bw / 2 - 6} y={T} width={bw + 12} height={H - B - T} fill="transparent" />
              <path d={`M${cx - bw / 2},${H - B}V${top + 4}q0,-4 4,-4h${bw - 8}q4,0 4,4V${H - B}Z`} fill={color} opacity={hover === null || hover === i ? 1 : 0.55} />
              <text x={cx} y={top - 6} textAnchor="middle" className="viz-direct">{b.value ?? "–"}{b.value !== null ? unit : ""}</text>
              <text x={cx} y={H - 9} textAnchor="middle" className="viz-tick">{b.label}</text>
            </g>
          );
        })}
      </svg>
      {hover !== null && bars[hover].note && <div className="viz-caption muted small">{bars[hover].label}: {bars[hover].note}</div>}
    </div>
  );
}

/** Grouped columns for two series sharing one axis (e.g. joiners vs leavers), with a legend. */
export function GroupedColumns({ labels, series, label }: {
  labels: string[]; series: { name: string; values: number[] }[]; label: string;
}) {
  const [box, W] = useWidth<HTMLDivElement>(960);
  const H = 240, L = 36, B = 28, T = 16;
  const max = Math.max(1, ...series.flatMap((s) => s.values));
  const top = Math.ceil(max / 4) * 4 || 4;                 // halves stay whole numbers (0 / 2 / 4)
  const y = (v: number) => T + (H - T - B) * (1 - v / top);
  const slot = (W - L - 8) / Math.max(1, labels.length);
  const bw = Math.max(4, Math.min(22, (slot - 10) / series.length - 2));
  const [hover, setHover] = useState<number | null>(null);
  return (
    <div className="viz-trend" ref={box}>
      <ul className="viz-legend">{series.map((s, k) => <li key={s.name}><i style={{ background: SERIES[k] }} />{s.name}</li>)}</ul>
      <svg viewBox={`0 0 ${W} ${H}`} width={W} height={H} role="img" aria-label={label}>
        {[0, 0.5, 1].map((f) => (
          <g key={f}><line x1={L} x2={W - 8} y1={y(top * f)} y2={y(top * f)} stroke={f === 0 ? AXIS : GRID} />
            <text x={L - 6} y={y(top * f) + 4} textAnchor="end" className="viz-tick">{Math.round(top * f)}</text></g>
        ))}
        {labels.map((lab, i) => {
          const x0 = L + i * slot + (slot - series.length * (bw + 2)) / 2;
          return (
            <g key={lab} role="img" tabIndex={0} onPointerEnter={() => setHover(i)} onPointerLeave={() => setHover(null)} onFocus={() => setHover(i)}
              onBlur={() => setHover(null)} aria-label={`${lab}: ${series.map((s) => `${s.name} ${s.values[i]}`).join(", ")}`}>
              <rect x={L + i * slot} y={T} width={slot} height={H - B - T} fill={hover === i ? "rgba(30,90,168,.06)" : "transparent"} />
              {series.map((s, k) => {
                const v = s.values[i], t = y(v);
                return v > 0 ? <path key={s.name} d={`M${x0 + k * (bw + 2)},${H - B}V${t + 3}q0,-3 3,-3h${bw - 6}q3,0 3,3V${H - B}Z`} fill={SERIES[k]} /> : null;
              })}
              {i % Math.max(1, Math.ceil(labels.length / Math.max(2, Math.floor((W - L) / 64)))) === 0 &&
                <text x={L + i * slot + slot / 2} y={H - 9} textAnchor="middle" className="viz-tick">{lab}</text>}
            </g>
          );
        })}
      </svg>
      {hover !== null && (
        <div className="viz-caption small"><strong>{labels[hover]}</strong>{series.map((s) => <span key={s.name}> · {s.name} <strong>{s.values[hover]}</strong></span>)}</div>
      )}
    </div>
  );
}

/** Fixed bands for a percentage heat map (one blue ramp, light = low): the same 75 / 90 cut-offs as the rest of the portal. */
export const PCT_BANDS: { from: number; label: string; bg: string; fg: string }[] = [
  { from: 90, label: "90% and above", bg: "#1757ac", fg: "#ffffff" },
  { from: 75, label: "75 to 90%", bg: "#338ced", fg: "#ffffff" },
  { from: 50, label: "50 to 75%", bg: "#84b9f3", fg: "#0b1428" },
  { from: -Infinity, label: "below 50%", bg: "#cce3fd", fg: "#0b1428" },
];
const band = (v: number) => PCT_BANDS.find((b) => v >= b.from)!;

/**
 * Group x day heat map. For percentages the colour comes from fixed bands (legend above); other units use the blue ramp
 * between the lowest and highest value. Each cell shows its rounded value when there is room, has a tooltip, and opens
 * its drill-down. Rows can carry a headcount; the average column has a small bar.
 */
export function Heatmap({ groups, dates, values, averages, unit = "%", onCell, groupLabel = "HOD", people }: {
  groups: string[]; dates: string[]; values: (number | null)[][]; averages?: (number | null)[]; unit?: string;
  onCell?: (group: string, date: string) => void; groupLabel?: string; people?: number[];
}) {
  const [tip, setTip] = useState<{ g: number; d: number } | null>(null);
  const [box, W] = useWidth<HTMLDivElement>(900);
  const flat = values.flat().filter((v): v is number => v !== null);
  const lo = flat.length ? Math.min(...flat) : 0, hi = flat.length ? Math.max(...flat) : 100;
  const pct = unit === "%";
  const paint = (v: number | null): { bg: string; fg: string } => {
    if (v === null) return { bg: "transparent", fg: "#888" };
    if (pct) return band(v);
    const k = hi === lo ? BLUE_RAMP.length - 1 : Math.round(((v - lo) / (hi - lo)) * (BLUE_RAMP.length - 1));
    return { bg: BLUE_RAMP[k], fg: k >= 3 ? "#ffffff" : "#0b1428" };
  };
  const fixed = 200 + (averages ? 64 : 0) + (people ? 48 : 0);
  const cellW = Math.max(20, Math.min(46, Math.floor((W - fixed) / Math.max(1, dates.length)) - 2));
  const showText = cellW >= 26;
  const monthStart = (i: number) => i === 0 || dates[i].slice(0, 7) !== dates[i - 1].slice(0, 7);
  return (
    <div className="viz-heat" ref={box}>
      <ul className="viz-heat-legend" aria-label="Colour key">
        {pct ? [...PCT_BANDS].reverse().map((b) => <li key={b.label}><i style={{ background: b.bg }} />{b.label}</li>)
          : <li><span>{lo}{unit}</span><span className="ramp">{BLUE_RAMP.map((c) => <i key={c} style={{ background: c }} />)}</span><span>{hi}{unit}</span></li>}
        <li><i className="none" />no data or day off</li>
      </ul>
      <div className="viz-heat-scroll">
        <table className="viz-heat-grid" role="grid" aria-label={`Attendance by ${groupLabel} and day`} style={{ ["--cell" as string]: `${cellW}px` }}>
          <thead>
            <tr>
              <th scope="col" className="hg-name">{groupLabel}</th>
              {people && <th scope="col" className="num">People</th>}
              {averages && <th scope="col" className="num">Average</th>}
              {dates.map((d, i) => {
                const dt = new Date(`${d}T00:00:00`);
                return (
                  <th key={d} scope="col" title={fmtLong(d)} className={`hg-day${monthStart(i) ? " m0" : ""}${dt.getDay() === 0 ? " sun" : ""}`}>
                    {monthStart(i) && <span className="hg-mon">{dt.toLocaleDateString("en-IN", { month: "short" })}</span>}
                    <b>{dt.getDate()}</b><span>{dt.toLocaleDateString("en-IN", { weekday: "narrow" })}</span>
                  </th>
                );
              })}
            </tr>
          </thead>
          <tbody>
            {groups.map((g, gi) => (
              <tr key={g}>
                <th scope="row" className="hg-name" title={g}>{g}</th>
                {people && <td className="num muted">{people[gi]}</td>}
                {averages && (
                  <td className="num hg-avg">
                    <span>{averages[gi] === null ? "–" : `${averages[gi]}${unit}`}</span>
                    {pct && averages[gi] !== null && <i style={{ width: `${Math.max(0, Math.min(100, averages[gi] as number))}%`, background: band(averages[gi] as number).bg }} />}
                  </td>
                )}
                {dates.map((d, di) => {
                  const v = values[gi][di];
                  const c = paint(v);
                  return (
                    <td key={d} role="gridcell" className={`cell${v === null ? " none" : ""}`} style={{ background: c.bg, color: c.fg }} tabIndex={v === null ? -1 : 0}
                      aria-label={`${g}, ${fmtLong(d)}: ${v ?? "no data"}${v !== null ? unit : ""}`}
                      onPointerEnter={() => setTip({ g: gi, d: di })} onPointerLeave={() => setTip(null)}
                      onFocus={() => setTip({ g: gi, d: di })} onBlur={() => setTip(null)}
                      onClick={() => v !== null && onCell?.(g, d)}
                      onKeyDown={(e) => { if ((e.key === "Enter" || e.key === " ") && v !== null) { e.preventDefault(); onCell?.(g, d); } }}>
                      {showText && v !== null ? Math.round(v) : ""}
                    </td>
                  );
                })}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <div className="viz-caption small" aria-live="polite">
        {tip ? <><strong>{values[tip.g][tip.d] ?? "no data"}{values[tip.g][tip.d] !== null ? unit : ""}</strong> · {groups[tip.g]} · {fmtLong(dates[tip.d])}{onCell && values[tip.g][tip.d] !== null ? " · click to see the absent people" : ""}</>
          : <span className="muted">Point at a cell for the value; click it to see the people.</span>}
      </div>
    </div>
  );
}

/** A headline number with its change against the previous period. `goodWhen` says which direction is good. */
export function StatTile({ label, value, unit = "", change, goodWhen = "up", hint }: {
  label: string; value: number | null | undefined; unit?: string; change?: number | null; goodWhen?: "up" | "down"; hint?: ReactNode;
}) {
  const dir = change === null || change === undefined || change === 0 ? "flat" : change > 0 ? "up" : "down";
  const good = dir === "flat" ? null : dir === goodWhen;
  return (
    <div className="metric stat-tile">
      <span className="metric-label">{label}</span>
      <span className="metric-value">{value ?? "—"}{value !== null && value !== undefined ? unit : ""}</span>
      {change !== undefined && (
        <span className={`delta ${good === null ? "flat" : good ? "good" : "bad"}`}>
          <span aria-hidden="true">{dir === "up" ? "▲" : dir === "down" ? "▼" : "■"}</span>{" "}
          {change === null ? "no earlier period" : `${change > 0 ? "+" : ""}${change}${unit === "%" ? " pts" : unit} vs previous period`}
          <span className="sr-only">{good === null ? "" : good ? " (better)" : " (worse)"}</span>
        </span>
      )}
      {hint && <span className="metric-hint">{hint}</span>}
    </div>
  );
}

export interface TrendSeries { name: string; values: (number | null)[]; color?: string }

/**
 * Several series over the same dates on one axis (e.g. Head Office and Field Sales attendance %). Crosshair tooltip
 * lists every series for the day under the pointer; a legend plus an end-of-line value label per series, so identity
 * never depends on colour alone. Gaps (null) break the line instead of drawing through missing days.
 */
export function MultiTrend({ dates, series, unit = "%", label, height = 240, onSelect }: {
  dates: string[]; series: TrendSeries[]; unit?: string; label: string; height?: number; onSelect?: (date: string) => void;
}) {
  const [box, W] = useWidth<HTMLDivElement>(960);
  const H = height, L = 44, R = 64, T = 14, B = 30;
  const vals = series.flatMap((s) => s.values).filter((v): v is number => v !== null);
  const lo = vals.length ? Math.max(0, Math.floor((Math.min(...vals) - 5) / 10) * 10) : 0;
  const hi = vals.length ? Math.min(unit === "%" ? 100 : Infinity, Math.ceil((Math.max(...vals) + 2) / 10) * 10) : 100;
  const x = (i: number) => L + (dates.length <= 1 ? (W - L - R) / 2 : (i * (W - L - R)) / (dates.length - 1));
  const y = (v: number) => T + (H - T - B) * (1 - (v - lo) / Math.max(1, hi - lo));
  const [hover, setHover] = useState<number | null>(null);
  const svg = useRef<SVGSVGElement>(null);
  const ticks = useMemo(() => niceTicks(lo, hi, 4, unit !== "%"), [lo, hi, unit]);
  const xTicks = useMemo(() => {
    const n = Math.min(Math.max(2, Math.floor((W - L - R) / 90)), dates.length);
    if (n <= 1) return dates.map((_, i) => i);
    return Array.from({ length: n }, (_, k) => Math.round((k * (dates.length - 1)) / (n - 1)));
  }, [dates.length, W]); // eslint-disable-line react-hooks/exhaustive-deps
  if (!dates.length || !vals.length) return <div ref={box}><p className="muted small">No data yet.</p></div>;
  const colour = (k: number) => series[k].color ?? SERIES[k % SERIES.length];
  const path = (values: (number | null)[]) => {
    let d = "", pen = false;
    values.forEach((v, i) => {
      if (v === null) { pen = false; return; }
      d += `${pen ? "L" : "M"}${x(i).toFixed(1)},${y(v).toFixed(1)}`;
      pen = true;
    });
    return d;
  };
  const nearest = (clientX: number) => {
    const r = svg.current!.getBoundingClientRect();
    const px = ((clientX - r.left) / r.width) * W;
    let best = 0;
    dates.forEach((_, i) => { if (Math.abs(x(i) - px) < Math.abs(x(best) - px)) best = i; });
    return best;
  };
  const key = (e: KeyboardEvent) => {
    if (e.key === "ArrowRight" || e.key === "ArrowLeft") {
      e.preventDefault();
      setHover((h) => Math.max(0, Math.min(dates.length - 1, (h ?? dates.length - 1) + (e.key === "ArrowRight" ? 1 : -1))));
    } else if ((e.key === "Enter" || e.key === " ") && hover !== null && onSelect) { e.preventDefault(); onSelect(dates[hover]); }
  };
  // End labels: the last non-null value of each series, nudged apart so two close values never overlap.
  const ends = series.map((s, k) => {
    const i = s.values.map((v, j) => (v === null ? -1 : j)).filter((j) => j >= 0).pop();
    return i === undefined ? null : { k, i, v: s.values[i] as number, ly: y(s.values[i] as number) };
  }).filter((e): e is { k: number; i: number; v: number; ly: number } => e !== null).sort((a, b) => a.ly - b.ly);
  for (let j = 1; j < ends.length; j++) if (ends[j].ly - ends[j - 1].ly < 14) ends[j].ly = ends[j - 1].ly + 14;
  const tipLeft = hover === null ? 0 : (x(hover) / W) * 100;
  return (
    <div className="viz-trend" ref={box}>
      <ul className="viz-legend">{series.map((s, k) => <li key={s.name}><i style={{ background: colour(k) }} />{s.name}</li>)}</ul>
      <svg ref={svg} viewBox={`0 0 ${W} ${H}`} width={W} height={H} role="img" tabIndex={0} onKeyDown={key}
        aria-label={`${label}: ${series.map((s) => s.name).join(" and ")}, ${dates.length} days`}
        onPointerMove={(e) => setHover(nearest(e.clientX))} onPointerLeave={() => setHover(null)} onBlur={() => setHover(null)}
        onClick={(e) => onSelect?.(dates[nearest(e.clientX)])} style={{ cursor: onSelect ? "pointer" : "default" }}>
        {ticks.map((t) => (
          <g key={t}>
            <line x1={L} x2={W - R} y1={y(t)} y2={y(t)} stroke={GRID} strokeWidth={1} />
            <text x={L - 8} y={y(t) + 4} textAnchor="end" className="viz-tick">{t}{unit}</text>
          </g>
        ))}
        <line x1={L} x2={W - R} y1={H - B} y2={H - B} stroke={AXIS} strokeWidth={1} />
        {xTicks.map((i) => <text key={i} x={x(i)} y={H - 10} textAnchor="middle" className="viz-tick">{fmtShort(dates[i])}</text>)}
        {series.map((s, k) => (
          <g key={s.name}>
            <path d={path(s.values)} fill="none" stroke={colour(k)} strokeWidth={2} strokeLinejoin="round" strokeLinecap="round" />
            {dates.length <= 31 && s.values.map((v, i) => v !== null &&
              <circle key={i} cx={x(i)} cy={y(v)} r={2.5} fill={colour(k)} stroke="#fff" strokeWidth={1} />)}
          </g>
        ))}
        {ends.map((e) => <text key={e.k} x={x(e.i) + 8} y={e.ly + 4} className="viz-direct">{e.v}{unit}</text>)}
        {hover !== null && (
          <g pointerEvents="none">
            <line x1={x(hover)} x2={x(hover)} y1={T} y2={H - B} stroke="#666" strokeWidth={1} />
            {series.map((s, k) => s.values[hover] !== null &&
              <circle key={s.name} cx={x(hover)} cy={y(s.values[hover] as number)} r={5} fill={colour(k)} stroke="#fff" strokeWidth={2} />)}
          </g>
        )}
      </svg>
      {hover !== null && (
        <div className={`viz-tip${tipLeft > 65 ? " left" : ""}`} style={{ left: `${tipLeft}%` }} role="status">
          <span className="muted">{fmtLong(dates[hover])}</span>
          {series.map((s, k) => (
            <span key={s.name} className="viz-tip-row"><i style={{ background: colour(k) }} />{s.name}
              <strong>{s.values[hover] === null ? "no data" : `${s.values[hover]}${unit}`}</strong></span>
          ))}
          {onSelect && <span className="muted">Click to open the day</span>}
        </div>
      )}
    </div>
  );
}

export interface ColumnBar { label: string; value: number; color?: string; note?: string }

/**
 * Vertical columns on a whole-number axis (counts), each with a hover / focus tooltip and an optional click. A dashed
 * reference line can mark a threshold between two columns (e.g. "late after 10:30"); a legend names the colours.
 */
export function Columns({ bars, label, unit = "", onSelect, marker, legend, height = 220 }: {
  bars: ColumnBar[]; label: string; unit?: string; onSelect?: (bar: ColumnBar) => void; marker?: { before: number; text: string };
  legend?: { name: string; color: string }[]; height?: number;
}) {
  const [box, W] = useWidth<HTMLDivElement>(560);
  const H = height, L = 34, R = 8, T = 18, B = 30;
  const max = Math.max(1, ...bars.map((b) => b.value));
  const ticks = niceTicks(0, max, 4, true);
  const top = Math.max(max, ticks[ticks.length - 1] ?? max);
  const y = (v: number) => T + (H - T - B) * (1 - v / top);
  const slot = (W - L - R) / Math.max(1, bars.length);
  const bw = Math.max(6, Math.min(44, slot - 6));                 // >= 2px surface gap between neighbours at any width
  const [hover, setHover] = useState<number | null>(null);
  const every = Math.max(1, Math.ceil(bars.length / Math.max(2, Math.floor((W - L) / 58))));
  const hb = hover === null ? null : bars[hover];
  return (
    <div className="viz-trend" ref={box}>
      {legend && <ul className="viz-legend">{legend.map((l) => <li key={l.name}><i style={{ background: l.color }} />{l.name}</li>)}</ul>}
      <svg viewBox={`0 0 ${W} ${H}`} width={W} height={H} role="img" aria-label={label}>
        {ticks.map((t) => (
          <g key={t}>
            <line x1={L} x2={W - R} y1={y(t)} y2={y(t)} stroke={t === 0 ? AXIS : GRID} />
            <text x={L - 6} y={y(t) + 4} textAnchor="end" className="viz-tick">{t}</text>
          </g>
        ))}
        {marker && marker.before > 0 && marker.before < bars.length && (
          <g pointerEvents="none">
            <line x1={L + marker.before * slot} x2={L + marker.before * slot} y1={T - 6} y2={H - B} stroke="#666" strokeDasharray="3 4" />
            <text x={L + marker.before * slot + 5} y={T + 2} className="viz-tick">{marker.text}</text>
          </g>
        )}
        {bars.map((b, i) => {
          const cx = L + i * slot + slot / 2;
          const t = y(b.value);
          const r = Math.min(4, bw / 2, (H - B - t) / 2);
          const select = () => onSelect && b.value > 0 && onSelect(b);
          return (
            <g key={b.label} tabIndex={0} role={onSelect ? "button" : "img"} aria-label={`${b.label}: ${b.value}${unit}${b.note ? `, ${b.note}` : ""}`}
              onPointerEnter={() => setHover(i)} onPointerLeave={() => setHover(null)} onFocus={() => setHover(i)} onBlur={() => setHover(null)}
              onClick={select} onKeyDown={(e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); select(); } }}
              style={{ cursor: onSelect && b.value > 0 ? "pointer" : "default" }}>
              <rect x={L + i * slot} y={T} width={slot} height={H - B - T} fill={hover === i ? "rgba(30,90,168,.06)" : "transparent"} />
              {b.value > 0 && <path d={`M${cx - bw / 2},${H - B}V${t + r}q0,-${r} ${r},-${r}h${bw - 2 * r}q${r},0 ${r},${r}V${H - B}Z`}
                fill={b.color ?? SERIES[0]} />}
              {b.value > 0 && (hover === i || bars.length <= 8) && <text x={cx} y={t - 5} textAnchor="middle" className="viz-direct">{b.value}</text>}
              {i % every === 0 && <text x={cx} y={H - 10} textAnchor="middle" className="viz-tick">{b.label}</text>}
            </g>
          );
        })}
      </svg>
      <div className="viz-caption small" aria-live="polite">
        {hb ? <><strong>{hb.value}{unit}</strong> · {hb.label}{hb.note ? ` · ${hb.note}` : ""}{onSelect && hb.value > 0 ? " · click to see the people" : ""}</>
          : <span className="muted">Point at a column for its value{onSelect ? "; click it to see the people" : ""}.</span>}
      </div>
    </div>
  );
}

export interface StackSeries { key: string; name: string; color: string; values: number[] }

/**
 * One stacked column per day (e.g. where everyone was: in, on duty, leave, absent), 2px surface gaps between
 * segments, a legend, a hover / focus tooltip with every segment, and click to open the day.
 */
export function StackedColumns({ labels, series, label, onSelect, height = 240, hatch }: {
  labels: string[]; series: StackSeries[]; label: string; onSelect?: (index: number) => void; height?: number; hatch?: boolean[];
}) {
  const [box, W] = useWidth<HTMLDivElement>(960);
  const H = height, L = 36, R = 8, T = 12, B = 30;
  const totals = labels.map((_, i) => series.reduce((n, s) => n + (s.values[i] ?? 0), 0));
  const ticks = niceTicks(0, Math.max(1, ...totals), 4, true);
  const top = Math.max(1, ...totals, ticks[ticks.length - 1] ?? 1);
  const y = (v: number) => T + (H - T - B) * (1 - v / top);
  const slot = (W - L - R) / Math.max(1, labels.length);
  const bw = Math.max(3, Math.min(28, slot - 4));
  const [hover, setHover] = useState<number | null>(null);
  const every = Math.max(1, Math.ceil(labels.length / Math.max(2, Math.floor((W - L) / 60))));
  const tipLeft = hover === null ? 0 : ((L + hover * slot + slot / 2) / W) * 100;
  return (
    <div className="viz-trend" ref={box}>
      <ul className="viz-legend">{series.map((s) => <li key={s.key}><i style={{ background: s.color }} />{s.name}</li>)}</ul>
      <svg viewBox={`0 0 ${W} ${H}`} width={W} height={H} role="img" aria-label={label}>
        {ticks.map((t) => (
          <g key={t}>
            <line x1={L} x2={W - R} y1={y(t)} y2={y(t)} stroke={t === 0 ? AXIS : GRID} />
            <text x={L - 6} y={y(t) + 4} textAnchor="end" className="viz-tick">{t}</text>
          </g>
        ))}
        {labels.map((lab, i) => {
          const x0 = L + i * slot + (slot - bw) / 2;
          let acc = 0;
          const segs = series.map((s) => {
            const v = s.values[i] ?? 0;
            const y1 = y(acc), y2 = y(acc + v);
            acc += v;
            return v > 0 ? <rect key={s.key} x={x0} y={y2 + 1} width={bw} height={Math.max(0, y1 - y2 - 2)} fill={s.color}
              opacity={hatch?.[i] ? 0.55 : 1} /> : null;
          });
          return (
            <g key={lab} tabIndex={0} role={onSelect ? "button" : "img"}
              aria-label={`${lab}: ${series.map((s) => `${s.name} ${s.values[i] ?? 0}`).join(", ")}`}
              onPointerEnter={() => setHover(i)} onPointerLeave={() => setHover(null)} onFocus={() => setHover(i)} onBlur={() => setHover(null)}
              onClick={() => onSelect?.(i)} onKeyDown={(e) => { if ((e.key === "Enter" || e.key === " ") && onSelect) { e.preventDefault(); onSelect(i); } }}
              style={{ cursor: onSelect ? "pointer" : "default" }}>
              <rect x={L + i * slot} y={T} width={slot} height={H - B - T} fill={hover === i ? "rgba(30,90,168,.06)" : "transparent"} />
              {segs}
              {i % every === 0 && <text x={L + i * slot + slot / 2} y={H - 10} textAnchor="middle" className="viz-tick">{lab}</text>}
            </g>
          );
        })}
      </svg>
      {hover !== null && (
        <div className={`viz-tip${tipLeft > 65 ? " left" : ""}`} style={{ left: `${tipLeft}%` }} role="status">
          <span className="muted">{labels[hover]}{hatch?.[hover] ? " (today, so far)" : ""}</span>
          {[...series].reverse().map((s) => (
            <span key={s.key} className="viz-tip-row"><i style={{ background: s.color }} />{s.name}<strong>{s.values[hover] ?? 0}</strong></span>
          ))}
          {onSelect && <span className="muted">Click to open the day</span>}
        </div>
      )}
    </div>
  );
}

/** Chart / Table switch for a block inside a panel (ChartFrame is the panel-level version). Chart first by default. */
export function ChartOrTable({ label, chart, table, actions, initial = "chart" }: {
  label: string; chart: ReactNode; table: ReactNode; actions?: ReactNode; initial?: "chart" | "table";
}) {
  const [view, setView] = useState(initial);
  return (
    <div className="viz-cot">
      <div className="viz-cot-bar">
        {actions}
        <div className="seg" role="group" aria-label={`${label}: view`}>
          <button type="button" className={view === "chart" ? "on" : ""} aria-pressed={view === "chart"} onClick={() => setView("chart")}>Chart</button>
          <button type="button" className={view === "table" ? "on" : ""} aria-pressed={view === "table"} onClick={() => setView("table")}>Table</button>
        </div>
      </div>
      {view === "chart" ? chart : <div className="viz-table">{table}</div>}
    </div>
  );
}

export interface BarSegment { key: string; name: string; value: number; color: string }
export interface BarRow { label: string; value: number; display?: string; sub?: string; color?: string; segments?: BarSegment[] }

/**
 * Horizontal bars, one row per item: name, bar, value. A row can be one bar or a stack of segments (2px gaps).
 * Dashed reference lines mark thresholds (e.g. 75% and 90%). Rows are buttons when onSelect is given.
 * Long lists show the first `limit` rows with a "Show all" toggle.
 */
export function HBarList({ rows, label, max, unit = "", onSelect, refs = [], legend, limit = 12, color = SERIES[0] }: {
  rows: BarRow[]; label: string; max?: number; unit?: string; onSelect?: (row: BarRow) => void; refs?: { value: number; label: string }[];
  legend?: { name: string; color: string }[]; limit?: number; color?: string;
}) {
  const [all, setAll] = useState(false);
  const top = max ?? Math.max(1, ...rows.map((r) => (r.segments ? r.segments.reduce((n, s) => n + s.value, 0) : r.value)));
  const shown = all ? rows : rows.slice(0, limit);
  if (!rows.length) return <p className="muted small">Nothing to show.</p>;
  return (
    <div className="hbars" role="group" aria-label={label}>
      {legend && <ul className="viz-legend">{legend.map((l) => <li key={l.name}><i style={{ background: l.color }} />{l.name}</li>)}</ul>}
      {refs.length > 0 && (
        <div className="hbar hbar-refs" aria-hidden="true">
          <span /><span className="hbar-track">{refs.map((r) => <em key={r.label} style={{ left: `${(100 * r.value) / top}%` }}>{r.label}</em>)}</span><span />
        </div>
      )}
      {shown.map((r) => {
        const body = (
          <>
            <span className="hbar-name" title={r.label}>{r.label}{r.sub && <small>{r.sub}</small>}</span>
            <span className="hbar-track">
              {r.segments
                ? <span className="hbar-stack" style={{ width: `${(100 * r.segments.reduce((n, s) => n + s.value, 0)) / top}%` }}>
                    {r.segments.map((s) => s.value > 0 && <i key={s.key} style={{ flexGrow: s.value, background: s.color }} title={`${s.name}: ${s.value}`} />)}
                  </span>
                : <span className="hbar-fill" style={{ width: `${Math.max(0, Math.min(100, (100 * r.value) / top))}%`, background: r.color ?? color }} />}
              {refs.map((x) => <b key={x.label} className="hbar-ref" style={{ left: `${(100 * x.value) / top}%` }} />)}
            </span>
            <span className="hbar-val num">{r.display ?? `${r.value}${unit}`}</span>
          </>
        );
        const aria = `${r.label}: ${r.display ?? `${r.value}${unit}`}${r.segments ? `; ${r.segments.map((s) => `${s.name} ${s.value}`).join(", ")}` : ""}`;
        return onSelect
          ? <button key={r.label} type="button" className="hbar" aria-label={aria} onClick={() => onSelect(r)}>{body}</button>
          : <div key={r.label} className="hbar" role="img" aria-label={aria}>{body}</div>;
      })}
      {rows.length > limit && <button type="button" className="link-btn small" onClick={() => setAll((v) => !v)}>{all ? "Show fewer" : `Show all ${rows.length}`}</button>}
    </div>
  );
}
