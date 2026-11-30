// Permissions typed in by HR (Pocket HRMS has no permission API): the alternative to uploading the Permission Report.
// Entries count exactly like rows of the file. Saving recounts the day if its attendance is in; emails then wait on
// Approve emails (never sent from here).
import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { api } from "../api/client";
import { useAction, useApi } from "../api/useApi";
import { ActionMessages, Card, Field, Notice, Toolbar } from "../components/ui";
import { formatDate } from "../format";

interface Entry { employee_code: string; start: string; end: string; status: "APPROVED" | "PENDING" }
interface DayPermissions { date: string; entries: Entry[]; complete: boolean; day_uploaded: boolean; permission_file: string | null }
interface SaveResult { entries: number; complete: boolean; note: string; emails_waiting: number }

const blank = (): Entry => ({ employee_code: "", start: "", end: "", status: "APPROVED" });

function yesterday(): string {
  const d = new Date(Date.now() - 86_400_000 + 5.5 * 3_600_000);   // IST
  return d.toISOString().slice(0, 10);
}

export function PermissionEntryCard({ canEdit }: { canEdit: boolean }) {
  const [day, setDay] = useState(yesterday);
  const loaded = useApi<DayPermissions>(`/v1/days/${day}/permissions`);
  const [rows, setRows] = useState<Entry[]>([]);
  const [complete, setComplete] = useState(false);
  const act = useAction();
  const [saved, setSaved] = useState<SaveResult | null>(null);

  useEffect(() => {
    if (loaded.data) { setRows(loaded.data.entries.map((e) => ({ ...e }))); setComplete(loaded.data.complete); }
  }, [loaded.data]);
  useEffect(() => setSaved(null), [day]);

  const set = (i: number, patch: Partial<Entry>) => setRows((all) => all.map((r, j) => (j === i ? { ...r, ...patch } : r)));
  const save = async () => {
    const entries = rows.filter((r) => r.employee_code.trim() || r.start || r.end);
    const out = await act.run(() => api.put<SaveResult>(`/v1/days/${day}/permissions`, { entries, complete }));
    if (out) { setSaved(out); loaded.reload(); }
  };
  const d = loaded.data;

  return (
    <Card title="Permissions (typed in)">
      <p className="small muted">
        Pocket HRMS has no permission data in its APIs, so permissions come from HR: upload the Permission Report above, or
        type them here. Typed permissions count exactly like rows of the report: an approved window excuses late arrival or
        early leaving inside it; a pending one is only shown.
      </p>
      <Toolbar>
        <Field label="Day"><input type="date" value={day} onChange={(e) => e.target.value && setDay(e.target.value)} /></Field>
        {d && <span className="small muted">
          {d.day_uploaded ? "Attendance is in for this day." : "Attendance not in yet; permissions apply when it is."}
          {d.permission_file ? ` Permission Report uploaded: ${d.permission_file}.` : ""}
        </span>}
      </Toolbar>
      <div className="table-wrap">
        <table className="data-table perm-table">
          <thead><tr><th scope="col">Employee code</th><th scope="col">From</th><th scope="col">To</th><th scope="col">Status</th><th scope="col"><span className="sr-only">Remove</span></th></tr></thead>
          <tbody>
            {rows.map((r, i) => (
              <tr key={i}>
                <td><input aria-label={`Employee code, row ${i + 1}`} value={r.employee_code} disabled={!canEdit}
                  onChange={(e) => set(i, { employee_code: e.target.value.toUpperCase() })} /></td>
                <td><input aria-label={`From, row ${i + 1}`} type="time" value={r.start} disabled={!canEdit} onChange={(e) => set(i, { start: e.target.value })} /></td>
                <td><input aria-label={`To, row ${i + 1}`} type="time" value={r.end} disabled={!canEdit} onChange={(e) => set(i, { end: e.target.value })} /></td>
                <td><select aria-label={`Status, row ${i + 1}`} value={r.status} disabled={!canEdit}
                  onChange={(e) => set(i, { status: e.target.value as Entry["status"] })}>
                  <option value="APPROVED">Approved</option><option value="PENDING">Pending</option></select></td>
                <td>{canEdit && <button type="button" className="btn btn-ghost btn-small" onClick={() => setRows((all) => all.filter((_, j) => j !== i))}
                  aria-label={`Remove row ${i + 1}`}>Remove</button>}</td>
              </tr>
            ))}
            {rows.length === 0 && <tr><td colSpan={5} className="muted">No permissions typed in for {formatDate(day)}.</td></tr>}
          </tbody>
        </table>
      </div>
      {canEdit && (
        <Toolbar>
          <button type="button" className="btn btn-ghost btn-small" onClick={() => setRows((all) => [...all, blank()])}>Add a permission</button>
          <label className="check">
            <input type="checkbox" checked={complete} onChange={(e) => setComplete(e.target.checked)} />
            All permissions of {formatDate(day)} are entered (counts like an uploaded Permission Report)
          </label>
          <button type="button" className="btn btn-primary btn-small" disabled={act.busy} onClick={() => void save()}>Save permissions</button>
        </Toolbar>
      )}
      <ActionMessages error={act.error} message={act.message} />
      {saved && (
        <Notice kind="ok">{saved.note}{" "}
          {saved.emails_waiting > 0 && <Link to={`/mail?date=${day}`}><strong>Review and approve {saved.emails_waiting} email(s) →</strong></Link>}
        </Notice>
      )}
    </Card>
  );
}
