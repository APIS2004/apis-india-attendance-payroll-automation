/** Hive helpers shared by the 3D scene and its flat fallback (reduced motion, no WebGL, tests). */
import { lazy, Suspense, useMemo, useState } from "react";

/** One column of the hero. `label` is the short name drawn on it; `note` says where and when the number comes from. */
export interface HiveCell { name: string; value: number | null; employees: number; label?: string; note?: string }

export const cellTitle = (c: HiveCell) =>
  `${c.name}: ${c.value === null ? "not counted" : `${c.value}% attendance`}, ${c.employees} people${c.note ? ` (${c.note})` : ""}`;

/** Status colours of the portal: green from 90%, amber from 75%, red below; grey when nothing was counted. */
export function cellColor(v: number | null): number {
  if (v === null) return 0x8a93a8;
  return v >= 90 ? 0x2f9e5b : v >= 75 ? 0xf5b800 : 0xd0453f;
}
const css = (v: number | null) => `#${cellColor(v).toString(16).padStart(6, "0")}`;

export function prefersReducedMotion(): boolean {
  return typeof window !== "undefined" && !!window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;
}

function webglAvailable(): boolean {
  if (typeof window.matchMedia !== "function") return false;        // not a real browser (tests)
  try {
    const c = document.createElement("canvas");
    return !!(c.getContext("webgl2") || c.getContext("webgl"));
  } catch {
    return false;
  }
}

const HiveScene = lazy(() => import("./HiveScene"));

/** Flat, keyboard-friendly hive: also the accessible list beside the 3D one. */
export function HiveFlat({ cells, onPick }: { cells: HiveCell[]; onPick: (name: string) => void }) {
  return (
    <ul className="hive-flat">
      {cells.map((c) => (
        <li key={c.name}>
          <button type="button" onClick={() => onPick(c.name)} style={{ background: css(c.value) }} className={c.label ? "has-label" : undefined}
            title={cellTitle(c)}>
            <span className="sr-only">{cellTitle(c)}</span>
            {c.label && <span className="hive-flat-label" aria-hidden="true">{c.label}</span>}
            <span aria-hidden="true">{c.value === null ? "–" : `${Math.round(c.value)}${c.label ? "%" : ""}`}</span>
          </button>
        </li>
      ))}
    </ul>
  );
}

export function Hive({ cells, onPick, label }: { cells: HiveCell[]; onPick: (name: string) => void; label: string }) {
  const [three] = useState(() => !prefersReducedMotion() && webglAvailable());
  const shown = useMemo(() => cells.slice(0, 37), [cells]);       // three rings round the centre: enough to read
  if (!shown.length) return <p className="hive-empty">Nothing to show for this day yet.</p>;
  if (!three) return <HiveFlat cells={shown} onPick={onPick} />;
  return (
    <Suspense fallback={<HiveFlat cells={shown} onPick={onPick} />}>
      <HiveScene cells={shown} onPick={onPick} label={label} />
    </Suspense>
  );
}
