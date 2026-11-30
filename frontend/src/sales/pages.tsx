import { useEffect, useMemo, useState, type FormEvent } from "react";
import { Link, useLocation, useNavigate, useSearchParams } from "react-router-dom";
import { api, apiUrl } from "../api/client";
import { useAction, useApi } from "../api/useApi";
import { useAuth } from "../auth/AuthContext";
import { useConfirm } from "../components/feedback";
import { Icon } from "../components/icons";
import { ActionMessages, Card, DataTable, ErrorNotice, Field, KpiCard, Loading, Notice, PageHeader, Toolbar } from "../components/ui";
import { formatDate, formatDateTime } from "../format";
import { StaffEditor } from "./more";
import { HistoryImportCard, RiskBadge } from "./geo";
import type { SalesDay, SalesDayMail, SalesDayRow, SalesEmailSettings, SalesJobs, SalesPerson, SalesPocketMatch, SalesReport, SalesRules, SalesStaff, SalesStaffIssues, SalesStaffRow, SalesStates, SalesStatus } from "./types";
import { STATUS_COLOR } from "./types";
import { FS_LEGEND, Person30, Strip30, Trend30, WeekdayHeat, pctColor30, type Pack30 } from "../components/insights30";
import { RoutingSuggestionsCard } from "../pages/RoutingSuggestionsCard";

interface FsPerson30 { strip: string; pct30: number | null; late30: number; absent30: number; leave30: number; worked30: number; usual_start: string | null; avg_market: number | null }
interface FsPack extends Pack30 { people: Record<string, FsPerson30>; teams: Record<string, { pct30: number | null; late30_pct: number; absent30: number; heat: (number | null)[] }> }

const pctText = (v: number | null | undefined) => (v === null || v === undefined ? "–" : `${v}%`);
const tone = (v: number | null | undefined) => (v === null || v === undefined ? "info" : v >= 90 ? "ok" : v >= 75 ? "warn" : "fail") as "ok" | "warn" | "fail" | "info";
const LEVEL_KIND = { high: "fail", medium: "warn", low: "info" } as const;

function StatusText({ s, label }: { s: SalesStatus; label: string }) {
  return <strong style={{ color: STATUS_COLOR[s] }}>{label}</strong>;
}

function Flags({ p }: { p: SalesPerson }) {
  return (
    <span className="sales-flags">
      {p.flags.map((f) => <span key={f.code} className={`badge badge-${LEVEL_KIND[f.level]}`} title={f.why}>{f.label}</span>)}
    </span>
  );
}

// ---------------------------------------------------------------- Overview
export function SalesOverview() {
  const days = useApi<SalesDayRow[]>("/v1/sales/days");
  const staff = useApi<SalesStaff>("/v1/sales/staff");
  const month = useApi<SalesReport>("/v1/sales/reports/attendance");
  const jobs = useApi<SalesJobs>("/v1/sales/jobs");
  const latest = days.data?.[0];
  const lastRun = jobs.data?.runs[0];
  const repeaters = (month.data?.people ?? []).filter((p) => p.repeat.length).slice(0, 8);
  return (
    <>
      <PageHeader title="Field Sales attendance" subtitle="Daily attendance of the field sales teams from Bizom, with the warning signs managers should check."
        actions={<Link className="btn btn-primary btn-auto" to="/sales/upload"><Icon name="upload" className="btn-icon" /> Upload a day</Link>} />
      {days.error && <ErrorNotice error={days.error} />}
      {staff.data && staff.data.summary.total === 0 && (
        <Notice kind="warn">The field sales staff list is empty. <Link to="/sales/staff">Import HR's staff list</Link> first: it decides who is
          expected to mark attendance and who receives the emails.</Notice>
      )}
      {days.loading ? <Loading /> : !latest ? (
        <Card title="No day uploaded yet">
          <p>Upload yesterday's Bizom <b>Attendance report</b> (CSV). The <b>Attendance &amp; EOD</b> and <b>Call Variance</b> reports are optional
            and add the day-end and outlet-visit checks.</p>
          <Link className="btn btn-primary btn-auto" to="/sales/upload">Upload a day</Link>
        </Card>
      ) : (
        <>
          <div className="kpi-grid">
            <KpiCard label={`Attendance on ${formatDate(latest.report_date)}`} value={pctText(latest.attendance_pct)} tone={tone(latest.attendance_pct)} hint={`${latest.people} people`} />
            <KpiCard label="Absent (did not mark)" value={latest.absent} tone="fail" />
            <KpiCard label="Late" value={latest.late} tone="warn" />
            <KpiCard label="Needs checking" value={latest.flagged} tone="brand" hint={<Link to={`/sales/day?date=${latest.report_date}`}>See who and why</Link>} />
          </div>
          <div className="grid-2">
            <Card title={month.data ? `Last 30 days · ${formatDate(month.data.from)} – ${formatDate(month.data.to)}` : "Last 30 days"}
              actions={<Link className="btn btn-ghost btn-small" to="/sales/report">Full report</Link>}>
              {!month.data ? <Loading lines={2} /> : (
                <>
                  <p>Attendance <strong>{pctText(month.data.totals.attendance_pct)}</strong> over {month.data.days_uploaded} uploaded day{month.data.days_uploaded === 1 ? "" : "s"} ·
                    {" "}{month.data.totals.absent} absent days · {month.data.totals.late} late days.</p>
                  {repeaters.length === 0 ? <p className="muted">Nobody has the same warning sign on {month.data.repeat_days}+ days.</p> : (
                    <>
                      <p className="muted small">Same warning sign on {month.data.repeat_days}+ days — worth a conversation:</p>
                      <ul className="plain-list">{repeaters.map((p) => (
                        <li key={p.code}><Link to={`/sales/employee?code=${p.code}&start=${month.data!.from}&end=${month.data!.to}`}><strong>{p.name}</strong></Link>
                          {" "}<span className="muted small">{p.team_head}</span> — <span className="small">{p.repeat.join(", ")}</span></li>))}</ul>
                    </>
                  )}
                </>
              )}
            </Card>
            <Card title="Automation" actions={<Link className="btn btn-ghost btn-small" to="/sales/automation">Open</Link>}>
              {!jobs.data ? <Loading lines={2} /> : (
                <>
                  <p>{lastRun ? <>Last run: <strong>{lastRun.job === "DAILY" ? "Daily" : "Month-end"} {lastRun.target}</strong> — {" "}
                    <span className={`badge badge-${lastRun.status === "SUCCESS" ? "ok" : lastRun.status === "FAILED" ? "fail" : "warn"}`}>{lastRun.status}</span>
                    {" "}<span className="muted small">{formatDateTime(lastRun.started_at)}</span></> : <span className="muted">No automatic run yet.</span>}</p>
                  <p className="muted small">{jobs.data.waiting.length ? `${jobs.data.waiting.length} file(s) waiting in the inbox.` : "Inbox empty."} Emails are in {jobs.data.mode === "test" ? "test mode (saved, not sent)" : "live mode"}{jobs.data.auto_send ? ", sent automatically." : ", sent after Approve."}</p>
                </>
              )}
            </Card>
          </div>
          <Card title="Uploaded days">
            <DataTable rows={days.data ?? []} rowKey={(d) => d.report_date} exportName="field_sales_days" columns={[
              { header: "Date", render: (d) => <Link to={`/sales/day?date=${d.report_date}`}>{formatDate(d.report_date)}</Link>, value: (d) => d.report_date },
              { header: "People", render: (d) => d.people },
              { header: "Attendance", render: (d) => pctText(d.attendance_pct), value: (d) => d.attendance_pct },
              { header: "Absent", render: (d) => d.absent },
              { header: "Late", render: (d) => d.late },
              { header: "Needs checking", render: (d) => d.flagged },
              { header: "Reports", render: (d) => ["Attendance", d.files?.eod && "EOD", d.files?.calls && "Calls"].filter(Boolean).join(" + ") },
              { header: "Uploaded", render: (d) => `${formatDateTime(d.uploaded_at)} · ${d.uploaded_by}`, value: (d) => d.uploaded_at },
            ]} />
          </Card>
        </>
      )}
    </>
  );
}

