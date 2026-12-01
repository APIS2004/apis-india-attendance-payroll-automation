import { useRef, useState, type ReactNode } from "react";
import { Badge, type BadgeKind } from "../../components/ui";

// ------------------------------------------------------------------ types (api/routers/payroll.py)
export type RunStatus = "DRAFT" | "SUBMITTED" | "APPROVED" | "LOCKED";

export interface Check { code: string; level: "ERROR" | "WARN" | "INFO"; message: string }

export interface RunTotals {
  employees?: number;
  amounts?: Record<string, number>;
  checks?: Record<string, number>;
  levels?: Record<string, number>;
  errors?: number;
  attendance_days?: { head_office_days: number; field_sales_days: number };
  attendance_without_salary_master?: string[];
  attendance_without_salary_master_count?: number;
}

export interface Run {
  id: number; month: string; month_name: string; status: RunStatus; policy_version: number; policy_approved: boolean;
  attendance_to: string | null; totals: RunTotals; notes: string | null; created_by: string; created_at: string;
  calculated_at: string | null; submitted_by: string | null; submitted_at: string | null; approved_by: string | null;
  approved_at: string | null; locked_by: string | null; locked_at: string | null; payslips?: Record<string, number>;
}

export interface Inputs {
  paid_days_override?: number | null; lop_adjustment?: number; variable_pay?: number; arrear?: number; tds?: number;
  loan?: number; advance?: number; other_deductions?: number; remarks?: string | null;
}

export interface Line {
  code: string; name: string; department: string | null; designation: string | null; grade: string | null;
  total_days: number; paid_days: number; lop_days: number; gross_earned: number; reimbursement_earned: number;
  total_deductions: number; net_pay: number; ctc_earned: number; inputs: Inputs; checks: Check[]; email: string | null;
}

export interface EarnLine { key: string; label: string; fixed: number; earned: number }

export interface LineDetail extends Line {
  attendance: { recorded_days: number; lop_days: number; statuses?: Record<string, number>; missing_punch?: number;
    unpaid_leave?: number; not_employed_days: number; lop_adjustment: number; attendance_to: string };
  result: { earnings: EarnLine[]; reimbursements: EarnLine[]; deductions: Record<string, number>;
    employer: { pf: number; esic: number }; gross_fixed: number; net_salary: number; meal_voucher_deduction: number;
    pf_wage_ceiling: number; esic_applicable: boolean; notes: string[] };
  master: Record<string, unknown>;
}

export interface RunEvent { action: string; actor: string; comment: string | null; at: string; detail: unknown }

export interface RunDetail {
  run: Run; lines: Line[]; events: RunEvent[]; check_labels: Record<string, string>; check_counts: Record<string, number>;
  payslip_blockers: string[]; payslips: Record<string, number>;
}

// ------------------------------------------------------------------ formatting
const inr = new Intl.NumberFormat("en-IN", { maximumFractionDigits: 0 });
const inr2 = new Intl.NumberFormat("en-IN", { minimumFractionDigits: 2, maximumFractionDigits: 2 });

/** ₹ amount in Indian grouping (1,94,450). */
export function rupees(v: number | null | undefined, decimals = false): string {
  if (v === null || v === undefined || Number.isNaN(v)) return "—";
  return `₹${(decimals ? inr2 : inr).format(v)}`;
}

export function days(v: number | null | undefined): string {
  if (v === null || v === undefined) return "—";
  return Number.isInteger(v) ? String(v) : v.toFixed(1);
}

