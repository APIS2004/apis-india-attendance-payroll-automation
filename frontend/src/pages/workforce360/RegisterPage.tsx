import { useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { useApi, withQuery } from "../../api/useApi";
import { DataTable, ErrorNotice, Field, FilterGrid, Loading, Notice, PageHeader } from "../../components/ui";
import { EmploymentBadge, FlagBadges, MonthSelect, NoDataYet, dayText, num, setParam, type EntryRow, type FlagInfo, type MonthInfo } from "./common";

interface Register { month: string | null; total: number; limit: number; rows: EntryRow[]; flags: FlagInfo[] }
interface Overview { months: MonthInfo[]; filters: { departments: string[]; employment_types: { value: string; text: string }[] } }

const TITLE = "Hours register";

/** Every row of the daily working-hours sheet, as written, with its standard department and its checks. */
export function Workforce360RegisterPage() {
  const [params, setParams] = useSearchParams();
  const month = params.get("month"), department = params.get("department"), employment = params.get("employment");
  const flag = params.get("flag"), day = params.get("day"), q = params.get("q");
  const [text, setText] = useState(q ?? "");
  const meta = useApi<Overview>(withQuery("/v1/workforce360/overview", { month }));
  const { data, error, loading } = useApi<Register>(withQuery("/v1/workforce360/entries", { month, department, employment, flag, day, q }));
  const set = (key: string, value: string | null) => setParams(setParam(params, key, value));
  const active = [department, employment, flag, day, q].filter(Boolean).length;

  if (error) return <><PageHeader title={TITLE} subtitle="Workforce360" /><ErrorNotice error={error} /></>;
  if (!data && loading) return <><PageHeader title={TITLE} subtitle="Workforce360" /><Loading lines={6} /></>;
  if (!data) return null;
  if (!data.month) return <><PageHeader title={TITLE} subtitle="Workforce360" /><NoDataYet /></>;

  return (
    <>
      <PageHeader title={TITLE} subtitle="Workforce360 · one row per person per date, as written in the sheet" />
      <FilterGrid active={active}>
        <MonthSelect months={meta.data?.months ?? []} value={data.month} onChange={(m) => set("month", m)} />
        <Field label="Department">
          <select value={department ?? ""} onChange={(e) => set("department", e.target.value)}>
            <option value="">All departments</option>
            {(meta.data?.filters.departments ?? []).map((d) => <option key={d} value={d}>{d}</option>)}
          </select>
        </Field>
        <Field label="Employment">
          <select value={employment ?? ""} onChange={(e) => set("employment", e.target.value)}>
            <option value="">Everyone</option>
            {(meta.data?.filters.employment_types ?? []).map((o) => <option key={o.value} value={o.value}>{o.text}</option>)}
          </select>
        </Field>
        <Field label="Data check">
          <select value={flag ?? ""} onChange={(e) => set("flag", e.target.value)}>
            <option value="">Any row</option>
            {data.flags.map((f) => <option key={f.flag} value={f.flag}>{f.text}</option>)}
          </select>
        </Field>
        <Field label="Date">
          <input type="date" value={day ?? ""} onChange={(e) => set("day", e.target.value)} />
        </Field>
        <Field label="Name or number">
          <input value={text} placeholder="Search" onChange={(e) => setText(e.target.value)}
            onBlur={() => set("q", text.trim())} onKeyDown={(e) => { if (e.key === "Enter") set("q", text.trim()); }} />
        </Field>
      </FilterGrid>
      {active > 0 && <p className="small"><button type="button" className="btn btn-ghost btn-small" onClick={() => { setText(""); setParams(setParam(new URLSearchParams(), "month", data.month)); }}>Clear filters</button></p>}
      {data.total > data.limit && <Notice kind="warn">Showing the first {num(data.limit)} of {num(data.total)} rows: narrow the filters.</Notice>}
      <DataTable rows={data.rows} rowKey={(r) => String(r.id)} search exportName={`workforce360-register-${data.month}`}
        empty={<p className="muted">No rows match these filters.</p>}
        columns={[
          { header: "Date", render: (r) => dayText(r.date), value: (r) => r.date },
          { header: "Name", render: (r) => r.workforce_id ? <Link to={`/workforce360/workers?id=${r.workforce_id}`}>{r.name}</Link> : r.name, value: (r) => r.name },
          { header: "Emp. No.", render: (r) => r.source_id ?? <span className="muted">none</span>, value: (r) => r.source_id ?? "" },
          { header: "Type", render: (r) => <EmploymentBadge value={r.employment} />, value: (r) => r.employment },
          { header: "Department", render: (r) => r.department },
          { header: "Designation", render: (r) => r.designation },
          { header: "Shift time", render: (r) => <>{r.shift_text ?? "—"}{r.shift_start && <div className="muted small">{r.shift_start} to {r.shift_end} ({num(r.shift_span, 2)} h)</div>}</>, value: (r) => r.shift_text ?? "" },
          { header: "Shift h", render: (r) => num(r.shift_hours, 2), value: (r) => r.shift_hours },
          { header: "Extra h", render: (r) => num(r.extra_hours, 2), value: (r) => r.extra_hours },
          { header: "Total h", render: (r) => r.total_hours !== null ? num(r.total_hours, 2) : <span className="muted">{r.total_raw ?? "—"}</span>, value: (r) => r.total_hours },
          { header: "Remark", render: (r) => r.remark ?? "" },
          { header: "Checks", render: (r) => <FlagBadges flags={r.flags} />, value: (r) => r.flags.join(" ") },
        ]} />
    </>
  );
}
