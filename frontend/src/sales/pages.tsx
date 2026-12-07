import { useEffect, useState, type FormEvent } from "react";
import { useNavigate, useSearchParams } from "react-router-dom";
import { api, apiUrl } from "../api/client";
import { useAction, useApi } from "../api/useApi";
import { useAuth } from "../auth/AuthContext";
import { useConfirm } from "../components/feedback";
import { ActionMessages, Card, DataTable, ErrorNotice, Field, Loading, Notice, PageHeader, Toolbar } from "../components/ui";
import { formatDate } from "../format";
import { HistoryImportCard } from "./geo";
import type { SalesDay, SalesDayMail, SalesDayRow, SalesEmailSettings, SalesRules } from "./types";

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
    if (day) navigate(`/sales/report?start=${day.report_date}&end=${day.report_date}`);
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

// ---------------------------------------------------------------- Settings
const LIST = (v: string) => v.split(/[,\n]/).map((x) => x.trim()).filter(Boolean);

export function parseCcLines(text: string): Record<string, string[]> {
  const out: Record<string, string[]> = {};
  for (const line of text.split("\n")) {
    const at = line.indexOf(":");
    if (at < 0) continue;
    const key = line.slice(0, at).trim().toLowerCase();
    const cc = LIST(line.slice(at + 1));
    if (key && cc.length) out[key] = cc;
  }
  return out;
}

// Edited as free text and parsed on blur, so a half-typed line is not thrown away while typing.
function CcLines({ value, onChange }: { value: Record<string, string[]>; onChange: (v: Record<string, string[]>) => void }) {
  const shown = Object.entries(value).map(([k, v]) => `${k}: ${v.join(", ")}`).join("\n");
  const [text, setText] = useState(shown);
  useEffect(() => setText(shown), [shown]);
  return <textarea rows={3} value={text} placeholder="team.head@example.com: cc.one@example.com, cc.two@example.com"
    onChange={(e) => setText(e.target.value)} onBlur={() => onChange(parseCcLines(text))} />;
}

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
          <Field label="Always CC" hint="Comma separated. Copied on every Field Sales email, daily and month-end.">
            <input value={(email.always_cc ?? []).join(", ")} onChange={(e) => setEmail({ ...email, always_cc: LIST(e.target.value) })} /></Field>
          <Field label="CC for one recipient" hint="One line per recipient: their email, a colon, then the CC addresses. Used instead of Always CC for that recipient.">
            <CcLines value={email.recipient_cc ?? {}} onChange={(v) => setEmail({ ...email, recipient_cc: v })} /></Field>
          <Field label="Always BCC"><input value={email.always_bcc.join(", ")} onChange={(e) => setEmail({ ...email, always_bcc: LIST(e.target.value) })} /></Field>
          <Field label="Never email" hint="Comma separated. These addresses never get a Field Sales email; their people go to the next level that gets an email.">
            <input value={(email.never_recipients ?? []).join(", ")} onChange={(e) => setEmail({ ...email, never_recipients: LIST(e.target.value) })} /></Field>
          <Field label="Query contact" hint={'Shown at the end of every email as "For any query, please contact ...". Empty = no line.'}>
            <input type="email" value={email.query_contact ?? ""} onChange={(e) => setEmail({ ...email, query_contact: e.target.value || null })} /></Field>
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
