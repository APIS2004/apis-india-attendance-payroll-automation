import { Link, useNavigate, useSearchParams } from "react-router-dom";
import { useApi, withQuery } from "../../api/useApi";
import { Badge, Card, DataTable, ErrorNotice, Field, FilterGrid, KpiCard, Loading, Notice, PageHeader } from "../../components/ui";
import { ChartFrame, Columns, HBarList, SERIES, TrendChart, fmtMonth } from "../../components/viz";
import { EmploymentBadge, MonthSelect, NoDataYet, hours, num, setParam, type MonthInfo, type Option } from "./common";

interface Overview {
  month: string | null;
  months: MonthInfo[];
  filters: { department: string | null; employment: string | null; departments: string[]; employment_types: Option[] };
  kpis: {
    people: number; on_roll: number; not_in_pocket: number; no_id_rows: number; worker_days: number; days: number;
    avg_people_per_day: number | null; shift_hours: number; extra_hours: number; total_hours: number;
    avg_extra_per_day: number | null; flagged_rows: number; departments: number;
  };
  by_department: { department: string; confirmed: boolean; people: number; on_roll: number; not_in_pocket: number;
    worker_days: number; extra_hours: number; shift_hours: number }[];
  by_day: { date: string; people: number; worker_days: number; extra_hours: number }[];
  by_designation: { designation: string; worker_days: number }[];
  extra_bands: { band: string; worker_days: number }[];
  top_extra: { workforce_id: string | null; source_id: string; name: string; department: string; employment: string;
    days: number; extra_hours: number }[];
  shift_patterns: { shift: string; worker_days: number }[];
  remarks: { remark: string; rows: number }[];
  freshness: { imported_at: string | null; imported_by: string | null; file_name: string | null; period_from: string | null; period_to: string | null };
  alerts: { kind: "warn" | "info" | "fail"; text: string; to: string }[];
  decisions_open: number;
}
interface Decision { id: string; area: string; need: string; blocks: string; status: string }

const TITLE = "Workforce overview";

