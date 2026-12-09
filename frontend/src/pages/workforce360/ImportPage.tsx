import { useRef, useState } from "react";
import { Link } from "react-router-dom";
import { api } from "../../api/client";
import { useAction, useApi } from "../../api/useApi";
import { useAuth } from "../../auth/AuthContext";
import { ActionMessages, Badge, Card, DataTable, KpiCard, Notice, PageHeader } from "../../components/ui";
import { FlagBadges, num } from "./common";

interface Preview {
  file_name: string; rows: number; skipped: { row: number; reason: string }[]; skipped_count: number;
  period_from: string | null; period_to: string | null; days: number; people: number; on_roll: number; not_in_pocket: number;
  new_workers: number; no_id_rows: number; flagged_rows: number; flags: { flag: string; text: string; rows: number; info: boolean }[];
  columns: Record<string, string>; already_imported: boolean; loaded_rows_on_these_dates: number;
  sample: { row: number; date: string; source_id: string | null; name: string; flags: string[] }[];
}
interface Imported { batch_id: number; rows: number; replaced: number; workers: number; flagged_rows: number; period_from: string | null; period_to: string | null }
interface Batch { id: number; file_name: string; imported_by: string; imported_at: string | null; period_from: string | null;
  period_to: string | null; rows: number; rows_current: number; flagged_rows: number; replaced: number; workers: number; status: string }

const TITLE = "Sheet import";
const STATUS_KIND: Record<string, "ok" | "warn" | "info"> = { CURRENT: "ok", PARTLY_REPLACED: "warn", REPLACED: "info" };

