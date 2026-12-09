import { useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { useApi, withQuery } from "../../api/useApi";
import { Card, DataTable, ErrorNotice, Field, FilterGrid, KpiCard, Loading, Notice, PageHeader } from "../../components/ui";
import { fmtMonth } from "../../components/viz";
import { EmploymentBadge, FlagBadges, NoDataYet, dayText, num, setParam, type EntryRow, type Option } from "./common";

interface WorkerRow {
  workforce_id: string; source_id: string; name: string; employment: string; pocket_code: string | null;
  pocket_status: string | null; department: string | null; designation: string | null; first_seen: string | null;
  last_seen: string | null; status: string; days: number; extra_hours: number;
}
interface WorkerList { rows: WorkerRow[]; employment_types: Option[] }
interface WorkerDetail {
  worker: { workforce_id: string; source_id: string; name: string; employment: string; employment_text: string; status: string;
    source_system: string; first_seen: string | null; last_seen: string | null; names_in_sheet: string[] };
  pocket: { code: string; name: string; department: string | null; designation: string | null; category: string | null;
    status: string; date_of_joining: string | null } | null;
  months: { month: string; days: number; shift_hours: number; extra_hours: number; flagged: number }[];
  assignments: { department: string; designation: string; rows: number }[];
  entries: EntryRow[];
}

const TITLE = "Workforce master";

/** One row per employee number seen in the sheet, with its Workforce ID and whether Pocket HRMS knows it. */
export function Workforce360WorkersPage() {
  const [params, setParams] = useSearchParams();
  const id = params.get("id");
  return id ? <WorkerProfile id={id} onBack={() => setParams(setParam(params, "id", null))} /> : <WorkerList />;
}

function WorkerList() {
  const [params, setParams] = useSearchParams();
  const employment = params.get("employment"), department = params.get("department");
  const [q, setQ] = useState("");
  const { data, error, loading } = useApi<WorkerList>(withQuery("/v1/workforce360/workers", { employment, department }));
  if (error) return <><PageHeader title={TITLE} subtitle="Workforce360" /><ErrorNotice error={error} /></>;
  if (!data && loading) return <><PageHeader title={TITLE} subtitle="Workforce360" /><Loading lines={6} /></>;
  if (!data) return null;
  if (!data.rows.length && !employment && !department) return <><PageHeader title={TITLE} subtitle="Workforce360" /><NoDataYet /></>;
  const rows = q.trim() ? data.rows.filter((r) => `${r.name} ${r.source_id} ${r.workforce_id}`.toLowerCase().includes(q.trim().toLowerCase())) : data.rows;
  const departments = [...new Set(data.rows.map((r) => r.department).filter((d): d is string => !!d))].sort();
  const onRoll = data.rows.filter((r) => r.employment === "ON_ROLL").length;

  return (
    <>
      <PageHeader title={TITLE} subtitle="Workforce360 · every employee number seen in the working-hours sheet" />
      <Notice kind="info">
        Employment type is never guessed from the number. A number found in Pocket HRMS is <strong>on-roll</strong>; any other
        number stays <strong>Not in Pocket HRMS</strong> until the contract worker register confirms it.
      </Notice>
      <div className="kpi-grid">
        <KpiCard label="People" value={num(data.rows.length)} tone="brand" />
        <KpiCard label="On-roll" value={num(onRoll)} tone="ok" />
        <KpiCard label="Not in Pocket HRMS" value={num(data.rows.length - onRoll)} tone="warn" />
      </div>
      <FilterGrid active={(employment ? 1 : 0) + (department ? 1 : 0)}>
        <Field label="Employment">
          <select value={employment ?? ""} onChange={(e) => setParams(setParam(params, "employment", e.target.value))}>
            <option value="">Everyone</option>
            {data.employment_types.map((o) => <option key={o.value} value={o.value}>{o.text}</option>)}
          </select>
        </Field>
        <Field label="Department">
          <select value={department ?? ""} onChange={(e) => setParams(setParam(params, "department", e.target.value))}>
            <option value="">All departments</option>
            {departments.map((d) => <option key={d} value={d}>{d}</option>)}
          </select>
        </Field>
        <Field label="Name or number"><input value={q} placeholder="Search" onChange={(e) => setQ(e.target.value)} /></Field>
      </FilterGrid>
      <DataTable rows={rows} rowKey={(r) => r.workforce_id} exportName="workforce360-master" columns={[
        { header: "Workforce ID", render: (r) => <Link to={`/workforce360/workers?id=${r.workforce_id}`}>{r.workforce_id}</Link>, value: (r) => r.workforce_id },
        { header: "Emp. No.", render: (r) => r.source_id },
        { header: "Name", render: (r) => r.name },
        { header: "Type", render: (r) => <><EmploymentBadge value={r.employment} />{r.pocket_code && <div className="muted small">{r.pocket_code} · {r.pocket_status}</div>}</>, value: (r) => r.employment },
        { header: "Department", render: (r) => r.department ?? "—" },
        { header: "Designation", render: (r) => r.designation ?? "—" },
        { header: "First seen", render: (r) => r.first_seen ?? "—" },
        { header: "Last seen", render: (r) => r.last_seen ?? "—" },
        { header: "Days", render: (r) => num(r.days), value: (r) => r.days },
        { header: "Extra hours", render: (r) => num(r.extra_hours, 2), value: (r) => r.extra_hours },
      ]} />
    </>
  );
}

function WorkerProfile({ id, onBack }: { id: string; onBack: () => void }) {
  const { data, error, loading } = useApi<WorkerDetail>(`/v1/workforce360/workers/${encodeURIComponent(id)}`);
  const back = <button type="button" className="btn btn-ghost btn-small" onClick={onBack}>Back to the list</button>;
  if (error) return <><PageHeader title={TITLE} actions={back} /><ErrorNotice error={error} /></>;
  if (!data && loading) return <><PageHeader title={TITLE} actions={back} /><Loading lines={6} /></>;
  if (!data) return null;
  const w = data.worker;
  const total = data.months.reduce((a, m) => ({ days: a.days + m.days, extra: a.extra + m.extra_hours }), { days: 0, extra: 0 });
  return (
    <>
      <PageHeader title={w.name} subtitle={<>{w.workforce_id} · Emp. No. {w.source_id} · <EmploymentBadge value={w.employment} /></>} actions={back} />
      <div className="kpi-grid">
        <KpiCard label="Days in the sheet" value={num(total.days)} tone="brand" hint={`${w.first_seen ?? "—"} to ${w.last_seen ?? "—"}`} />
        <KpiCard label="Extra hours" value={num(total.extra, 2)} />
        <KpiCard label="Source" value={w.source_system === "DAILY_HOURS_SHEET" ? "Hours sheet" : w.source_system} hint={w.status} />
      </div>
      {w.names_in_sheet.length > 1 && <Notice kind="warn">This number is written with {w.names_in_sheet.length} different names in the sheet: {w.names_in_sheet.join(", ")}.</Notice>}
      <div className="grid-2">
        <Card title="Pocket HRMS">
          {data.pocket ? (
            <dl className="facts">
              <div><dt>Code</dt><dd>{data.pocket.code}</dd></div>
              <div><dt>Name</dt><dd>{data.pocket.name}</dd></div>
              <div><dt>Department</dt><dd>{data.pocket.department ?? "—"}</dd></div>
              <div><dt>Designation</dt><dd>{data.pocket.designation ?? "—"}</dd></div>
              <div><dt>Category</dt><dd>{data.pocket.category ?? "—"}</dd></div>
              <div><dt>Status</dt><dd>{data.pocket.status}</dd></div>
              <div><dt>Joined</dt><dd>{data.pocket.date_of_joining ?? "—"}</dd></div>
            </dl>
          ) : <p className="muted">This number is not in Pocket HRMS. Its employment type and contractor wait for the contract worker register.</p>}
        </Card>
        <Card title="Department and designation in the sheet">
          <DataTable rows={data.assignments} rowKey={(a) => `${a.department}|${a.designation}`} pageSize={0} columns={[
            { header: "Department", render: (a) => a.department },
            { header: "Designation", render: (a) => a.designation },
            { header: "Rows", render: (a) => num(a.rows), value: (a) => a.rows },
          ]} />
        </Card>
      </div>
      <Card title="By month">
        <DataTable rows={data.months} rowKey={(m) => m.month} pageSize={0} columns={[
          { header: "Month", render: (m) => fmtMonth(m.month), value: (m) => m.month },
          { header: "Days", render: (m) => num(m.days), value: (m) => m.days },
          { header: "Shift hours", render: (m) => num(m.shift_hours, 2), value: (m) => m.shift_hours },
          { header: "Extra hours", render: (m) => num(m.extra_hours, 2), value: (m) => m.extra_hours },
          { header: "Rows to check", render: (m) => num(m.flagged), value: (m) => m.flagged },
        ]} />
      </Card>
      <Card title="Rows in the sheet">
        <DataTable rows={data.entries} rowKey={(r) => String(r.id)} exportName={`workforce360-${w.workforce_id}`} columns={[
          { header: "Date", render: (r) => dayText(r.date), value: (r) => r.date },
          { header: "Department", render: (r) => r.department },
          { header: "Shift time", render: (r) => r.shift_text ?? "—" },
          { header: "Shift h", render: (r) => num(r.shift_hours, 2), value: (r) => r.shift_hours },
          { header: "Extra h", render: (r) => num(r.extra_hours, 2), value: (r) => r.extra_hours },
          { header: "Total h", render: (r) => r.total_hours !== null ? num(r.total_hours, 2) : (r.total_raw ?? "—"), value: (r) => r.total_hours },
          { header: "Remark", render: (r) => r.remark ?? "" },
          { header: "Checks", render: (r) => <FlagBadges flags={r.flags} />, value: (r) => r.flags.join(" ") },
        ]} />
      </Card>
    </>
  );
}
