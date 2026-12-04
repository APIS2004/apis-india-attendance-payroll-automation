/** KPI tile for the Command Centre panels: value counting up once, change against a reference, sparkline, click to drill. */
import { useEffect, useState, type ReactNode } from "react";
import type { BadgeKind } from "../../components/ui";
import { prefersReducedMotion } from "./hive";

/** Counts a number up once when it first appears; static under reduced motion and in tests. */
function useCountUp(value: number | null | undefined, decimals = 0): string {
  const [shown, setShown] = useState<number | null>(null);
  const target = value ?? null;
  useEffect(() => {
    if (target === null || typeof window.matchMedia !== "function" || prefersReducedMotion()) { setShown(target); return; }
    let frame = 0;
    const start = performance.now();
    const step = (now: number) => {
      const t = Math.min(1, (now - start) / 700);
      setShown(target * (1 - Math.pow(1 - t, 3)));
      if (t < 1) frame = requestAnimationFrame(step);
    };
    frame = requestAnimationFrame(step);
    return () => cancelAnimationFrame(frame);
  }, [target]);
  if (target === null) return "–";
  return (shown ?? target).toLocaleString("en-IN", { minimumFractionDigits: decimals, maximumFractionDigits: decimals });
}

export interface Delta { by: number | null; vs: string; goodWhen: "up" | "down"; unit?: string }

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

function Spark({ values }: { values: (number | null | undefined)[] }) {
  const v = values.map((x) => (typeof x === "number" ? x : null));
  const nums = v.filter((x): x is number => x !== null);
  if (nums.length < 2) return null;
  const min = Math.min(...nums), max = Math.max(...nums), w = 80, h = 22;
  const pts = v.map((x, i) => (x === null ? null : `${((i * w) / (v.length - 1)).toFixed(1)},${(h - 2 - ((x - min) / (max - min || 1)) * (h - 4)).toFixed(1)}`))
    .filter(Boolean).join(" ");
  const last = pts.split(" ").pop()!.split(",").map(Number);
  return (
    <svg className="kpi-spark" viewBox={`-3 -3 ${w + 6} ${h + 6}`} aria-hidden="true">
      <polyline points={pts} fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinejoin="round" strokeLinecap="round" />
      <circle cx={last[0]} cy={last[1]} r="2.6" fill="currentColor" />
    </svg>
  );
}

export function Kpi({ label, value, unit = "", decimals = 0, tone, delta, trend, hint, onOpen }: {
  label: string; value: number | null | undefined; unit?: string; decimals?: number; tone?: BadgeKind; delta?: Delta;
  trend?: (number | null | undefined)[]; hint?: ReactNode; onOpen?: () => void;
}) {
  const shown = useCountUp(value, decimals);
  const body = (
    <>
      <span className="kpi-label">{label}</span>
      <span className={`kpi-value${tone ? ` tone-${tone}` : ""}`}>{shown}{value !== null && value !== undefined ? unit : ""}</span>
      <span className="kpi-foot">{delta && <DeltaMini d={delta} />}{trend && <Spark values={trend} />}</span>
      {hint && <span className="kpi-hint">{hint}</span>}
    </>
  );
  return onOpen ? <button type="button" className="kpi kpi-link" onClick={onOpen}>{body}</button> : <div className="kpi">{body}</div>;
}