// ---------------------------------------------------------------- Upload
const SALES_BOXES = [
  { kind: "ATTENDANCE", id: "20447", title: "Attendance report", required: true, what: "Status, attendance time, time in market, KM." },
  { kind: "EOD", id: "4218", title: "Attendance & EOD report", required: true, what: "Day-end checks and the attendance / day-end locations." },
  { kind: "CALLS", id: "6472", title: "Call Variance report", required: true, what: "Outlet-visit checks and the day map. Export the whole team, not one person." },
] as const;

interface UploadCheck {
  files: { file: string; report_id: string | null; report: string | null; date: string | null; rows: number; people: number; problems: string[] }[];
  missing_reports: string[]; complete: boolean; problems: string[];
  already_uploaded: { complete: boolean; uploaded_by: string; uploaded_at: string } | null;
}

/** Result of "Check files": what each file is, before anything is saved (no personal data is shown). */
export function UploadCheckResult({ check }: { check: UploadCheck }) {
  const ok = check.complete;
  return (
    <div className="upload-check">
      <Notice kind={ok ? "ok" : "warn"}>
        {ok ? "All three reports are for the same day and readable." : "Not ready yet:"}
        {check.missing_reports.length > 0 && <> missing report {check.missing_reports.join(", ")} (the day would be saved as incomplete, no emails).</>}
        {check.problems.map((p) => <> {p}</>)}
        {check.already_uploaded && <> This day is already uploaded ({check.already_uploaded.complete ? "complete - tick Replace to recount it" : "incomplete - processing completes it"}).</>}
      </Notice>
      <DataTable rows={check.files} rowKey={(f) => f.file} pageSize={0} columns={[
        { header: "File", render: (f) => f.file }, { header: "Report", render: (f) => (f.report_id ? `${f.report_id} · ${f.report}` : "—") },
        { header: "Date", render: (f) => (f.date ? formatDate(f.date) : "—") }, { header: "Rows", render: (f) => f.rows },
        { header: "People", render: (f) => f.people },
        { header: "Check", render: (f) => (f.problems.length ? <span className="badge badge-fail">{f.problems.join(" ")}</span> : <span className="badge badge-ok">OK</span>) },
      ]} />
    </div>
  );
}

export function SalesUpload() {
  const [picked, setPicked] = useState<Record<string, File | null>>({ ATTENDANCE: null, EOD: null, CALLS: null });
  const [replace, setReplace] = useState(false);
  const { busy, error, message, run } = useAction();
  const navigate = useNavigate();
  const files = SALES_BOXES.filter((b) => picked[b.kind]);
  const [drag, setDrag] = useState<string | null>(null);
  const ret = useApi<{ keep_months: number }>("/v1/sales/retention");
  const [check, setCheck] = useState<UploadCheck | null>(null);
  const checker = useAction();
  useEffect(() => setCheck(null), [picked]);
  async function checkFiles() {
    const form = new FormData();
    files.forEach((b) => form.append("files", picked[b.kind] as File));
    setCheck(await checker.run(() => api.upload<UploadCheck>("/v1/sales/upload/check", form)) ?? null);
  }
  async function submit(e: FormEvent) {
    e.preventDefault();
    const form = new FormData();
    files.forEach((b) => { form.append("files", picked[b.kind] as File); form.append("expect", b.kind); });
    form.append("replace", String(replace));
    const day = await run(() => api.upload<SalesDay>("/v1/sales/upload", form),
      (d) => d.summary.complete === false
        ? `${formatDate(d.report_date)} saved as incomplete: report(s) ${(d.summary.missing_reports ?? []).join(", ")} missing, so no emails are prepared. Upload the day again with all three reports to complete it.`
        : `${formatDate(d.report_date)} processed: ${d.people} people, ${d.summary.people_flagged} need checking.`);
    if (day) navigate(`/sales/day?date=${day.report_date}`);
  }
  return (
    <>
      <PageHeader title="Upload a Bizom day" subtitle="Yesterday's three Bizom reports of the same day – one file in each box. A file put in the wrong box is refused." />
      {files.length > 0 && files.length < SALES_BOXES.length && (
        <Notice kind="warn">Missing {SALES_BOXES.filter((b) => !picked[b.kind]).map((b) => b.id).join(", ")}: the day will be saved as incomplete and no emails are prepared until all three reports are uploaded.</Notice>
      )}
      <Card>
        <form onSubmit={submit} className="sales-upload">
          <div className="fs-boxes">
            {SALES_BOXES.map((b) => {
              const f = picked[b.kind];
              return (
                <label key={b.kind} className={`fs-box${f ? " on" : ""}${drag === b.kind ? " drag" : ""}`}
                  onDragOver={(e) => { e.preventDefault(); setDrag(b.kind); }} onDragLeave={() => setDrag(null)}
                  onDrop={(e) => { e.preventDefault(); setDrag(null); const file = e.dataTransfer.files?.[0]; if (file) setPicked((p) => ({ ...p, [b.kind]: file })); }}>
                  <span className="fs-head"><span className="fs-id">{b.id}</span><strong>{b.title}</strong></span>
                  <span className="muted small">{b.what}</span>
                  <input className="fs-input" type="file" accept=".csv,.xlsx" aria-label={`${b.id} ${b.title}`}
                    onChange={(e) => setPicked((p) => ({ ...p, [b.kind]: e.target.files?.[0] ?? null }))} />
                  <span className="fs-pick">
                    <span className="btn btn-ghost btn-small" aria-hidden="true">{f ? "Change file" : "Choose or drop file"}</span>
                    {f ? <span className="fs-file">✓ {f.name}</span> : <span className="muted small">.csv or .xlsx · required</span>}
                  </span>
                </label>
              );
            })}
          </div>
          <label className="check"><input type="checkbox" checked={replace} onChange={(e) => setReplace(e.target.checked)} /> Replace a complete day that is already uploaded (an incomplete day is completed without this)</label>
          <p className="muted">Locations and photo links are kept for {ret.data ? `${ret.data.keep_months} months` : "the period set in Sales settings"} for
            the location checks, then deleted. Phone numbers are never stored.</p>
          {check && <UploadCheckResult check={check} />}
          <ActionMessages error={error ?? checker.error} message={message} />
          <div className="toolbar">
            <button type="button" className="btn btn-ghost btn-auto" disabled={checker.busy || files.length === 0} onClick={() => void checkFiles()}>
              {checker.busy ? "Checking…" : "Check files"}</button>
            <button type="submit" className="btn btn-primary btn-auto" disabled={busy || !picked.ATTENDANCE}>{busy ? "Processing…" : "Process the day"}</button>
          </div>
        </form>
      </Card>
      <HistoryImportCard />
    </>
  );
}

