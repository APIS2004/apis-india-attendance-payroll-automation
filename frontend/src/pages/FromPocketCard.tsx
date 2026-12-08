// Employees from Pocket HRMS: the Head Office routing master follows the API (people added, name / department / date of
// joining / HOD / reporting manager updated, leavers marked Left). HR fills only what Pocket HRMS leaves empty, with Edit.
// Off until HR switches it on after looking at the preview.
import { useState } from "react";
import { api } from "../api/client";
import { useAction, useApi } from "../api/useApi";
import { ActionMessages, Badge, Card, Notice, Toolbar } from "../components/ui";
import { formatDateTime } from "../format";

type Row = Record<string, string>;
export interface FromPocketPreview {
  config: { on: boolean; updated_by: string | null; last_run: { at: string; added: number; updated: number; left: number; restored: number; failed: number } | null };
  counts: { add: number; update: number; left: number; restore: number };
  fields: Record<string, number>;
  not_in_pocket: number;
  pocket_people: number;
  categories: string[];
  add: Row[]; update: Row[]; left: Row[]; restore: Row[];
}
interface RunResult { status: string; added: number; updated: number; left: number; restored: number; failed: { code: string; error: string }[] }

/** "2 to add · 14 field updates (Department 9, HOD 5) · 1 to mark Left" - or "Nothing to change". */
export function changeSummary(p: Pick<FromPocketPreview, "counts" | "fields">): string {
  const parts: string[] = [];
  if (p.counts.add) parts.push(`${p.counts.add} to add`);
  if (p.counts.update) {
    const f = Object.entries(p.fields).map(([k, n]) => `${k} ${n}`).join(", ");
    parts.push(`${p.counts.update} field update${p.counts.update === 1 ? "" : "s"}${f ? ` (${f})` : ""}`);
  }
  if (p.counts.left) parts.push(`${p.counts.left} to mark Left`);
  if (p.counts.restore) parts.push(`${p.counts.restore} to restore`);
  return parts.length ? parts.join(" · ") : "Nothing to change";
}

function runNote(r: RunResult): string {
  const n = `${r.added} added · ${r.updated} updated · ${r.left} marked Left · ${r.restored} restored`;
  return r.failed.length ? `${n}. ${r.failed.length} could not be mapped: ${r.failed.slice(0, 3).map((f) => `${f.code}: ${f.error}`).join("; ")}` : `${n}.`;
}

function Rows({ title, rows, cols }: { title: string; rows: Row[]; cols: [string, string][] }) {
  if (!rows.length) return null;
  return (
    <details>
      <summary>{title} ({rows.length}{rows.length >= 300 ? "+" : ""})</summary>
      <div className="table-wrap">
        <table className="data-table">
          <thead><tr>{cols.map(([, h]) => <th key={h}>{h}</th>)}</tr></thead>
          <tbody>{rows.map((r, i) => <tr key={i}>{cols.map(([k]) => <td key={k}>{r[k] || "—"}</td>)}</tr>)}</tbody>
        </table>
      </div>
    </details>
  );
}

export function FromPocketCard({ canEdit, onChanged }: { canEdit: boolean; onChanged: () => void }) {
  const data = useApi<FromPocketPreview>("/v1/routing/from-pocket");
  const act = useAction();
  const [note, setNote] = useState<string | null>(null);
  const p = data.data;
  // an error or an older server shows nothing: this card must never break the page
  if (data.error || !p || !p.counts) return null;
  const on = p.config.on;

  async function switchTo(value: boolean) {
    const r = await act.run(() => api.put<{ result: RunResult | null }>("/v1/routing/from-pocket", { on: value }));
    if (r) { setNote(value && r.result ? `Switched on. ${runNote(r.result)}` : "Switched off. The routing master stays as it is."); data.reload(); onChanged(); }
  }
  async function runNow() {
    const r = await act.run(() => api.post<RunResult>("/v1/routing/from-pocket/run"));
    if (r) { setNote(runNote(r)); data.reload(); onChanged(); }
  }

  return (
    <Card title="Employees from Pocket HRMS" actions={<Badge kind={on ? "ok" : "warn"}>{on ? "Automatic" : "Off"}</Badge>}>
      <p className="small muted">
        {on
          ? "Employees come from Pocket HRMS and are mapped after every employee sync. Name, department, date of joining, HOD and reporting manager follow Pocket HRMS when it has them; Edit fills only what it leaves empty (HOD email, Sub split ID, Also send to, and any field Pocket HRMS has blank)."
          : "Switch on to take the employee list from Pocket HRMS: new people are added, name, department, date of joining, HOD and reporting manager follow Pocket HRMS, and leavers are marked Left. HOD emails and Sub split IDs stay as HR set them. Look at what would change first."}
      </p>
      <p className="small">
        <strong>{p.pocket_people}</strong> Pocket HRMS employees in {p.categories.join(", ")} · {on ? "Left to map" : "Would change"}: <strong>{changeSummary(p)}</strong>
        {p.not_in_pocket > 0 && <> · {p.not_in_pocket} active in the master but not in Pocket HRMS (left as they are)</>}
      </p>
      {p.config.last_run && (
        <p className="small muted">Last mapped {formatDateTime(p.config.last_run.at)}: {p.config.last_run.added} added, {p.config.last_run.updated} updated,
          {" "}{p.config.last_run.left} marked Left, {p.config.last_run.restored} restored{p.config.last_run.failed ? `, ${p.config.last_run.failed} failed` : ""}.</p>
      )}
      <Rows title="To add" rows={p.add} cols={[["code", "Code"], ["name", "Name"], ["department", "Department"], ["hod_name", "HOD"], ["reporting_manager", "Reporting manager"]]} />
      <Rows title="Field updates" rows={p.update} cols={[["code", "Code"], ["name", "Name"], ["label", "Field"], ["current", "In the master"], ["api", "Pocket HRMS"]]} />
      <Rows title="To mark Left" rows={p.left} cols={[["code", "Code"], ["name", "Name"], ["exit_date", "Last working day"]]} />
      <Rows title="To restore" rows={p.restore} cols={[["code", "Code"], ["name", "Name"]]} />
      {note && <Notice kind="ok">{note}</Notice>}
      <ActionMessages error={act.error} message={null} />
      {canEdit && (
        <Toolbar>
          {on ? (
            <>
              <button type="button" className="btn btn-primary btn-small" disabled={act.busy} onClick={() => void runNow()}>Map now</button>
              <button type="button" className="btn btn-ghost btn-small" disabled={act.busy} onClick={() => void switchTo(false)}>Switch off</button>
            </>
          ) : (
            <button type="button" className="btn btn-primary btn-small" disabled={act.busy} onClick={() => void switchTo(true)}>
              Switch on and map now
            </button>
          )}
        </Toolbar>
      )}
    </Card>
  );
}
