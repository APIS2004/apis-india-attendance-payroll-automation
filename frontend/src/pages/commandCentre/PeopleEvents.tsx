/**
 * People movement from the Pocket HRMS employee master: headcount, joiners, leavers, attrition over a chosen window,
 * a 12-month joiner / leaver series, where people joined and left, and the lists (each as a list or an exportable table):
 * joiners, serving notice, leavers, work anniversaries this week, the next holidays.
 */
import { useState, type ReactNode } from "react";
import { useApi, withQuery } from "../../api/useApi";
import { DataTable, ErrorNotice, Loading } from "../../components/ui";
import { ChartOrTable, GroupedColumns, HBarList, SERIES, StatTile } from "../../components/viz";
import { formatDate } from "../../format";

interface Person { code: string; name: string; department: string | null; designation: string | null; location: string | null;
  category: string | null; date: string | null; last_day?: string | null; days_left?: number | null; years?: number; tenure_years?: number | null }
interface Holiday { date: string; weekday?: string; name: string | null; locations: string[]; optional: boolean; days_away: number }
interface Month { month: string; partial: boolean; joiners: number; leavers: number; headcount: number }
interface Split { name: string; joiners: number; leavers: number; headcount: number }
interface Events {
  joiners: Person[]; leavers: Person[]; notice: Person[]; anniversaries: Person[]; holidays: Holiday[]; window_days: number; source: string;
  from?: string; categories?: string[];
  summary?: { headcount: number; start_headcount: number; joiners: number; leavers: number; net: number; notice: number; attrition_pct: number | null };
  monthly?: Month[]; by_category?: Split[]; by_department?: Split[];
}

const SHOW = 5;
const WINDOWS: [number, string][] = [[7, "7 days"], [30, "30 days"], [90, "90 days"], [365, "12 months"]];
const d = (iso: string | null | undefined) => (iso ? formatDate(iso) : "date not set");
const monthLabel = (m: string) => new Date(`${m}-01T00:00:00`).toLocaleDateString("en-IN", { month: "short", year: "2-digit" });
const initials = (name: string) => name.split(/\s+/).filter(Boolean).map((w) => w[0]).slice(0, 2).join("").toUpperCase();
const CAT_SHORT: Record<string, string> = { "Head Office": "HO", Plant: "Plant", Sales: "Sales" };

/** One list card: the first few people with a "Show all", or every row as a sortable table with CSV export. */
function PeopleCard({ title, people, empty, detail, exportName, extra = [] }: {
  title: string; people: Person[]; empty: string; detail: (p: Person) => ReactNode; exportName: string;
  extra?: { header: string; render: (p: Person) => ReactNode; value: (p: Person) => string | number }[];
}) {
  const [all, setAll] = useState(false);
  const [table, setTable] = useState(false);
  const shown = all ? people : people.slice(0, SHOW);
  return (
    <section className={`ev-col${people.length ? "" : " ev-empty"}${table ? " ev-wide" : ""}`} aria-label={title}>
      <h3>{title} <span className="ev-n">{people.length}</span>
        {people.length > 0 && (
          <button type="button" className="link-btn small ev-view" aria-pressed={table} onClick={() => setTable((v) => !v)}>{table ? "List" : "Table"}</button>
        )}
      </h3>
      {people.length === 0 ? <p className="muted small">{empty}</p> : table ? (
        <DataTable rows={people} rowKey={(p) => `${p.code}-${p.date}`} pageSize={10} exportName={exportName}
          columns={[{ header: "Name", render: (p) => p.name, value: (p) => p.name },
            { header: "Code", render: (p) => p.code, value: (p) => p.code },
            { header: "Designation", render: (p) => p.designation ?? "–", value: (p) => p.designation ?? "" },
            { header: "Department", render: (p) => p.department ?? "–", value: (p) => p.department ?? "" },
            { header: "Location", render: (p) => p.location ?? "–", value: (p) => p.location ?? "" },
            { header: "Category", render: (p) => p.category ?? "–", value: (p) => p.category ?? "" }, ...extra]} />
      ) : (
        <ul className="ev-list">
          {shown.map((p) => (
            <li key={`${p.code}-${p.date}`}>
              <span className="ev-avatar" aria-hidden="true">{initials(p.name)}</span>
              <span className="ev-who">
                <strong title={`${p.name} (${p.code})`}>{p.name}</strong>
                <span>{[p.designation, p.department].filter(Boolean).join(" · ") || p.code}</span>
              </span>
              <span className="ev-when">
                {detail(p)}
                {p.category && <em className="ev-tag">{CAT_SHORT[p.category] ?? p.category}</em>}
                {p.location && <span className="ev-loc">{p.location}</span>}
              </span>
            </li>
          ))}
        </ul>
      )}
      {!table && people.length > SHOW && (
        <button type="button" className="link-btn small" onClick={() => setAll((v) => !v)}>{all ? "Show fewer" : `Show all ${people.length}`}</button>
      )}
    </section>
  );
}