// ---------------------------------------------------------------- Day insights
function useDayParam(days: SalesDayRow[] | null) {
  const [params, setParams] = useSearchParams();
  const date = params.get("date") ?? days?.[0]?.report_date ?? null;
  return [date, (d: string) => setParams({ date: d })] as const;
}

function DayPicker({ days, date, onChange }: { days: SalesDayRow[]; date: string | null; onChange: (d: string) => void }) {
  return (
    <label className="field inline"><span className="field-label">Day</span>
      <select value={date ?? ""} onChange={(e) => onChange(e.target.value)}>
        {days.map((d) => <option key={d.report_date} value={d.report_date}>{formatDate(d.report_date)}</option>)}
      </select>
    </label>
  );
}

const POCKET_REASON: Record<string, string> = {
  NOT_IN_POCKET: "Not in Pocket HRMS", INACTIVE_IN_POCKET: "Not active in Pocket HRMS",
  NOT_SALES_CATEGORY: "Not in the Sales category", NAME_DIFFERS: "Name differs",
};

/** Bizom people that do not match the Pocket HRMS employee master (phase P5). Nobody is dropped; data-quality items, not fraud. */
export function PocketMatchCard({ date, pm }: { date: string; pm: SalesPocketMatch | undefined }) {
  const { hash } = useLocation();
  useEffect(() => {
    if (hash === "#pocket") document.getElementById("pocket")?.scrollIntoView?.({ block: "start" });
  }, [hash, pm]);
  const body = !pm
    ? <p className="muted">This day was uploaded before Pocket HRMS matching existed. Upload it again to check.</p>
    : !pm.available
      ? <p className="muted">{pm.note ?? "Pocket HRMS is not synchronised yet - matching skipped."}</p>
      : (
        <>
          <p className="muted small">{pm.matched ?? 0} matched · {pm.unmatched ?? 0} not matched. Matching uses the employee code only and does not
            change the day's counts or emails. These are data-quality items for HR to correct in Pocket HRMS or Bizom.</p>
          {pm.exceptions.length === 0 ? <p className="muted">Every person of the day matches Pocket HRMS.</p> : (
            <DataTable rows={pm.exceptions} rowKey={(e) => `${e.code}|${e.reason}`} pageSize={10} columns={[
              { header: "Code", render: (e) => e.code, value: (e) => e.code },
              { header: "Reason", render: (e) => <span className={`badge badge-${e.reason === "NAME_DIFFERS" ? "info" : "warn"}`}>{POCKET_REASON[e.reason] ?? e.reason}</span>, value: (e) => e.reason },
              { header: "Name in Bizom", render: (e) => e.bizom_name },
              { header: "Name in Pocket HRMS", render: (e) => e.pocket_name ?? "—" },
              { header: "Status", render: (e) => e.pocket_status ?? "—" },
              { header: "Category", render: (e) => e.pocket_category ?? "—" },
            ]} />
          )}
        </>
      );
  return (
    <div id="pocket">
      <Card title="Pocket HRMS match" actions={pm?.available && pm.exceptions.length > 0
        ? <a className="btn btn-ghost btn-small" href={apiUrl(`/v1/sales/days/${date}/pocket-exceptions?format=csv`)}>CSV</a> : undefined}>
        {body}
      </Card>
    </div>
  );
}

