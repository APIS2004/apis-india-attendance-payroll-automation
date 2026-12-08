// API mode, Head Office: the only upload left. Pocket HRMS sends attendance, day status, leave and on duty, and the
// employees; it has no short-leave permissions. So once a month (the 1st, about 1 PM) HR uploads the Permission Report
// of the whole previous month. The month-end then runs by itself: re-fetch from Pocket HRMS, permissions applied to
// every day, month-end report prepared and sent as Settings say.
import { useRef, useState } from "react";
import { Link } from "react-router-dom";
import { api } from "../api/client";
import { useAction, useApi } from "../api/useApi";
import { ActionMessages, Badge, Card, Notice, PageHeader } from "../components/ui";
import { formatDateTime } from "../format";

interface MonthEntry {
  file: string; sha256: string; uploaded_by: string; uploaded_at: string; permissions: number | null; dates: number;
  run: { status: string; at: string; emails?: Record<string, number>; error?: string } | null;
}
export interface MonthEndStatus {
  api_mode: boolean; due: string; months: Record<string, MonthEntry>;
  email: { mode: string; approval_required: boolean; auto_send: boolean; test_recipient: string | null };
}
interface Uploaded { month: string; note: string }

/** "2026-11" -> "Nov-2026" */
export function monthLabel(m: string): string {
  const [y, mo] = m.split("-").map(Number);
  return `${["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"][mo - 1]}-${y}`;
}

/** How the 09:30 daily and the month-end emails go out with the current Settings. */
export function sendingNote(e: MonthEndStatus["email"]): string {
  const where = e.test_recipient ? ` only to the test address ${e.test_recipient}` : "";
  if (e.mode !== "live") return "Email is in test mode: emails are saved to the outbox, nothing is delivered.";
  if (e.approval_required || !e.auto_send) return `Emails are prepared and wait on Approve emails; nothing is sent until someone approves${where ? ` (then${where})` : ""}.`;
  return `Emails are sent automatically${where || " to the real recipients"}.`;
}

function runBadge(r: MonthEntry["run"]) {
  if (!r) return <Badge kind="info">Running or waiting</Badge>;
  return <Badge kind={r.status === "SUCCESS" ? "ok" : r.status === "PARTIAL" ? "warn" : "fail"}>{r.status}</Badge>;
}

export function MonthEndUpload() {
  const st = useApi<MonthEndStatus>("/v1/days/permission-month");
  const act = useAction();
  const input = useRef<HTMLInputElement>(null);
  const [file, setFile] = useState<File | null>(null);
  const [done, setDone] = useState<Uploaded | null>(null);
  const d = st.data;
  const due = d ? d.months[d.due] : undefined;

  async function upload() {
    if (!file) return;
    const form = new FormData();
    form.append("file", file);
    const r = await act.run(() => api.upload<Uploaded>("/v1/days/permission-month", form));
    if (r) { setDone(r); setFile(null); st.reload(); }
  }

  return (
    <>
      <PageHeader title="Month-end Permission Report" subtitle="Head Office and Plant · everything else comes from Pocket HRMS" />
      <Card title="How it runs">
        <ul className="small">
          <li><strong>Every day, 09:30:</strong> yesterday is fetched from Pocket HRMS and the daily emails are prepared (without permissions).</li>
          <li><strong>The 1st of the month, about 1 PM:</strong> upload the Permission Report of the whole previous month here, once.</li>
          <li><strong>Then, by itself:</strong> the month is fetched again from Pocket HRMS, the permissions are applied to every day, and the month-end report is prepared.</li>
          <li>Employees come from Pocket HRMS (Routing master). No other file is needed.</li>
        </ul>
        {d && <Notice kind={d.email.approval_required || d.email.mode !== "live" ? "info" : "warn"}>{sendingNote(d.email)}</Notice>}
      </Card>

      <Card title={d ? `Permission Report for ${monthLabel(d.due)}` : "Permission Report"}
        actions={due ? runBadge(due.run) : d ? <Badge kind="warn">Not uploaded</Badge> : undefined}>
        {due && (
          <p className="small">
            Uploaded {formatDateTime(due.uploaded_at)} by {due.uploaded_by}: {due.file} · {due.permissions ?? "?"} permission(s) on {due.dates} day(s).
            {due.run?.status === "SUCCESS" && <> Month-end done {formatDateTime(due.run.at)}. See <Link to="/mail">Approve emails</Link>.</>}
            {due.run?.status === "FAILED" && <> Month-end failed: {due.run.error}. Upload again, or see <Link to="/automation">Automation</Link>.</>}
          </p>
        )}
        <p className="muted small">Pocket HRMS → PermissionReportAdmin (.xlsx), from the 1st to the last day of the month. Uploading again replaces it and runs the month-end again (emails already sent are not sent twice).</p>
        <input ref={input} type="file" accept=".xlsx,.csv" hidden aria-label="Permission Report file"
          onChange={(e) => { setFile(e.target.files?.[0] ?? null); setDone(null); e.target.value = ""; }} />
        <div className="form-actions">
          <button type="button" className="btn btn-ghost btn-inline" disabled={act.busy} onClick={() => input.current?.click()}>
            {file ? file.name : "Choose the month's Permission Report"}
          </button>
          <button type="button" className="btn btn-primary btn-inline" disabled={!file || act.busy} onClick={() => void upload()}>
            {act.busy ? "Uploading…" : "Upload and run the month-end"}
          </button>
        </div>
        {done && <Notice kind="ok">{done.note}</Notice>}
        <ActionMessages error={act.error} message={null} />
      </Card>

      {d && Object.keys(d.months).length > 0 && (
        <Card title="Earlier months">
          <table className="data-table">
            <thead><tr><th>Month</th><th>File</th><th>Uploaded</th><th>Month-end</th></tr></thead>
            <tbody>
              {Object.entries(d.months).map(([m, e]) => (
                <tr key={m}><td>{monthLabel(m)}</td><td>{e.file}</td><td>{formatDateTime(e.uploaded_at)} · {e.uploaded_by}</td><td>{runBadge(e.run)}</td></tr>
              ))}
            </tbody>
          </table>
        </Card>
      )}
    </>
  );
}