function Holidays({ holidays }: { holidays: Holiday[] }) {
  return (
    <section className="ev-col" aria-label="Next holidays">
      <h3>Next holidays <span className="ev-n">{holidays.length}</span></h3>
      {holidays.length === 0 ? <p className="muted small">No holidays from Pocket HRMS yet.</p> : (
        <ul className="ev-list ev-hol">
          {holidays.map((h) => (
            <li key={h.date}>
              <span className="ev-cal" aria-hidden="true">
                <b>{new Date(`${h.date}T00:00:00`).getDate()}</b>
                <span>{new Date(`${h.date}T00:00:00`).toLocaleDateString("en-IN", { month: "short" })}</span>
              </span>
              <span className="ev-who">
                <strong>{h.name ?? "Holiday"}{h.optional ? " (optional)" : ""}</strong>
                <details className="ev-locs">
                  <summary>{h.weekday ? `${h.weekday} · ` : ""}{h.locations.length} location{h.locations.length === 1 ? "" : "s"}</summary>
                  <span>{h.locations.join(", ")}</span>
                </details>
              </span>
              <span className="ev-when">{h.days_away === 0 ? "today" : h.days_away === 1 ? "tomorrow" : `in ${h.days_away} days`}</span>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

export function PeopleEvents() {
  const [days, setDays] = useState(30);
  const [category, setCategory] = useState("");
  const { data, error, loading } = useApi<Events>(withQuery("/v1/command-centre/people-events", { days: String(days), category }));
  const [split, setSplit] = useState<"department" | "category">("department");
  const controls = (
    <div className="ev-controls">
      <div className="live-scope" role="group" aria-label="People window">
        {WINDOWS.map(([n, l]) => <button key={n} type="button" aria-pressed={days === n} className={days === n ? "on" : ""} onClick={() => setDays(n)}>{l}</button>)}
      </div>
      <select value={category} onChange={(e) => setCategory(e.target.value)} aria-label="Category for people">
        <option value="">Everyone</option>
        {(data?.categories ?? (category ? [category] : [])).map((c) => <option key={c} value={c}>{c}</option>)}
      </select>
    </div>
  );
  if (!data) return <>{controls}{error ? <ErrorNotice error={error} /> : <Loading lines={3} />}</>;
  const win = WINDOWS.find(([n]) => n === data.window_days)?.[1] ?? `${data.window_days} days`;
  const sm = data.summary;
  const months = data.monthly ?? [];
  const splitRows = (split === "department" ? data.by_department : data.by_category) ?? [];
  return (
    <div className={loading ? "ev dim" : "ev"}>
      {controls}
      {sm && (
        <div className="kpi-grid ev-kpis">
          <StatTile label="Headcount" value={sm.headcount} hint={`on the roll today · ${sm.start_headcount} on ${d(data.from)}`} />
          <StatTile label={`Joined, last ${win}`} value={sm.joiners} />
          <StatTile label={`Left, last ${win}`} value={sm.leavers} />
          <StatTile label="Net change" value={sm.net} unit="" hint={sm.net > 0 ? "grew" : sm.net < 0 ? "shrank" : "no change"} />
          <StatTile label="Attrition, annualised" value={sm.attrition_pct} unit="%" hint="leavers ÷ average headcount, scaled to a year" />
          <StatTile label="Serving notice" value={sm.notice} />
        </div>
      )}
      {months.length > 0 && (
        <div className="ev-charts">
          <section className="ev-chart" aria-label="Joiners and leavers by month">
            <h3>Joiners and leavers, last 12 months</h3>
            <ChartOrTable label="Joiners and leavers by month"
              chart={<GroupedColumns label="Joiners and leavers by month" labels={months.map((m) => `${monthLabel(m.month)}${m.partial ? "*" : ""}`)}
                series={[{ name: "Joined", values: months.map((m) => m.joiners) }, { name: "Left", values: months.map((m) => m.leavers) }]} />}
              table={<DataTable rows={[...months].reverse()} rowKey={(m) => m.month} pageSize={12} exportName="joiners-leavers-by-month"
                columns={[{ header: "Month", render: (m) => `${monthLabel(m.month)}${m.partial ? " (so far)" : ""}`, value: (m) => m.month },
                  { header: "Joined", render: (m) => m.joiners, value: (m) => m.joiners },
                  { header: "Left", render: (m) => m.leavers, value: (m) => m.leavers },
                  { header: "Net", render: (m) => (m.joiners - m.leavers > 0 ? `+${m.joiners - m.leavers}` : m.joiners - m.leavers), value: (m) => m.joiners - m.leavers },
                  { header: "Headcount at month end", render: (m) => m.headcount, value: (m) => m.headcount }]} />} />
            <p className="muted small">* this month so far.</p>
          </section>
          <section className="ev-chart" aria-label="Where people joined and left">
            <h3>Where people joined and left, last {win}</h3>
            <ChartOrTable label="Where people joined and left"
              actions={
                <div className="seg" role="group" aria-label="Group movement by">
                  <button type="button" className={split === "department" ? "on" : ""} aria-pressed={split === "department"} onClick={() => setSplit("department")}>Department</button>
                  <button type="button" className={split === "category" ? "on" : ""} aria-pressed={split === "category"} onClick={() => setSplit("category")}>Category</button>
                </div>}
              chart={splitRows.length ? (
                <HBarList label="Joiners and leavers by group" limit={8}
                  legend={[{ name: "Joined", color: SERIES[0] }, { name: "Left", color: SERIES[1] }]}
                  rows={splitRows.map((r) => ({ label: r.name, value: r.joiners + r.leavers, display: `+${r.joiners} / -${r.leavers}`,
                    sub: `${r.headcount} now`, segments: [{ key: "j", name: "Joined", value: r.joiners, color: SERIES[0] },
                      { key: "l", name: "Left", value: r.leavers, color: SERIES[1] }] }))} />
              ) : <p className="muted small">Nobody joined or left in this window.</p>}
              table={<DataTable rows={splitRows} rowKey={(r) => r.name} pageSize={12} exportName={`movement-by-${split}`}
                columns={[{ header: split === "department" ? "Department" : "Category", render: (r) => r.name, value: (r) => r.name },
                  { header: "Joined", render: (r) => r.joiners, value: (r) => r.joiners },
                  { header: "Left", render: (r) => r.leavers, value: (r) => r.leavers },
                  { header: "Net", render: (r) => r.joiners - r.leavers, value: (r) => r.joiners - r.leavers },
                  { header: "Headcount now", render: (r) => r.headcount, value: (r) => r.headcount }]} />} />
          </section>
        </div>
      )}
      <div className="ev-grid">
        <PeopleCard title={`New joiners, last ${win}`} people={data.joiners} empty="Nobody joined." exportName="joiners"
          detail={(p) => `Joined ${d(p.date)}`} extra={[{ header: "Joined", render: (p) => d(p.date), value: (p) => p.date ?? "" }]} />
        <PeopleCard title="Serving notice" people={data.notice} empty="Nobody is serving notice." exportName="serving-notice"
          detail={(p) => `Last day ${d(p.last_day)}${typeof p.days_left === "number" ? ` · ${p.days_left} days left` : ""}`}
          extra={[{ header: "Resigned", render: (p) => d(p.date), value: (p) => p.date ?? "" },
            { header: "Last day", render: (p) => d(p.last_day), value: (p) => p.last_day ?? "" }]} />
        <PeopleCard title={`Left, last ${win}`} people={data.leavers} empty="Nobody left." exportName="leavers"
          detail={(p) => `Last day ${d(p.date)}${typeof p.tenure_years === "number" ? ` · ${p.tenure_years} yrs` : ""}`}
          extra={[{ header: "Last day", render: (p) => d(p.date), value: (p) => p.date ?? "" },
            { header: "Years served", render: (p) => p.tenure_years ?? "–", value: (p) => p.tenure_years ?? -1 }]} />
        <PeopleCard title="Work anniversaries this week" people={data.anniversaries} empty="None this week." exportName="anniversaries"
          detail={(p) => `${p.years} year${p.years === 1 ? "" : "s"} on ${d(p.date)}`}
          extra={[{ header: "Years", render: (p) => p.years ?? "–", value: (p) => p.years ?? 0 }, { header: "On", render: (p) => d(p.date), value: (p) => p.date ?? "" }]} />
        <Holidays holidays={data.holidays} />
      </div>
      <p className="muted small">Source: {data.source}. Attrition counts leavers in the window against the average of the headcount at its start and today.</p>
    </div>
  );
}