export function SalesDayPage() {
  const days = useApi<SalesDayRow[]>("/v1/sales/days");
  const [date, setDate] = useDayParam(days.data);
  const day = useApi<SalesDay>(date ? `/v1/sales/days/${date}` : null);
  const pack = useApi<FsPack>(date ? `/v1/sales/days/${date}/pack` : null);
  const pk = pack.data;
  const [filter, setFilter] = useState<string>("flagged");
  const [open, setOpen] = useState<string | null>(null);
  const [person, setPerson] = useState<string | null>(null);
  const rows = useMemo(() => {
    const all = day.data?.rows ?? [];
    if (filter === "all") return all;
    if (filter.startsWith("m:")) return all.filter((p) => (p.manager || "No team head") === filter.slice(2));
    if (filter === "flagged") return all.filter((p) => p.flags.length);
    if (filter.startsWith("w:")) return all.filter((p) => p.flags.some((f) => f.code === filter.slice(2)));
    return all.filter((p) => p.status === filter);
  }, [day.data, filter]);
  if (days.loading) return <Loading />;
  if (!days.data?.length) return <><PageHeader title="Day insights" /><Notice>No Bizom day uploaded yet. <Link to="/sales/upload">Upload a day</Link>.</Notice></>;
  const s = day.data?.summary;
  return (
    <>
      <PageHeader title="Day insights" subtitle={s ? `${formatDate(s.date)} · ${s.people} people` : undefined}
        actions={<Toolbar>
          <DayPicker days={days.data} date={date} onChange={setDate} />
          {date && <a className="btn btn-ghost btn-small" href={apiUrl(`/v1/sales/days/${date}/excel`)}>Excel</a>}
          {date && <a className="btn btn-ghost btn-small" href={apiUrl(`/v1/sales/days/${date}/dashboard`)}>Dashboard</a>}
        </Toolbar>} />
      {day.error && <ErrorNotice error={day.error} />}
      {day.loading || !s || !day.data ? <Loading /> : (
        <>
          <div className="kpi-grid">
            <KpiCard label="Attendance" value={pctText(s.attendance_pct)} tone={tone(s.attendance_pct)} hint={`${s.counts.PRESENT} present · ${s.counts.HALF_DAY} half day`} />
            <KpiCard label="Absent" value={s.counts.ABSENT} tone="fail" hint={`${s.not_marked} did not mark`} />
            <KpiCard label="Late" value={s.counts.LATE} tone="warn" hint="after 10:30 AM" />
            <KpiCard label="Leave · week off" value={`${s.counts.LEAVE} · ${s.counts.WEEK_OFF}`} />
            <KpiCard label="Needs checking" value={s.people_flagged} tone="brand" hint={`${s.people_high} serious`} />
            {day.data.geo_summary && <KpiCard label="Location signs" value={day.data.geo_summary.people} tone={day.data.geo_summary.people ? "warn" : "ok"}
              hint={<Link to={`/sales/cases?start=${date}&end=${date}`}>Needs checking list</Link>} />}
          </div>
          {s.complete === false && (
            <Notice kind="fail">
              Incomplete day: Bizom report(s) {(s.missing_reports ?? []).join(", ")} missing. The day is counted, but no emails are prepared until
              all three reports are uploaded. <Link to="/sales/upload">Upload the day again</Link>.
            </Notice>
          )}
          {(s.data.not_in_staff_list.length > 0 || !s.files.eod || !s.files.calls) && (
            <Notice kind="warn">
              {s.data.not_in_staff_list.length > 0 && <>{s.data.not_in_staff_list.length} {s.data.not_in_staff_list.length === 1 ? "person" : "people"} marked attendance but {s.data.not_in_staff_list.length === 1 ? "is" : "are"} not on the staff list (in the HR email). </>}
              {!s.files.eod && <>No EOD report: day-end checks skipped. </>}
              {!s.files.calls && <>No Call Variance report: outlet-visit checks skipped.</>}
            </Notice>
          )}
          {date && <PocketMatchCard date={date} pm={s.pocket_match} />}
          <div className="grid-2">
            <Card title="Warning signs — for checking, not proof">
              {day.data.warnings.length === 0 ? <p className="muted">Nothing to check on this day.</p> : (
                <ul className="sales-warn">
                  {day.data.warnings.map((w) => (
                    <li key={w.code}><button type="button" className={filter === `w:${w.code}` ? "on" : ""} onClick={() => setFilter(`w:${w.code}`)} title={w.why}>
                      <i className={`lv-${w.level}`} /> <span>{w.label}</span> <b>{w.n}</b></button></li>
                  ))}
                </ul>
              )}
              <p className="muted small">Supervisors (ASE / ASM / TSM / RSM…) are not checked for market activity.</p>
            </Card>
            <Card title="Teams — lowest attendance first">
              <DataTable rows={day.data.teams} rowKey={(t) => `${t.hod}|${t.zonal}`} pageSize={8} columns={[
                { header: "Zonal head", render: (t) => t.zonal }, { header: "HOD", render: (t) => t.hod },
                { header: "People", render: (t) => t.people }, { header: "Attendance", render: (t) => pctText(t.pct), value: (t) => t.pct },
                { header: "Absent", render: (t) => t.absent }, { header: "To check", render: (t) => t.flagged },
              ]} />
            </Card>
          </div>
          {pk && pk.trend.length > 1 && (
            <div className="grid-2">
              <Card title={`Last ${pk.trend.length} Bizom days`}>
                <Trend30 trend={pk.trend} title="Attendance % on working days, absent people per day" />
              </Card>
              <Card title="Team heads — last 30 days, lowest first">
                <WeekdayHeat weekdays={pk.weekdays} extraHeader="30 days"
                  note="Weekday cells: attendance % over the last 12 weeks (working days). Click a team head to list their people below."
                  rows={[{ name: "Everyone", heat: pk.heat_all, extra: "" },
                    ...Object.entries(pk.teams).sort((a, b) => (a[1].pct30 ?? 999) - (b[1].pct30 ?? 999)).map(([name, tm]) => ({
                      name, heat: tm.heat,
                      extra: <span title={`${tm.absent30} absent days · ${tm.late30_pct}% late`}><span className="bar30"><i style={{ width: `${tm.pct30 ?? 0}%`, background: pctColor30(tm.pct30) }} /></span>{tm.pct30 ?? "–"}%</span>,
                      onClick: () => setFilter(`m:${name}`) }))]} />
              </Card>
            </div>
          )}
          <Card title="People">
            {filter.startsWith("m:") && <p className="muted small">Showing {filter.slice(2)}'s people · <button type="button" className="link-btn" onClick={() => setFilter("all")}>show everyone</button></p>}
            <div className="chips-row">
              {[["flagged", "Needs checking"], ["all", "Everyone"], ["ABSENT", "Absent"], ["LATE", "Late"], ["HALF_DAY", "Half day"], ["LEAVE", "Leave"], ["WEEK_OFF", "Week off"], ["PRESENT", "Present"]]
                .map(([k, l]) => <button type="button" key={k} className={`chip-btn${filter === k ? " on" : ""}`} onClick={() => setFilter(k)}>{l}</button>)}
            </div>
            <DataTable rows={rows} rowKey={(p) => p.code} search exportName={`field_sales_${date}`} columns={[
              { header: "Employee", render: (p) => <button type="button" className="link-btn" onClick={() => setOpen(open === p.code ? null : p.code)}>
                  <strong>{p.name}</strong> <span className="muted">{p.code}</span>{open === p.code && p.evidence && <span className="sales-evidence">{p.evidence}</span>}</button>,
                value: (p) => `${p.name} ${p.code}` },
              { header: "Role", render: (p) => p.designation },
              { header: "Manager", render: (p) => p.manager },
              { header: "Status", render: (p) => <><StatusText s={p.status} label={p.status_label} />{p.leave && <div className="muted small">{p.leave}</div>}{p.not_marked && <div className="muted small">did not mark</div>}</>, value: (p) => p.status_label },
              { header: "Marked", render: (p) => p.att },
              ...(pk ? [{ header: "Last 30 days", value: (p: (typeof rows)[number]) => pk.people[p.code]?.pct30 ?? -1, render: (p: (typeof rows)[number]) => {
                const h = pk.people[p.code];
                return h ? <button type="button" className="link-btn" onClick={() => setPerson(p.code)} title="Open this person's last 30 days">
                  <Strip30 strip={h.strip} pack={pk} legend={FS_LEGEND} mini /> <b style={{ color: pctColor30(h.pct30) }}>{h.pct30 === null ? "–" : `${h.pct30}%`}</b></button> : "";
              } }] : []),
              { header: "Activity", render: (p) => (p.first ? `${p.first} – ${p.last}` : "") },
              { header: "In market", render: (p) => p.market, value: (p) => p.market_min },
              { header: "KM", render: (p) => p.km ?? "", value: (p) => p.km },
              { header: "Day end", render: (p) => p.eod },
              { header: "Warning signs", render: (p) => <Flags p={p} />, value: (p) => p.flags.map((f) => f.label).join("; ") },
              { header: "Risk", render: (p) => (day.data?.risk?.[p.code] ? <RiskBadge risk={day.data.risk[p.code]} /> : null), value: (p) => day.data?.risk?.[p.code] ?? 0 },
              { header: "Location", render: (p) => <span className="sales-flags">{(day.data?.geo?.[p.code] ?? []).map((l) => <span key={l} className="badge badge-warn">{l}</span>)}</span>,
                value: (p) => (day.data?.geo?.[p.code] ?? []).join("; ") },
              { header: "", sortable: false, render: (p) => (["PRESENT", "LATE", "HALF_DAY"].includes(p.status)
                ? <Link className="btn btn-ghost btn-small" to={`/sales/map?date=${date}&code=${p.code}`}>Map</Link> : null) },
            ]} />
          </Card>
          {person && pk?.people[person] && (() => {
            const h = pk.people[person], p = day.data?.rows.find((x) => x.code === person);
            return (
              <Person30 title={p?.name ?? person} subtitle={`${person}${p ? ` · ${p.designation} · team head ${p.manager || "–"}` : ""}`}
                strip={h.strip} pack={pk} legend={FS_LEGEND} onClose={() => setPerson(null)}
                facts={[["Attendance", h.pct30 === null ? "–" : `${h.pct30}%`], ["Late days", h.late30], ["Absent days", h.absent30], ["Leave days", h.leave30],
                  ["Days worked", h.worked30], ["Usual start", h.usual_start ?? ""], ["Avg time in market", h.avg_market === null ? "" : `${Math.floor(h.avg_market / 60)}:${String(h.avg_market % 60).padStart(2, "0")} h`],
                  ["This day", p?.status_label ?? ""]]}>
                {p && p.flags.length > 0 && <p className="small" style={{ marginTop: ".8rem" }}><b>Signs this day:</b> {p.flags.map((f) => f.label).join("; ")}</p>}
                <p style={{ marginTop: ".8rem" }}><Link className="btn btn-ghost btn-small" to={`/sales/employee?code=${encodeURIComponent(person)}`}>Full history</Link></p>
              </Person30>
            );
          })()}
        </>
      )}
    </>
  );
}

// ---------------------------------------------------------------- Approve emails
/** Same plain-English email statuses as Module 1 (Approve emails). */
const SALES_MAIL_STATUS: Record<string, string> = {
  PENDING: "Waiting for approval", HELD: "Held", SAVED: "Saved (test mode)", SENT: "Sent", TEST_SENT: "Sent to testers", FAILED: "Failed",
  DUPLICATE: "Already sent", SUPERSEDED: "Replaced",
};

export function SalesMailPage() {
  const days = useApi<SalesDayRow[]>("/v1/sales/days");
  const [date, setDate] = useDayParam(days.data);
  const mail = useApi<SalesDayMail>(date ? `/v1/sales/days/${date}/mail` : null);
  const [preview, setPreview] = useState<number | null>(null);
  const { busy, error, message, run } = useAction();
  const ask = useConfirm();
  const { hasPermission } = useAuth();
  const canSend = hasPermission("UPLOAD_AND_SEND");
  const sendable = mail.data?.items.filter((i) => i.sendable) ?? [];
  useEffect(() => { setPreview(null); }, [date]);
  async function approveAll() {
    if (!date || !mail.data) return;
    const live = mail.data.mode === "live";
    if (!(await ask({ title: live ? "Send the emails?" : "Approve the emails?", confirmLabel: live ? "Send" : "Approve",
      message: live ? `${sendable.length} emails will be sent to the managers for ${formatDate(date)}.`
        : `Test mode: the ${sendable.length} emails are saved to the outbox, nothing is sent.`, danger: live }))) return;
    await run(() => api.post(`/v1/sales/days/${date}/mail/approve`, {}), live ? "Emails sent." : "Saved to the outbox (test mode).");
    mail.reload();
  }
  async function resend(id: number, name: string) {
    if (!(await ask({ title: "Send again?", message: `Send the email for ${name} again?`, confirmLabel: "Send again" }))) return;
    await run(() => api.post(`/v1/sales/mail/${id}/resend`), "Sent again.");
    mail.reload();
  }
  if (days.loading) return <Loading />;
  if (!days.data?.length) return <><PageHeader title="Approve emails" /><Notice>No Bizom day uploaded yet.</Notice></>;
  return (
    <>
      <PageHeader title="Approve emails" subtitle="One email per manager / zonal head / HOD, plus the Director and HR."
        actions={<Toolbar>
          <DayPicker days={days.data} date={date} onChange={setDate} />
          {canSend && <button type="button" className="btn btn-primary btn-auto" disabled={busy || sendable.length === 0} onClick={() => void approveAll()}>
            {mail.data?.mode === "live" ? "Approve & send" : "Approve (test)"} ({sendable.length})</button>}
        </Toolbar>} />
      {mail.data?.mode === "test" && <Notice kind="info">Field Sales email is in <b>test mode</b>: approved emails are saved to the outbox, not sent. Switch to live in Settings when approved.</Notice>}
      <ActionMessages error={error} message={message} />
      {mail.loading || !mail.data ? <Loading /> : (
        <div className={preview ? "grid-2 mail-split" : ""}>
          <Card>
            <DataTable rows={mail.data.items} rowKey={(i) => String(i.id)} search exportName={`field_sales_emails_${date}`} columns={[
              { header: "Recipient", render: (i) => <><strong>{i.name}</strong><div className="muted small">{i.role}</div></> , value: (i) => i.name },
              { header: "To", render: (i) => <span className="wrap-any">{i.to || "—"}</span> },
              { header: "People", render: (i) => i.counts.people ?? "" },
              { header: "Absent", render: (i) => i.counts.absent ?? "" },
              { header: "To check", render: (i) => i.counts.flagged ?? "" },
              { header: "Status", render: (i) => <><span className={`badge badge-${i.status === "FAILED" ? "fail" : i.status === "HELD" ? "warn" : ["SENT", "SAVED", "TEST_SENT"].includes(i.status) ? "ok" : "info"}`}>{SALES_MAIL_STATUS[i.status] ?? i.status}</span>
                {i.note && <div className="muted small">{i.note}</div>}</>, value: (i) => i.status },
              { header: "", sortable: false, render: (i) => <span className="row-actions">
                <button type="button" className="btn btn-ghost btn-small" onClick={() => setPreview(preview === i.id ? null : i.id)}>Preview</button>
                {canSend && ["SENT", "SAVED", "TEST_SENT", "DUPLICATE"].includes(i.status) && <button type="button" className="btn btn-ghost btn-small" onClick={() => void resend(i.id, i.name)}>Resend</button>}
              </span> },
            ]} />
          </Card>
          {preview && (
            <Card title="Preview" actions={<Toolbar>
              <a className="btn btn-ghost btn-small" href={apiUrl(`/v1/sales/mail/${preview}/attachment/excel`)}>Excel</a>
              <a className="btn btn-ghost btn-small" href={apiUrl(`/v1/sales/mail/${preview}/attachment/dashboard`)}>Dashboard</a>
              <button type="button" className="btn btn-ghost btn-small" onClick={() => setPreview(null)}>Close</button></Toolbar>}>
              <iframe className="email-frame" sandbox="" title="Email preview" src={apiUrl(`/v1/sales/mail/${preview}/preview`)} />
            </Card>
          )}
        </div>
      )}
    </>
  );
}

// ---------------------------------------------------------------- Staff list
function HolidayStatesCard() {
  const d = useApi<SalesStates>("/v1/sales/staff/states");
  const { busy, error, message, run } = useAction();
  const { hasPermission } = useAuth();
  const can = hasPermission("MANAGE_EMPLOYEES");
  const [show, setShow] = useState<"todo" | "all">("todo");
  if (!d.data) return null;
  const s = d.data.summary;
  async function acceptSure() {
    await run(() => api.post<{ accepted: number; field_sales: { days_changed: number } }>("/v1/sales/staff/states/accept", {}),
      (r) => `Accepted ${r.accepted} suggestion(s); ${r.field_sales.days_changed} day(s) recounted.`);
    d.reload();
  }
  async function setState(code: string, state: string) {
    await run(() => api.put(`/v1/sales/staff/${code}/state`, { state: state || null }), state ? `${code}: ${state}.` : `${code}: state removed.`);
    d.reload();
  }
  const rows = d.data.people.filter((p) => show === "all" || !p.state || (p.suggestion && !p.agrees));
  return (
    <Card title="Holiday state (which page of HR's holiday list applies)" actions={<Toolbar>
      <select aria-label="Show" value={show} onChange={(e) => setShow(e.target.value as "todo" | "all")}><option value="todo">To decide</option><option value="all">Everyone</option></select>
      {can && s.sure > 0 && <button type="button" className="btn btn-primary btn-small" disabled={busy} onClick={() => void acceptSure()}>Accept {s.sure} sure suggestion(s)</button>}
    </Toolbar>}>
      <p className="muted small">Suggested from where each person usually marks attendance (nearest known town). "Sure" only when no town of a
        different holiday list is close; people near a border, far from any town or without GPS are for HR to choose. Only a confirmed state is used.</p>
      <ActionMessages error={error} message={message} />
      <div className="kpi-grid">
        <KpiCard label="Confirmed" value={s.confirmed} hint={`of ${s.people}`} tone={s.confirmed === s.people ? "ok" : "info"} />
        <KpiCard label="Sure suggestions" value={s.sure} hint="one click to accept" />
        <KpiCard label="HR to choose" value={s.unsure + s.no_gps} hint={`${s.unsure} near a border · ${s.no_gps} no GPS`} tone={s.unsure + s.no_gps ? "warn" : "ok"} />
        {s.disagree > 0 && <KpiCard label="GPS disagrees" value={s.disagree} hint="confirmed state differs from where they work" tone="warn" />}
      </div>
      <DataTable rows={rows} rowKey={(r) => r.code} search exportName="field_sales_holiday_states" empty="Nothing to decide." columns={[
        { header: "Employee", render: (r) => <><strong>{r.name}</strong> <span className="muted">{r.code}</span><div className="muted small">{r.manager}</div></>, value: (r) => r.name },
        { header: "Suggested", render: (r) => r.suggestion ? <><span className={`badge badge-${r.suggestion.sure ? "ok" : "warn"}`}>{r.suggestion.state}</span>
          <div className="muted small">{r.suggestion.why}</div></> : <span className="muted">No GPS</span>, value: (r) => r.suggestion?.state ?? "" },
        { header: "Holiday state", render: (r) => can ? (
          <select aria-label={`Holiday state of ${r.name}`} value={r.state ?? ""} disabled={busy} onChange={(e) => void setState(r.code, e.target.value)}>
            <option value="">– not set –</option>{d.data!.states.map((x) => <option key={x}>{x}</option>)}</select>)
          : (r.state ?? "–"), value: (r) => r.state ?? "" },
        { header: "Set by", render: (r) => <span className="small">{r.state_by ?? ""}{r.state && r.suggestion && !r.agrees && <div className="badge badge-warn">GPS says {r.suggestion.state}</div>}</span> },
      ]} />
    </Card>
  );
}

function StaffIssuesCard() {
  const d = useApi<SalesStaffIssues>("/v1/sales/staff/issues").data;
  if (!d || (!d.possibly_left.length && !d.never_in_bizom.length && !d.doj_wrong.length)) return null;
  const rows = [...d.possibly_left.map((x) => ({ ...x, problem: "Possibly left" })), ...d.never_in_bizom.map((x) => ({ ...x, problem: "Never marks attendance in Bizom" })),
    ...d.doj_wrong.map((x) => ({ ...x, problem: "Joining date looks wrong" }))];
  return (
    <Card title={`Staff list to fix (${rows.length})`}>
      <p className="muted small">From the uploaded days up to {d.upto ? formatDate(d.upto) : "–"}. People who never mark attendance in Bizom are not counted absent;
        the others are counted absent until the list is fixed (mark them Left, or correct the date of joining).</p>
      <DataTable rows={rows} rowKey={(r) => `${r.problem}-${r.code}`} search exportName="field_sales_staff_to_fix" columns={[
        { header: "Problem", render: (r) => <span className={`badge badge-${r.problem === "Possibly left" ? "warn" : "info"}`}>{r.problem}</span>, value: (r) => r.problem },
        { header: "Employee", render: (r) => <><strong>{r.name}</strong> <span className="muted">{r.code}</span></>, value: (r) => r.name },
        { header: "Team head", render: (r) => r.manager }, { header: "HOD", render: (r) => r.hod },
        { header: "Proof", render: (r) => <span className="small">{r.proof}</span>, value: (r) => r.proof },
      ]} />
    </Card>
  );
}

export function SalesStaffPage() {
  const data = useApi<SalesStaff>("/v1/sales/staff");
  const { busy, error, message, run } = useAction();
  const { hasPermission } = useAuth();
  const canEdit = hasPermission("MANAGE_EMPLOYEES");
  const [editing, setEditing] = useState<SalesStaffRow | "new" | null>(null);
  const ask = useConfirm();
  async function setLeft(e: SalesStaffRow) {
    if (!(await ask({ title: "Mark as left?", message: `${e.name} (${e.code}) will no longer be expected to mark attendance. History is kept.`, confirmLabel: "Mark left" }))) return;
    await run(() => api.post(`/v1/sales/staff/${e.code}/left`, {}), `${e.name} marked as left.`);
    data.reload();
  }
  async function restore(e: SalesStaffRow) {
    await run(() => api.post(`/v1/sales/staff/${e.code}/restore`), `${e.name} is active again.`);
    data.reload();
  }
  async function importFile(f: File | undefined) {
    if (!f) return;
    type Res = { added: number; updated: number; unchanged: number; problem_count: number; joiners: string[]; manager_changes: string[];
      manager_change_count: number; not_in_file: string[]; not_in_file_count: number; problems: string[] };
    const check = new FormData();
    check.append("file", f);
    check.append("preview", "true");
    let p: Res;
    try { p = await api.upload<Res>("/v1/sales/staff/import", check); } catch (e) { await run(() => Promise.reject(e), ""); return; }
    const list = (xs: string[], n: number) => (xs.length ? <ul className="small" style={{ maxHeight: 140, overflow: "auto", margin: "4px 0 8px" }}>{xs.slice(0, 60).map((x) => <li key={x}>{x}</li>)}{n > 60 && <li>… and {n - 60} more</li>}</ul> : null);
    const ok = await ask({ title: "Apply this staff list?", confirmLabel: "Apply changes", message: <div>
      <p><b>{p.added}</b> joiner(s), <b>{p.updated}</b> updated ({p.manager_change_count} reporting change(s)), {p.unchanged} unchanged{p.problem_count ? `, ${p.problem_count} problem(s)` : ""}.</p>
      {p.joiners.length > 0 && <><b>Joiners</b>{list(p.joiners, p.added)}</>}
      {p.manager_changes.length > 0 && <><b>Reporting changes</b>{list(p.manager_changes, p.manager_change_count)}</>}
      {p.not_in_file_count > 0 && <><b>Active but not in this file ({p.not_in_file_count})</b> – not changed; mark them Left if they have gone{list(p.not_in_file, p.not_in_file_count)}</>}
      {p.problems.length > 0 && <><b>Problems</b>{list(p.problems, p.problem_count)}</>}
    </div> });
    if (!ok) return;
    const form = new FormData();
    form.append("file", f);
    await run(() => api.upload<{ added: number; updated: number; unchanged: number; problem_count: number }>("/v1/sales/staff/import", form),
      (r) => `Added ${r.added}, updated ${r.updated}, unchanged ${r.unchanged}${r.problem_count ? `, ${r.problem_count} problems` : ""}.`);
    data.reload();
  }
  const s = data.data?.summary;
  return (
    <>
      <PageHeader title="Field sales staff list" subtitle="Who should mark attendance in Bizom, and their managers' emails. Import adds and updates; it never deletes."
        actions={<Toolbar>
          {canEdit && <button type="button" className="btn btn-ghost btn-small" onClick={() => setEditing("new")}>Add a person</button>}
          {canEdit && <label className="btn btn-primary btn-auto">{busy ? "Importing…" : "Import staff list"}<input type="file" accept=".xlsx,.csv" hidden onChange={(e) => void importFile(e.target.files?.[0])} /></label>}
      <RoutingSuggestionsCard master="SALES" canApply={canEdit} />
          <a className="btn btn-ghost btn-small" href={apiUrl("/v1/sales/staff/export")}>Export</a>
        </Toolbar>} />
      <ActionMessages error={error} message={message} />
      {data.error && <ErrorNotice error={data.error} />}
      {!s ? <Loading /> : (
        <>
          <div className="kpi-grid">
            <KpiCard label="Active staff" value={s.active} hint={`${s.left} left`} />
            <KpiCard label="With team head email" value={s.with_email.manager ?? 0} hint="HR file: Sub split ID" />
            <KpiCard label="With zonal head email" value={s.with_email.zonal ?? 0} />
            <KpiCard label="With HOD email" value={s.with_email.hod ?? 0} />
            <KpiCard label="No email route" value={s.no_route} tone={s.no_route ? "warn" : "ok"} hint="only in the Director / HR emails" />
          </div>
          <StaffIssuesCard />
          <HolidayStatesCard />
          {editing && <StaffEditor key={editing === "new" ? "new" : editing.code} row={editing} onDone={() => { setEditing(null); data.reload(); }} />}
          <Card title="Staff">
            <DataTable rows={data.data?.staff ?? []} rowKey={(e) => e.code} search exportName="field_sales_staff" columns={[
              { header: "Code", render: (e) => e.code }, { header: "Name", render: (e) => <strong>{e.name}</strong>, value: (e) => e.name },
              { header: "Role", render: (e) => e.designation ?? "" }, { header: "Zone", render: (e) => e.zone ?? "" },
              { header: "Team head", render: (e) => <>{e.manager_name}{e.manager_email && <div className="muted small wrap-any">{e.manager_email}</div>}</>, value: (e) => e.manager_name },
              { header: "Zonal head", render: (e) => <>{e.zonal_name}{e.zonal_email && <div className="muted small wrap-any">{e.zonal_email}</div>}</>, value: (e) => e.zonal_name },
              { header: "HOD", render: (e) => <>{e.hod_name}{e.hod_email && <div className="muted small wrap-any">{e.hod_email}</div>}</>, value: (e) => e.hod_name },
              { header: "Status", render: (e) => <span className={`badge badge-${e.status === "ACTIVE" ? "ok" : "warn"}`}>{e.status}</span>, value: (e) => e.status },
              ...(canEdit ? [{ header: "", sortable: false, render: (e: SalesStaffRow) => <span className="row-actions">
                <button type="button" className="btn btn-ghost btn-small" onClick={() => setEditing(e)}>Edit</button>
                {e.status === "ACTIVE" ? <button type="button" className="btn btn-ghost btn-small" onClick={() => void setLeft(e)}>Left</button>
                  : <button type="button" className="btn btn-ghost btn-small" onClick={() => void restore(e)}>Restore</button>}
              </span> }] : []),
            ]} />
          </Card>
        </>
      )}
    </>
  );
}

// ---------------------------------------------------------------- Settings
const LIST = (v: string) => v.split(/[,\n]/).map((x) => x.trim()).filter(Boolean);

export function SalesSettingsPage() {
  const data = useApi<{ rules: SalesRules; email: SalesEmailSettings }>("/v1/sales/settings");
  const [rules, setRules] = useState<SalesRules | null>(null);
  const [email, setEmail] = useState<SalesEmailSettings | null>(null);
  const { busy, error, message, run } = useAction();
  const ask = useConfirm();
  useEffect(() => { if (data.data) { setRules(data.data.rules); setEmail(data.data.email); } }, [data.data]);
  if (!rules || !email) return data.error ? <ErrorNotice error={data.error} /> : <Loading />;
  const num = (k: keyof SalesRules) => (
    <input type="number" value={rules[k] as number} onChange={(e) => setRules({ ...rules, [k]: Number(e.target.value) })} />
  );
  async function saveEmail() {
    if (email!.mode === "live" && data.data?.email.mode !== "live"
      && !(await ask({ title: "Switch to live?", message: "Approved Field Sales emails will really be sent to the managers.", confirmLabel: "Go live", danger: true }))) return;
    await run(() => api.put("/v1/sales/settings/email", email), "Email settings saved.");
    data.reload();
  }
  return (
    <>
      <PageHeader title="Field Sales settings" subtitle="Separate from Head Office settings." />
      <ActionMessages error={error} message={message} />
      <div className="grid-2">
        <Card title="Email" actions={<button type="button" className="btn btn-primary btn-small" disabled={busy} onClick={() => void saveEmail()}>Save</button>}>
          <Field label="Mode" hint="Test saves every email to the outbox; nothing is sent.">
            <select value={email.mode} onChange={(e) => setEmail({ ...email, mode: e.target.value as "test" | "live" })}>
              <option value="test">Test (saved, not sent)</option><option value="live">Live (sent)</option></select></Field>
          <label className="check"><input type="checkbox" checked={email.auto_send} onChange={(e) => setEmail({ ...email, auto_send: e.target.checked })} /> Daily job sends the emails automatically (otherwise they wait for Approve)</label>
          <Field label="Test recipient (To)" hint="While set, every Field Sales email really goes only to this address (and the Test CC), marked [TEST]; nobody else receives anything.">
            <input value={email.test_recipient ?? ""} onChange={(e) => setEmail({ ...email, test_recipient: e.target.value || null })} /></Field>
          <Field label="Test CC" hint="Comma separated. Copied on every test email.">
            <input value={(email.test_cc ?? []).join(", ")} onChange={(e) => setEmail({ ...email, test_cc: LIST(e.target.value) })} /></Field>
          <label className="check"><input type="checkbox" checked={email.director_email ?? true} onChange={(e) => setEmail({ ...email, director_email: e.target.checked })} /> Director gets the company summary (off = not prepared)</label>
          <label className="check"><input type="checkbox" checked={email.hr_email ?? true} onChange={(e) => setEmail({ ...email, hr_email: e.target.checked })} /> HR gets the exception email (off = not prepared)</label>
          <Field label="Director name"><input value={email.director_name} onChange={(e) => setEmail({ ...email, director_name: e.target.value })} /></Field>
          <Field label="Director email(s)" hint="Comma separated. Empty = the Director's email is held.">
            <input value={email.director_emails.join(", ")} onChange={(e) => setEmail({ ...email, director_emails: LIST(e.target.value) })} /></Field>
          <Field label="HR email(s)"><input value={email.hr_emails.join(", ")} onChange={(e) => setEmail({ ...email, hr_emails: LIST(e.target.value) })} /></Field>
          <Field label="Always BCC"><input value={email.always_bcc.join(", ")} onChange={(e) => setEmail({ ...email, always_bcc: LIST(e.target.value) })} /></Field>
          <Field label="Pilot: really send to" hint="Comma separated. While the mode is Test, emails to these addresses only are really sent (still after approval); everyone else stays in the outbox.">
            <input value={(email.pilot_live ?? []).join(", ")} onChange={(e) => setEmail({ ...email, pilot_live: LIST(e.target.value) })} /></Field>
          <Field label="Team emails go to">
            <span className="check-row">{(["manager", "asm", "zonal", "hod"] as const).map((l) => (
              <label key={l} className="check"><input type="checkbox" checked={email.levels.includes(l)}
                onChange={(e) => setEmail({ ...email, levels: e.target.checked ? [...email.levels, l] : email.levels.filter((x) => x !== l) })} />
                {{ manager: "Team heads", asm: "ASM / RSM", zonal: "Zonal heads", hod: "HODs" }[l]}</label>))}</span></Field>
        </Card>
        <Card title="Counting and warning signs" actions={<button type="button" className="btn btn-primary btn-small" disabled={busy}
          onClick={() => void run(() => api.put("/v1/sales/settings/rules", rules), "Rules saved. They apply to the next upload (upload again with replace to recount).")}>Save</button>}>
          <label className="check"><input type="checkbox" checked={rules.not_marked_is_absent} onChange={(e) => setRules({ ...rules, not_marked_is_absent: e.target.checked })} /> Staff who did not mark attendance count as absent</label>
          <label className="check"><input type="checkbox" checked={rules.include_promoters} onChange={(e) => setRules({ ...rules, include_promoters: e.target.checked })} /> Include promoters (AP codes)</label>
          <Field label="Supervisor roles (no market-activity checks)"><input value={rules.supervisor_designations.join(", ")} onChange={(e) => setRules({ ...rules, supervisor_designations: LIST(e.target.value) })} /></Field>
          <div className="form-grid">
            <Field label="Short time in market (minutes)">{num("short_market_minutes")}</Field>
            <Field label="Very short time in market (minutes)">{num("very_short_market_minutes")}</Field>
            <Field label="Late start: first activity after marking (minutes)">{num("late_start_minutes")}</Field>
            <Field label="Very high KM">{num("high_km")}</Field>
            <Field label="Attendance away from the spot (metres)">{num("attendance_far_m")}</Field>
            <Field label="Short day (minutes)">{num("short_day_minutes")}</Field>
            <Field label="Short visit (seconds)">{num("short_call_seconds")}</Field>
            <Field label="Visit away from the outlet (metres)">{num("far_call_m")}</Field>
            <Field label="Impossible travel speed (km/h)">{num("max_speed_kmh")}</Field>
            <Field label="Visits after (HH:MM)"><input value={rules.calls_after} onChange={(e) => setRules({ ...rules, calls_after: e.target.value })} /></Field>
          </div>
        </Card>
        <Card title="Location checks" actions={<button type="button" className="btn btn-primary btn-small" disabled={busy}
          onClick={() => void run(() => api.put("/v1/sales/settings/rules", rules), "Saved. They apply to the next upload (upload again with replace to recheck a day).")}>Save</button>}>
          <label className="check"><input type="checkbox" checked={rules.geo_in_emails} onChange={(e) => setRules({ ...rules, geo_in_emails: e.target.checked })} /> Location &amp; selfie checks in the emails, dashboards and Excel (each team head sees only their team)</label>
          <div className="form-grid">
            <Field label="Keep locations and photo links (months)">{num("keep_months")}</Field>
            <Field label="Call away from the outlet (metres)">{num("geo_away_outlet_m")}</Field>
            <Field label="... on at least this many calls">{num("geo_away_outlet_min")}</Field>
            <Field label="All calls from one spot: within (metres)">{num("geo_same_spot_m")}</Field>
            <Field label="... with at least this many calls">{num("geo_same_spot_min_calls")}</Field>
            <Field label="Several outlets from one spot: within (metres)">{num("geo_cluster_m")}</Field>
            <Field label="... at least this many outlets">{num("geo_cluster_outlets")}</Field>
            <Field label="KM more than route x (times)">{num("geo_km_ratio")}</Field>
            <Field label="... and at least this many km more">{num("geo_km_extra")}</Field>
            <Field label="Attendance away from usual start (km, minimum)">{num("geo_start_away_km")}</Field>
            <Field label="Usual start: days to look back">{num("geo_start_history_days")}</Field>
            <Field label="Day ended away from the last call (km)">{num("geo_end_away_km")}</Field>
            <Field label="Calls outside the day's beat (count)">{num("geo_offbeat_min")}</Field>
            <Field label="With another person: within (metres)">{num("geo_together_m")}</Field>
            <Field label="... and minutes">{num("geo_together_minutes")}</Field>
            <Field label="... for this share of calls (0-1)">{num("geo_together_share")}</Field>
          </div>
        </Card>
        <Card title="Selfie checks" actions={<button type="button" className="btn btn-primary btn-small" disabled={busy}
          onClick={() => void run(() => api.put("/v1/sales/settings/rules", rules), "Saved. They apply to the next photo check.")}>Save</button>}>
          <label className="check"><input type="checkbox" checked={rules.photo_downloads} onChange={(e) => setRules({ ...rules, photo_downloads: e.target.checked })} /> Download and check selfies from Bizom (only fingerprints are kept)</label>
          <div className="form-grid">
            <Field label="Selfies checked per run">{num("photo_batch")}</Field>
            <Field label="Same as another person: bits that may differ (0-7)">{num("photo_same_bits")}</Field>
            <Field label="Reused by the same person: bits that may differ (0-7)">{num("photo_reuse_bits")}</Field>
            <Field label="Too dark below (brightness 0-255)">{num("photo_dark")}</Field>
            <Field label="Too blurry below (sharpness)">{num("photo_blurry")}</Field>
            <Field label="Photo time vs attendance (hours)">{num("photo_time_hours")}</Field>
          </div>
        </Card>
      </div>
    </>
  );
}