/** Upload the plant's daily working-hours sheet: preview first (nothing saved), then import. */
export function Workforce360ImportPage() {
  const { hasPermission } = useAuth();
  const canUpload = hasPermission("UPLOAD_AND_SEND");
  const history = useApi<Batch[]>("/v1/workforce360/imports");
  const input = useRef<HTMLInputElement>(null);
  const [file, setFile] = useState<File | null>(null);
  const [preview, setPreview] = useState<Preview | null>(null);
  const [replace, setReplace] = useState(false);
  const [done, setDone] = useState<Imported | null>(null);
  const act = useAction();

  const form = (f: File) => { const fd = new FormData(); fd.append("file", f); return fd; };
  const choose = async (f: File | undefined) => {
    if (!f) return;
    setFile(f); setPreview(null); setDone(null); setReplace(false);
    const p = await act.run(() => api.upload<Preview>("/v1/workforce360/import/preview", form(f)));
    if (p) setPreview(p);
  };
  const confirm = async () => {
    if (!file) return;
    const fd = form(file);
    fd.append("replace", replace ? "true" : "false");
    const r = await act.run(() => api.upload<Imported>("/v1/workforce360/import", fd), (x) => `Imported ${x.rows} rows for ${x.workers} people.`);
    if (r) { setDone(r); setPreview(null); setFile(null); history.reload(); }
  };

  return (
    <>
      <PageHeader title={TITLE} subtitle="Workforce360 · the plant's daily working-hours sheet (Excel or CSV)" />
      <Card title="Upload">
        <p className="muted small">Expected columns (found by name, in any order): Date, Department, Name, Emp. No., Designation,
          Shift time, Shift Hours, Extra Hours, Total Working Hours, REMARK. The file is checked first; nothing is saved until you
          press Import.</p>
        {canUpload ? (
          <label className="btn btn-primary btn-inline file-btn">
            {act.busy && !preview ? "Reading…" : file ? "Choose another file" : "Choose file"}
            <input ref={input} type="file" accept=".xlsx,.xlsm,.csv" hidden aria-label="Working-hours sheet"
              onChange={(e) => { void choose(e.target.files?.[0]); e.target.value = ""; }} />
          </label>
        ) : <Notice kind="info">Uploading needs the upload permission (HR or Administrator).</Notice>}
        <ActionMessages error={act.error} message={act.message} />
        {done && (
          <Notice kind="ok">Imported {num(done.rows)} rows ({done.period_from} to {done.period_to}) for {num(done.workers)} people
            {done.replaced > 0 && <>; {num(done.replaced)} older rows for these dates are kept in history</>}. {num(done.flagged_rows)} rows
            have checks. <Link to="/workforce360">Open the overview</Link></Notice>
        )}
      </Card>

      {preview && (
        <Card title={`Preview: ${preview.file_name}`}>
          {preview.already_imported && <Notice kind="warn">This exact file was imported before.</Notice>}
          <div className="kpi-grid kpi-grid-4">
            <KpiCard label="Rows" value={num(preview.rows)} tone="brand" hint={`${preview.period_from} to ${preview.period_to} · ${preview.days} days`} />
            <KpiCard label="People" value={num(preview.people)} hint={`${preview.new_workers} new to the workforce master`} />
            <KpiCard label="On-roll (in Pocket HRMS)" value={num(preview.on_roll)} tone="ok" hint={`${preview.not_in_pocket} not in Pocket HRMS`} />
            <KpiCard label="Rows with checks" value={num(preview.flagged_rows)} tone={preview.flagged_rows ? "warn" : "ok"}
              hint={preview.skipped_count ? `${preview.skipped_count} rows skipped (no date or name)` : "no rows skipped"} />
          </div>
          {preview.flags.length > 0 && (
            <DataTable rows={preview.flags} rowKey={(f) => f.flag} pageSize={0} columns={[
              { header: "Check", render: (f) => <>{f.text} {f.info && <Badge kind="info">information</Badge>}</>, value: (f) => f.text },
              { header: "Rows", render: (f) => num(f.rows), value: (f) => f.rows },
            ]} />
          )}
          {preview.sample.length > 0 && (
            <details>
              <summary>First rows with checks</summary>
              <DataTable rows={preview.sample} rowKey={(r) => String(r.row)} pageSize={0} columns={[
                { header: "Sheet row", render: (r) => r.row, value: (r) => r.row },
                { header: "Date", render: (r) => r.date },
                { header: "Emp. No.", render: (r) => r.source_id ?? "none" },
                { header: "Name", render: (r) => r.name },
                { header: "Checks", render: (r) => <FlagBadges flags={r.flags} />, value: (r) => r.flags.join(" ") },
              ]} />
            </details>
          )}
          {preview.loaded_rows_on_these_dates > 0 && (
            <Notice kind="warn">
              {num(preview.loaded_rows_on_these_dates)} rows are already loaded for these dates.
              <label className="inline-actions"><input type="checkbox" checked={replace} onChange={(e) => setReplace(e.target.checked)} />
                Replace these dates with this file (the older rows are kept in history)</label>
            </Notice>
          )}
          <div className="form-actions">
            <button type="button" className="btn btn-primary" disabled={act.busy || preview.already_imported || (preview.loaded_rows_on_these_dates > 0 && !replace)}
              onClick={() => void confirm()}>{act.busy ? "Importing…" : `Import ${num(preview.rows)} rows`}</button>
            <button type="button" className="btn btn-ghost" disabled={act.busy} onClick={() => { setPreview(null); setFile(null); }}>Cancel</button>
          </div>
        </Card>
      )}

      <Card title="Import history">
        <DataTable rows={history.data ?? []} rowKey={(b) => String(b.id)} pageSize={20}
          empty={<p className="muted">No sheet imported yet.</p>} columns={[
            { header: "File", render: (b) => b.file_name },
            { header: "Period", render: (b) => `${b.period_from ?? "—"} to ${b.period_to ?? "—"}`, value: (b) => b.period_from },
            { header: "Rows", render: (b) => <>{num(b.rows)}{b.rows_current !== b.rows && <div className="muted small">{num(b.rows_current)} current</div>}</>, value: (b) => b.rows },
            { header: "People", render: (b) => num(b.workers), value: (b) => b.workers },
            { header: "With checks", render: (b) => num(b.flagged_rows), value: (b) => b.flagged_rows },
            { header: "Status", render: (b) => <Badge kind={STATUS_KIND[b.status] ?? "info"}>{b.status.replace(/_/g, " ").toLowerCase()}</Badge>, value: (b) => b.status },
            { header: "Imported", render: (b) => <>{b.imported_at ? new Date(b.imported_at).toLocaleString("en-IN") : "—"}<div className="muted small">{b.imported_by}</div></>, value: (b) => b.imported_at },
          ]} />
      </Card>
    </>
  );
}