export function when(iso: string | null | undefined): string {
  if (!iso) return "—";
  const d = new Date(iso);
  return d.toLocaleString("en-IN", { day: "2-digit", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit" });
}

const RUN_KIND: Record<RunStatus, BadgeKind> = { DRAFT: "warn", SUBMITTED: "info", APPROVED: "ok", LOCKED: "ok" };
const RUN_LABEL: Record<RunStatus, string> = { DRAFT: "Draft", SUBMITTED: "Waiting for approval", APPROVED: "Approved", LOCKED: "Locked" };

export function RunBadge({ status }: { status: RunStatus }) {
  return <Badge kind={RUN_KIND[status]}>{RUN_LABEL[status]}</Badge>;
}

export function PolicyBadge({ approved }: { approved: boolean }) {
  return approved ? <Badge kind="ok">Policy approved</Badge> : <Badge kind="warn">Policy draft · awaiting APIS</Badge>;
}

const LEVEL_KIND: Record<Check["level"], BadgeKind> = { ERROR: "fail", WARN: "warn", INFO: "info" };

export function Checks({ checks, max = 3 }: { checks: Check[]; max?: number }) {
  const shown = checks.filter((c) => c.level !== "INFO");
  if (!shown.length) return <span className="muted">—</span>;
  return (
    <span className="pay-checks">
      {shown.slice(0, max).map((c) => <Badge key={c.code} kind={LEVEL_KIND[c.level]}>{c.message.split(" (")[0]}</Badge>)}
      {shown.length > max && <span className="muted small">+{shown.length - max}</span>}
    </span>
  );
}

const STEPS: { status: RunStatus; label: string }[] = [
  { status: "DRAFT", label: "Prepare" }, { status: "SUBMITTED", label: "Submitted" },
  { status: "APPROVED", label: "Approved" }, { status: "LOCKED", label: "Locked · payslips" },
];

/** Where a run is in DRAFT -> SUBMITTED -> APPROVED -> LOCKED. */
export function RunSteps({ run }: { run: Run }) {
  const at = STEPS.findIndex((s) => s.status === run.status);
  const who: Record<RunStatus, string | null> = { DRAFT: run.created_by, SUBMITTED: run.submitted_by, APPROVED: run.approved_by, LOCKED: run.locked_by };
  return (
    <ol className="pay-steps" aria-label="Payroll run progress">
      {STEPS.map((s, i) => (
        <li key={s.status} className={i < at ? "done" : i === at ? "now" : ""} aria-current={i === at ? "step" : undefined}>
          <span className="pay-step-dot" aria-hidden="true">{i < at ? "✓" : i + 1}</span>
          <span><strong>{s.label}</strong>{i <= at && who[s.status] && <span className="muted small"> · {who[s.status]}</span>}</span>
        </li>
      ))}
    </ol>
  );
}

/** File picker + optional password (APIS's workbooks are password protected) + extra fields + a submit button. */
export function UploadForm({ label, busy, onSubmit, children, button = "Upload", password = true }: {
  label: string; busy: boolean; onSubmit: (form: FormData) => void; children?: ReactNode; button?: string; password?: boolean;
}) {
  const file = useRef<HTMLInputElement>(null);
  const [pw, setPw] = useState("");
  const [name, setName] = useState("");
  return (
    <form className="form-grid" onSubmit={(e) => {
      e.preventDefault();
      const f = file.current?.files?.[0];
      if (!f) return;
      const form = new FormData(e.currentTarget);
      form.set("file", f);
      if (pw) form.set("password", pw); else form.delete("password");
      onSubmit(form);
    }}>
      <label className="field">
        <span className="field-label">{label}</span>
        <input ref={file} type="file" accept=".xlsx,.xlsm" onChange={(e) => setName(e.target.files?.[0]?.name ?? "")} required />
      </label>
      {password && (
        <label className="field">
          <span className="field-label">Workbook password</span>
          <input type="password" autoComplete="off" value={pw} onChange={(e) => setPw(e.target.value)} placeholder="only if the file is protected" />
          <span className="field-hint">Used once to open the file; never stored.</span>
        </label>
      )}
      {children}
      <div><button className="btn btn-primary" type="submit" disabled={busy || !name}>{busy ? "Working…" : button}</button></div>
    </form>
  );
}

export function Amount({ v, strong = false }: { v: number; strong?: boolean }) {
  return <span className={`num${strong ? " strong" : ""}`}>{rupees(v)}</span>;
}
