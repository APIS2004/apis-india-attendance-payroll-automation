import { useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { api } from "../../api/client";
import { useAction, useApi, withQuery } from "../../api/useApi";
import { useAuth } from "../../auth/AuthContext";
import { ActionMessages, Badge, Card, DataTable, ErrorNotice, FilterGrid, KpiCard, Loading, PageHeader } from "../../components/ui";
import { MonthSelect, NoDataYet, num, setParam, type MonthInfo } from "./common";

interface Checks {
  month: string | null; months: MonthInfo[]; rows: number;
  flags: { flag: string; text: string; rows: number; people: number; info: boolean }[];
  labels_unconfirmed: number; labels_total: number; workers_not_in_pocket: number;
}
interface Label { kind: "DEPARTMENT" | "DESIGNATION"; raw: string; label: string; confirmed: boolean; rows: number;
  updated_by: string | null; updated_at: string | null }

const TITLE = "Data checks";
const WHAT_TO_DO: Record<string, string> = {
  NO_ID: "Add the employee number in the sheet and upload it again.",
  DUPLICATE_DAY: "Keep one row per person per date, or confirm both are real.",
  ID_MANY_NAMES: "Same number, different spellings or two people: correct the name or the number.",
  NAME_MANY_IDS: "May be two people with the same name: information only, never merged.",
  TOTAL_IS_EXTRA: "Total working hours equal the extra hours only: confirm what Total means (decision D06).",
  TOTAL_MISMATCH: "Total working hours are neither shift + extra nor extra: correct the row.",
  HOURS_NOT_NUMBER: "A typing error in an hours cell (for example '10..5').",
  SHIFT_UNCLEAR: "Write the shift as 'start to end' (two shifts in one cell cannot be read).",
};

/** What in the sheet needs a look, and the standard names for its department and designation spellings. */
export function Workforce360ChecksPage() {
  const [params, setParams] = useSearchParams();
  const month = params.get("month");
  const { data, error, loading, reload } = useApi<Checks>(withQuery("/v1/workforce360/checks", { month }));
  const labels = useApi<Label[]>("/v1/workforce360/labels");
  if (error) return <><PageHeader title={TITLE} subtitle="Workforce360" /><ErrorNotice error={error} /></>;
  if (!data && loading) return <><PageHeader title={TITLE} subtitle="Workforce360" /><Loading lines={6} /></>;
  if (!data) return null;
  if (!data.month) return <><PageHeader title={TITLE} subtitle="Workforce360" /><NoDataYet /></>;
  const toCheck = data.flags.filter((f) => !f.info).reduce((n, f) => n + f.rows, 0);

  return (
    <>
      <PageHeader title={TITLE} subtitle="Workforce360 · nothing is corrected silently: each doubt is flagged for HR" />
      <FilterGrid>
        <MonthSelect months={data.months} value={data.month} onChange={(m) => setParams(setParam(params, "month", m))} />
      </FilterGrid>
      <div className="kpi-grid">
        <KpiCard label="Rows this month" value={num(data.rows)} />
        <KpiCard label="Checks raised" value={num(toCheck)} tone={toCheck ? "warn" : "ok"} hint="a row can have several" />
        <KpiCard label="Names not confirmed" value={`${data.labels_unconfirmed} of ${data.labels_total}`} tone={data.labels_unconfirmed ? "warn" : "ok"} hint="departments and designations" />
        <KpiCard label="Not in Pocket HRMS" value={num(data.workers_not_in_pocket)} tone="info" hint="wait for the contract worker register" />
      </div>
      <Card title="Checks in the sheet">
        <DataTable rows={data.flags} rowKey={(f) => f.flag} pageSize={0} columns={[
          { header: "Check", render: (f) => <>{f.text} {f.info && <Badge kind="info">information</Badge>}</>, value: (f) => f.text },
          { header: "Rows", render: (f) => f.rows ? <Link to={`/workforce360/register?month=${data.month}&flag=${f.flag}`}>{num(f.rows)}</Link> : "0", value: (f) => f.rows },
          { header: "People", render: (f) => num(f.people), value: (f) => f.people },
          { header: "What to do", render: (f) => <span className="small">{WHAT_TO_DO[f.flag] ?? ""}</span>, sortable: false },
        ]} />
      </Card>
      {labels.data && <LabelEditor labels={labels.data} onSaved={() => { labels.reload(); reload(); }} />}
    </>
  );
}

function LabelEditor({ labels, onSaved }: { labels: Label[]; onSaved: () => void }) {
  const { hasPermission } = useAuth();
  const canEdit = hasPermission("MANAGE_SETTINGS");
  const [kind, setKind] = useState<Label["kind"]>("DEPARTMENT");
  const [edit, setEdit] = useState<Record<string, string>>({});
  const act = useAction();
  const rows = labels.filter((l) => l.kind === kind);
  const save = (l: Label, confirmed: boolean) => act.run(
    () => api.put("/v1/workforce360/labels", { kind: l.kind, raw: l.raw, label: edit[l.raw] ?? l.label, confirmed }),
    () => { onSaved(); setEdit((e) => { const n = { ...e }; delete n[l.raw]; return n; }); return `${l.raw}: saved`; });

  return (
    <Card title="Standard names" actions={
      <div className="seg" role="group" aria-label="Which names">
        <button type="button" className={kind === "DEPARTMENT" ? "on" : ""} aria-pressed={kind === "DEPARTMENT"} onClick={() => setKind("DEPARTMENT")}>Departments</button>
        <button type="button" className={kind === "DESIGNATION" ? "on" : ""} aria-pressed={kind === "DESIGNATION"} onClick={() => setKind("DESIGNATION")}>Designations</button>
      </div>}>
      <p className="muted small">Spellings that differ only in capitals or spaces are already one name. Give two spellings the
        same standard name to join them (for example "Opretor" as "Operator"). A name applies to every month at once.
        {!canEdit && " Only users who manage settings can change names."}</p>
      <ActionMessages error={act.error} message={act.message} />
      <DataTable rows={rows} rowKey={(l) => l.raw} pageSize={0} search columns={[
        { header: "In the sheet", render: (l) => l.raw },
        { header: "Rows", render: (l) => num(l.rows), value: (l) => l.rows },
        { header: "Standard name", render: (l) => canEdit
          ? <input aria-label={`Standard name for ${l.raw}`} value={edit[l.raw] ?? l.label} onChange={(e) => setEdit({ ...edit, [l.raw]: e.target.value })} />
          : l.label, value: (l) => l.label },
        { header: "Status", render: (l) => l.confirmed ? <Badge kind="ok">confirmed</Badge> : <Badge kind="warn">not confirmed</Badge>,
          value: (l) => (l.confirmed ? 1 : 0) },
        { header: "", sortable: false, render: (l) => canEdit && (
          <span className="inline-actions">
            <button type="button" className="btn btn-primary btn-small" disabled={act.busy} onClick={() => void save(l, true)}>
              {l.confirmed && edit[l.raw] === undefined ? "Save" : "Confirm"}</button>
            {l.confirmed && <button type="button" className="btn btn-ghost btn-small" disabled={act.busy} onClick={() => void save(l, false)}>Unconfirm</button>}
          </span>) },
      ]} />
    </Card>
  );
}
