import type { ReactNode } from "react";
import { Link } from "react-router-dom";
import { Badge, Field } from "../../components/ui";
import { fmtMonth } from "../../components/viz";

/** Workforce360 shared types and small pieces (docs/workforce360/README.md). */

export interface MonthInfo { month: string; rows: number; days: number; from: string; to: string }
export interface Option { value: string; text: string }
export interface FlagInfo { flag: string; text: string; info?: boolean }

export interface EntryRow {
  id: number; date: string; workforce_id: string | null; source_id: string | null; name: string; employment: string;
  department: string; department_raw: string | null; designation: string; shift_text: string | null;
  shift_start: string | null; shift_end: string | null; shift_span: number | null; shift_hours: number | null;
  extra_hours: number | null; total_hours: number | null; total_raw: string | null; remark: string | null; flags: string[];
}

export const EMPLOYMENT: Record<string, string> = {
  ON_ROLL: "On-roll", NOT_IN_POCKET: "Not in Pocket HRMS", NO_ID: "No employee number",
};

export const FLAG_SHORT: Record<string, string> = {
  NO_ID: "No ID", DUPLICATE_DAY: "Twice on date", ID_MANY_NAMES: "ID, many names", NAME_MANY_IDS: "Name, many IDs",
  TOTAL_IS_EXTRA: "Total = extra", TOTAL_MISMATCH: "Total off", HOURS_NOT_NUMBER: "Hours not number",
  SHIFT_UNCLEAR: "Shift unclear",
};

export const num = (v: number | null | undefined, digits = 0): string =>
  v === null || v === undefined ? "—" : v.toLocaleString("en-IN", { maximumFractionDigits: digits, minimumFractionDigits: 0 });
export const hours = (v: number | null | undefined): string => (v === null || v === undefined ? "—" : `${num(v, 2)} h`);
export const dayText = (iso: string) =>
  new Date(`${iso}T00:00:00`).toLocaleDateString("en-IN", { weekday: "short", day: "2-digit", month: "short" });

export function EmploymentBadge({ value }: { value: string }) {
  const kind = value === "ON_ROLL" ? "ok" : value === "NO_ID" ? "fail" : "warn";
  return <Badge kind={kind}>{EMPLOYMENT[value] ?? value}</Badge>;
}

export function FlagBadges({ flags }: { flags: string[] }) {
  if (!flags.length) return <span className="muted">—</span>;
  return (
    <span className="inline-actions">
      {flags.map((f) => <Badge key={f} kind={f === "NAME_MANY_IDS" ? "info" : "warn"}>{FLAG_SHORT[f] ?? f}</Badge>)}
    </span>
  );
}

export function MonthSelect({ months, value, onChange }: { months: MonthInfo[]; value: string | null; onChange: (m: string) => void }) {
  return (
    <Field label="Month">
      <select value={value ?? ""} onChange={(e) => onChange(e.target.value)} disabled={!months.length}>
        {!months.length && <option value="">No data yet</option>}
        {months.map((m) => <option key={m.month} value={m.month}>{fmtMonth(m.month)} ({m.days} days)</option>)}
      </select>
    </Field>
  );
}

export function NoDataYet({ children }: { children?: ReactNode }) {
  return (
    <div className="empty-state">
      <p><strong>No working-hours data yet.</strong></p>
      <p className="muted">{children ?? <>Upload the plant's daily working-hours sheet on <Link to="/workforce360/import">Sheet import</Link>.</>}</p>
    </div>
  );
}

/** Update one search parameter (empty removes it), keeping the others. */
export function setParam(params: URLSearchParams, key: string, value: string | null | undefined): URLSearchParams {
  const next = new URLSearchParams(params);
  if (value) next.set(key, value);
  else next.delete(key);
  return next;
}