/** Workforce360 home: who worked extra hours, where, and how much, from the plant's daily working-hours sheet. */
export function Workforce360OverviewPage() {
  const [params, setParams] = useSearchParams();
  const nav = useNavigate();
  const month = params.get("month"), department = params.get("department"), employment = params.get("employment");
  const { data, error, loading } = useApi<Overview>(withQuery("/v1/workforce360/overview", { month, department, employment }));
  const decisions = useApi<Decision[]>("/v1/workforce360/decisions");

  if (loading && !data) return <><PageHeader title={TITLE} subtitle="Workforce360" /><Loading lines={5} /></>;
  if (error) return <><PageHeader title={TITLE} subtitle="Workforce360" /><ErrorNotice error={error} /></>;
  if (!data) return null;
  if (!data.month) return <><PageHeader title={TITLE} subtitle="Workforce360" /><NoDataYet /></>;

  const k = data.kpis;
  const f = data.freshness;
  const drill = (extra: Record<string, string | null>) => {
    let p = new URLSearchParams();
    for (const [key, v] of Object.entries({ month: data.month, department, employment, ...extra })) p = setParam(p, key, v);
    nav(`/workforce360/register?${p.toString()}`);
  };
  const active = (department ? 1 : 0) + (employment ? 1 : 0);

  return (
    <>
      <PageHeader title={TITLE}
        subtitle={<>Workforce360 · plant daily working-hours sheet, {fmtMonth(data.month)}
          {f.imported_at && <> · last upload {new Date(f.imported_at).toLocaleString("en-IN")} by {f.imported_by}</>}</>} />

      <Notice kind="info">
        This is the first cut, built on the data we have today: the daily working-hours sheet, matched against Pocket HRMS.
        Hours are shown <strong>as reported in the sheet</strong>. Incentive, overtime, budget and cost figures wait for the
        business inputs listed below.
      </Notice>

      <FilterGrid active={active}>
        <MonthSelect months={data.months} value={data.month} onChange={(m) => setParams(setParam(params, "month", m))} />
        <Field label="Department">
          <select value={department ?? ""} onChange={(e) => setParams(setParam(params, "department", e.target.value))}>
            <option value="">All departments</option>
            {data.filters.departments.map((d) => <option key={d} value={d}>{d}</option>)}
          </select>
        </Field>
        <Field label="Employment">
          <select value={employment ?? ""} onChange={(e) => setParams(setParam(params, "employment", e.target.value))}>
            <option value="">Everyone</option>
            {data.filters.employment_types.map((o) => <option key={o.value} value={o.value}>{o.text}</option>)}
          </select>
        </Field>
      </FilterGrid>

      {data.alerts.length > 0 && (
        <div className="stack-sm">
          {data.alerts.map((a) => <Notice key={a.text} kind={a.kind}>{a.text}. <Link to={a.to}>Open</Link></Notice>)}
        </div>
      )}

      <div className="kpi-grid kpi-grid-4">
        <KpiCard label="People in the sheet" value={num(k.people)} tone="brand"
          hint={`distinct employee numbers · ${num(k.avg_people_per_day, 1)} a day on average`} />
        <KpiCard label="On-roll (in Pocket HRMS)" value={num(k.on_roll)} tone="ok" hint="employee number found in Pocket HRMS" />
        <KpiCard label="Not in Pocket HRMS" value={num(k.not_in_pocket)} tone="warn" hint="likely contract workers: to confirm" />
        <KpiCard label="Worker-days recorded" value={num(k.worker_days)} hint={`${k.days} days with data · ${k.departments} departments`} />
        <KpiCard label="Shift hours" value={hours(k.shift_hours)} hint="as reported" />
        <KpiCard label="Extra hours" value={hours(k.extra_hours)} tone="brand" hint={`${hours(k.avg_extra_per_day)} per worker-day`} />
        <KpiCard label="Total working hours" value={hours(k.total_hours)} hint="as reported (see Data checks)" />
        <KpiCard label="Rows to check" value={num(k.flagged_rows)} tone={k.flagged_rows ? "fail" : "ok"}
          hint={k.no_id_rows ? `${k.no_id_rows} without an employee number` : "no missing numbers"} />
      </div>

      <ChartFrame title="People and extra hours per day" subtitle="Click a day to open its rows in the register"
        table={<DataTable rows={data.by_day} rowKey={(r) => r.date} pageSize={0} exportName={`workforce360-days-${data.month}`} columns={[
          { header: "Date", render: (r) => r.date },
          { header: "People", render: (r) => num(r.people), value: (r) => r.people },
          { header: "Worker-days", render: (r) => num(r.worker_days), value: (r) => r.worker_days },
          { header: "Extra hours", render: (r) => num(r.extra_hours, 2), value: (r) => r.extra_hours },
        ]} />}>
        <TrendChart label="People per day" unit="" points={data.by_day.map((d) => ({ date: d.date, value: d.people }))}
          onSelect={(date) => drill({ day: date })} />
      </ChartFrame>

      <div className="grid-2">
        <ChartFrame title="Departments" subtitle="Worker-days, split by on-roll and not in Pocket HRMS"
          table={<DataTable rows={data.by_department} rowKey={(r) => r.department} pageSize={0} exportName={`workforce360-departments-${data.month}`} columns={[
            { header: "Department", render: (r) => <>{r.department} {!r.confirmed && <Badge kind="warn">not confirmed</Badge>}</>, value: (r) => r.department },
            { header: "People", render: (r) => num(r.people), value: (r) => r.people },
            { header: "On-roll", render: (r) => num(r.on_roll), value: (r) => r.on_roll },
            { header: "Not in Pocket", render: (r) => num(r.not_in_pocket), value: (r) => r.not_in_pocket },
            { header: "Worker-days", render: (r) => num(r.worker_days), value: (r) => r.worker_days },
            { header: "Extra hours", render: (r) => num(r.extra_hours, 2), value: (r) => r.extra_hours },
          ]} />}>
          <HBarList label="Worker-days by department" limit={14}
            rows={data.by_department.map((d) => ({ label: d.department, value: d.worker_days, display: num(d.worker_days),
              sub: `${d.people} people · ${num(d.extra_hours, 1)} extra h${d.confirmed ? "" : " · name not confirmed"}` }))}
            onSelect={(r) => drill({ department: r.label })} />
        </ChartFrame>

        <ChartFrame title="Extra hours per worker-day" subtitle="How many rows fall in each band"
          table={<DataTable rows={data.extra_bands} rowKey={(r) => r.band} pageSize={0} columns={[
            { header: "Extra hours", render: (r) => r.band },
            { header: "Worker-days", render: (r) => num(r.worker_days), value: (r) => r.worker_days },
          ]} />}>
          <Columns label="Worker-days by extra hours" bars={data.extra_bands.map((b) => ({ label: b.band, value: b.worker_days }))} />
        </ChartFrame>
      </div>

      <div className="grid-2">
        <Card title="Most extra hours this month">
          <DataTable rows={data.top_extra} rowKey={(r) => r.source_id} pageSize={0} columns={[
            { header: "Person", render: (r) => r.workforce_id
              ? <Link to={`/workforce360/workers?id=${r.workforce_id}`}>{r.name}</Link> : r.name, value: (r) => r.name },
            { header: "Emp. No.", render: (r) => r.source_id },
            { header: "Department", render: (r) => r.department },
            { header: "Type", render: (r) => <EmploymentBadge value={r.employment} />, value: (r) => r.employment },
            { header: "Days", render: (r) => num(r.days), value: (r) => r.days },
            { header: "Extra hours", render: (r) => num(r.extra_hours, 2), value: (r) => r.extra_hours },
          ]} />
        </Card>
        <Card title="Shifts and designations">
          <HBarList label="Worker-days by shift" limit={8}
            rows={data.shift_patterns.map((s) => ({ label: s.shift, value: s.worker_days, display: num(s.worker_days) }))} />
          <HBarList label="Worker-days by designation" limit={8} color={SERIES[1]}
            rows={data.by_designation.map((s) => ({ label: s.designation, value: s.worker_days, display: num(s.worker_days) }))} />
          {data.remarks.length > 0 && (
            <p className="muted small">Remarks: {data.remarks.map((r) => `${r.remark} (${r.rows})`).join(" · ")}</p>
          )}
        </Card>
      </div>

      <Card title={`Business inputs still needed (${decisions.data?.length ?? data.decisions_open} open)`}>
        <p className="muted small">Each item unlocks the next part of Workforce360. Nothing that depends on an open item is
          shown as an approved figure.</p>
        {decisions.data && (
          <DataTable rows={decisions.data} rowKey={(d) => d.id} pageSize={0} columns={[
            { header: "ID", render: (d) => d.id },
            { header: "Area", render: (d) => d.area },
            { header: "What we need", render: (d) => d.need },
            { header: "What it unlocks", render: (d) => d.blocks },
            { header: "Status", render: (d) => <Badge kind="warn">{d.status}</Badge>, value: (d) => d.status },
          ]} />
        )}
      </Card>
    </>
  );
}
