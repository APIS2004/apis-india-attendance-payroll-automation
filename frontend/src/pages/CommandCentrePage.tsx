import { useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { Link, useNavigate } from "react-router-dom";
import { api, ApiError } from "../api/client";
import { useApi, withQuery } from "../api/useApi";
import { useAuth } from "../auth/AuthContext";
import { DataTable, ErrorNotice, Loading, Notice, type BadgeKind, type Column } from "../components/ui";
import { ChartFrame, ChartOrTable, HBarList, MultiTrend, SERIES } from "../components/viz";
import { formatDate as fmtDate, formatDateTime } from "../format";
import { Hive, prefersReducedMotion, type HiveCell } from "./commandCentre/hive";
import { LiveToday, minutesAgo, useLive } from "./commandCentre/LiveToday";
import { useScrollMotion } from "./commandCentre/motion";
import { PeopleEvents } from "./commandCentre/PeopleEvents";
import { PocketHistory } from "./commandCentre/PocketHistory";
import { PocketSalesDialog } from "./commandCentre/PocketSales";
import "./commandCentre/commandCentre.css";

interface Named { name: string; count: number }
interface GroupRow { name: string; employees: number; tracked: number; attendance_pct: number | null; absent: number; missing_punch: number }
interface Attention { key: string; title: string; count: number; severity: "fail" | "warn" | "info"; source: string; rule: string; date: string | null; link: string }
type StageStatus = "ok" | "warn" | "fail" | "pending";
interface Stage { key: string; name: string; status: StageStatus; detail: string; at: string | null; action: string | null; action_label: string;
  link: string; month?: string; count?: number; api_mode?: boolean }
interface TrendPoint { date: string; attendance_pct: number | null; absent?: number; late?: number; missing_punch?: number; present?: number }
interface Summary {
  generated_at: string;
  workforce: { synced: boolean; total: number; active: number; inactive: number; by_category: Named[]; by_department: Named[] };
  attendance: null | { date: string; employees: number; tracked: number; attendance_pct: number | null; present: number; absent: number;
    half_day: number; leave: number; on_duty: number; wfh: number; missing_punch: number; late: number;
    by_hod: { name: string; employees: number; attendance_pct: number | null }[]; trend: TrendPoint[];
    by_location?: GroupRow[]; location_source?: string | null; by_manager?: GroupRow[] };
  sales: { sales_workforce_pocket: number; trend?: (TrendPoint & { needs_checking?: number })[];
    latest: null | { date: string; people: number; attendance_pct: number | null; present: number; absent: number; needs_checking: number;
      complete: boolean; missing_reports: string[] } };
  attention: Attention[];
  pipeline?: Stage[];
  days?: { ho: string[]; sales: string[] };
  selected_day?: string | null;
}
export interface Drill { title: string; path: string; source?: string }
interface PersonRow { manager?: string | null; application?: string | null; code: string; name: string | null; department?: string | null; hod?: string | null; status?: string; in?: string | null;
  out?: string | null; designation?: string | null; location?: string | null; category?: string | null; detail?: string; kind?: string; flags?: string[] }

const CONFLICT_LABEL: Record<string, string> = {
  NOT_IN_POCKET: "Not in Pocket HRMS", STATUS: "Status differs", NAME: "Name differs", DEPARTMENT: "Department differs",
  DUPLICATE_CODE: "Duplicate code", MISSING_FROM_POCKET: "No longer in Pocket HRMS", HOD: "HOD differs",
};
const STAGE_WORD: Record<StageStatus, string> = { ok: "On track", warn: "Needs a look", fail: "Stopped", pending: "Not set up" };
const SEV_WORD = { fail: "Fix now", warn: "Today", info: "For information" } as const;

/** The automation steps a stage can start: same endpoints and permissions as the HR Assistant's action cards. */
const ACTIONS: Record<string, { permission: string; path: string; body: (s: Stage) => object; confirm: (s: Stage) => string; done: string }> = {
  pocket_sync_all: { permission: "MANAGE_EMPLOYEES", path: "/v1/staff/sync", body: () => ({}),
    confirm: () => "Fetch the employee master and attendance from Pocket HRMS now. It takes up to a minute.", done: "Pocket HRMS sync finished." },
  ho_daily_job: { permission: "UPLOAD_AND_SEND", path: "/v1/jobs/daily", body: () => ({ send_mode: "manual" }),
    confirm: (s) => `Process yesterday for Head Office${s.api_mode ? " from Pocket HRMS" : " from the inbox"} and prepare the manager emails. `
      + "The emails wait on Approve emails; nothing is sent now.", done: "Daily job finished. The emails are waiting for approval." },
  ho_month_end: { permission: "UPLOAD_AND_SEND", path: "/v1/monthly", body: (s) => ({ month: s.month, send_mode: "manual" }),
    confirm: (s) => `Prepare the Head Office month-end reports for ${s.month}. The emails wait for approval.`, done: "Month-end reports prepared." },
};

export function when(iso: string | null | undefined): string {
  return iso ? formatDateTime(iso) : "never";
}

/** Counts a number up once when it first appears; static under reduced motion and in tests. */
function useCountUp(value: number | null | undefined, decimals = 0): string {
  const [shown, setShown] = useState<number | null>(null);
  const target = value ?? null;
  useEffect(() => {
    if (target === null || typeof window.matchMedia !== "function" || prefersReducedMotion()) { setShown(target); return; }
    let frame = 0;
    const start = performance.now();
    const step = (now: number) => {
      const t = Math.min(1, (now - start) / 700);
      setShown(target * (1 - Math.pow(1 - t, 3)));
      if (t < 1) frame = requestAnimationFrame(step);
    };
    frame = requestAnimationFrame(step);
    return () => cancelAnimationFrame(frame);
  }, [target]);
  if (target === null) return "–";
  return (shown ?? target).toLocaleString("en-IN", { minimumFractionDigits: decimals, maximumFractionDigits: decimals });
}

interface Delta { by: number | null; vs: string; goodWhen: "up" | "down"; unit?: string }

function DeltaMini({ d }: { d: Delta }) {
  if (d.by === null) return null;
  const dir = d.by === 0 ? "flat" : d.by > 0 ? "up" : "down";
  const cls = dir === "flat" ? "flat" : dir === d.goodWhen ? "good" : "bad";
  return (
    <span className={`delta-mini delta ${cls}`} title={`Change against ${d.vs}`}>
      <span aria-hidden="true">{dir === "up" ? "▲" : dir === "down" ? "▼" : "■"}</span> {d.by > 0 ? "+" : ""}{d.by}{d.unit ?? ""}
      <span className="sr-only"> against {d.vs}{cls === "good" ? ", better" : cls === "bad" ? ", worse" : ""}</span>
    </span>
  );
}

function Spark({ values }: { values: (number | null | undefined)[] }) {
  const v = values.map((x) => (typeof x === "number" ? x : null));
  const nums = v.filter((x): x is number => x !== null);
  if (nums.length < 2) return null;
  const min = Math.min(...nums), max = Math.max(...nums), w = 80, h = 22;
  const pts = v.map((x, i) => (x === null ? null : `${((i * w) / (v.length - 1)).toFixed(1)},${(h - 2 - ((x - min) / (max - min || 1)) * (h - 4)).toFixed(1)}`))
    .filter(Boolean).join(" ");
  const last = pts.split(" ").pop()!.split(",").map(Number);
  return (
    <svg className="kpi-spark" viewBox={`-3 -3 ${w + 6} ${h + 6}`} aria-hidden="true">
      <polyline points={pts} fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinejoin="round" strokeLinecap="round" />
      <circle cx={last[0]} cy={last[1]} r="2.6" fill="currentColor" />
    </svg>
  );
}

function Kpi({ label, value, unit = "", decimals = 0, tone, delta, trend, hint, onOpen }: {
  label: string; value: number | null | undefined; unit?: string; decimals?: number; tone?: BadgeKind; delta?: Delta;
  trend?: (number | null | undefined)[]; hint?: ReactNode; onOpen?: () => void;
}) {
  const shown = useCountUp(value, decimals);
  const body = (
    <>
      <span className="kpi-label">{label}</span>
      <span className={`kpi-value${tone ? ` tone-${tone}` : ""}`}>{shown}{value !== null && value !== undefined ? unit : ""}</span>
      <span className="kpi-foot">{delta && <DeltaMini d={delta} />}{trend && <Spark values={trend} />}</span>
      {hint && <span className="kpi-hint">{hint}</span>}
    </>
  );
  return onOpen ? <button type="button" className="kpi kpi-link" onClick={onOpen}>{body}</button> : <div className="kpi">{body}</div>;
}

export function DrillPanel({ drill, onClose }: { drill: Drill; onClose: () => void }) {
  const { data, error, loading } = useApi<{ total: number; rows: PersonRow[]; source: string; date?: string }>(drill.path);
  const conflict = drill.path.includes("/conflicts");
  useEffect(() => {
    const esc = (e: globalThis.KeyboardEvent) => { if (e.key === "Escape") onClose(); };
    window.addEventListener("keydown", esc);
    return () => window.removeEventListener("keydown", esc);
  }, [onClose]);
  const columns: Column<PersonRow>[] = drill.path.includes("/live/people")
    ? [{ header: "Code", render: (r) => r.code }, { header: "Name", render: (r) => r.name ?? "—" },
       { header: "Department", render: (r) => r.department ?? "—" }, { header: "Location", render: (r) => r.location ?? "—" },
       { header: "Status", render: (r) => r.status ?? "—" }, { header: "In", render: (r) => r.in ?? "—" }, { header: "Out", render: (r) => r.out ?? "—" },
       { header: "Application", render: (r) => r.application ?? "—" }, { header: "Reporting manager", render: (r) => r.manager ?? "—" }]
    : conflict
    ? [{ header: "Code", render: (r) => r.code }, { header: "Check", render: (r) => CONFLICT_LABEL[r.kind ?? ""] ?? r.kind }, { header: "Detail", render: (r) => r.detail }]
    : [{ header: "Code", render: (r) => r.code }, { header: "Name", render: (r) => r.name ?? "—" },
      { header: "Department", render: (r) => r.department ?? "—" }, { header: "HOD", render: (r) => r.hod ?? "—" },
      ...(drill.path.includes("/attendance")
        ? [{ header: "Status", render: (r: PersonRow) => (r.status ?? "").replace(/_/g, " ") }, { header: "In", render: (r: PersonRow) => r.in ?? "—" },
           { header: "Out", render: (r: PersonRow) => r.out ?? "—" }]
        : [{ header: "Designation", render: (r: PersonRow) => r.designation ?? "—" }, { header: "Location", render: (r: PersonRow) => r.location ?? "—" },
           { header: "Status", render: (r: PersonRow) => r.status ?? "—" }])];
  return (
    <div className="modal-scrim" role="presentation" onClick={onClose}>
      <div className="modal drill" role="dialog" aria-modal="true" aria-label={drill.title} onClick={(e) => e.stopPropagation()} data-lenis-prevent>
        <div className="modal-head">
          <div>
            <h2>{drill.title}</h2>
            {data && <p className="muted small">{data.total} record(s) · Source: {data.source}{data.date ? ` · ${fmtDate(data.date)}` : ""}</p>}
          </div>
          <button type="button" className="btn btn-ghost btn-small" onClick={onClose}>Close</button>
        </div>
        {loading && <Loading lines={4} />}
        {error && <ErrorNotice error={error} />}
        {data && <DataTable rows={data.rows} columns={columns} rowKey={(r) => `${r.code}-${r.kind ?? ""}`} search exportName={drill.title}
          pageSize={25} empty="Nobody in this list." />}
      </div>
    </div>
  );
}

function ConfirmRun({ stage, onClose, onDone }: { stage: Stage; onClose: () => void; onDone: (msg: string) => void }) {
  const spec = ACTIONS[stage.action ?? ""];
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const go = async () => {
    setBusy(true);
    setError(null);
    try {
      await api.post(spec.path, spec.body(stage));
      onDone(spec.done);
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "The step did not finish. Please try again.");
      setBusy(false);
    }
  };
  return (
    <div className="modal-scrim" role="presentation" onClick={busy ? undefined : onClose}>
      <div className="modal" role="dialog" aria-modal="true" aria-labelledby="cc-run-h" onClick={(e) => e.stopPropagation()}>
        <h3 id="cc-run-h">{stage.action_label}?</h3>
        <p className="modal-body">{spec.confirm(stage)}</p>
        {error && <Notice kind="fail">{error}</Notice>}
        <div className="cc-dialog-actions">
          <button type="button" className="btn btn-ghost" onClick={onClose} disabled={busy}>Not now</button>
          <button type="button" className="btn cc-go" onClick={go} disabled={busy}>{busy ? "Working..." : stage.action_label}</button>
        </div>
      </div>
    </div>
  );
}

function greeting(): string {
  const h = new Date().getHours();
  return h < 12 ? "Good morning" : h < 17 ? "Good afternoon" : "Good evening";
}

type Tab = "hod" | "location" | "manager" | "department" | "category";
const TABS: [Tab, string][] = [["hod", "HOD"], ["location", "Location"], ["manager", "Reporting manager"], ["department", "Department"], ["category", "Category"]];

export function CommandCentrePage() {
  const [day, setDay] = useState("");
  const { data, error, loading, reload } = useApi<Summary>(withQuery("/v1/command-centre", { date: day }));
  const { me, hasPermission } = useAuth();
  const navigate = useNavigate();
  const [drill, setDrill] = useState<Drill | null>(null);
  const [running, setRunning] = useState<Stage | null>(null);
  const [flash, setFlash] = useState<string | null>(null);
  const [tab, setTab] = useState<Tab>("hod");
  const [showInfo, setShowInfo] = useState(false);
  const [scope, setScope] = useState("");
  const [liveGroup, setLiveGroup] = useState("location");
  const [liveDay, setLiveDay] = useState("");
  const liveApi = useLive(scope, liveGroup, liveDay);
  const live = liveApi.data;
  // the band and the hive always show today's default view (HO, Plant and Pocket Sales by location), whatever the panel shows
  const bandApi = useLive("", "location");
  const band = bandApi.data;
  const [syncing, setSyncing] = useState(false);
  const [editSales, setEditSales] = useState(false);
  const [salesVersion, setSalesVersion] = useState(0);
  const syncNow = async () => {
    setSyncing(true);
    try {
      await api.post("/v1/staff/sync", {});
      setFlash("Pocket HRMS synced: employees, today's punches and day status are up to date.");
    } catch (e) {
      setFlash(e instanceof ApiError ? e.message : "The sync did not finish. Please try again.");
    } finally {
      setSyncing(false);
      liveApi.reload();
    }
  };
  const openLiveDay = (d: string) => {
    setLiveDay(d === live?.today ? "" : d);
    document.getElementById("live-h")?.scrollIntoView({ behavior: prefersReducedMotion() ? "auto" : "smooth", block: "start" });
  };
  const root = useRef<HTMLDivElement>(null);
  useScrollMotion(root, !!data);
  const open = (title: string, path: string) => setDrill({ title, path });

  const a = data?.attendance ?? null;
  const sl = data?.sales.latest ?? null;
  // the hive shows live attendance from Pocket HRMS by location when today has data; else the last processed day
  const liveHive = !!band && band.is_today && band.groups.filter((g) => g.name !== "Not set").length > 1;
  const cells: HiveCell[] = useMemo(() => {
    if (liveHive && band) return band.groups.filter((g) => g.name !== "Not set").map((g) => ({ name: g.name, value: g.present_pct, employees: g.expected }));
    if (!a) return [];
    const loc = (a.by_location ?? []).filter((r) => r.name !== "Not in Pocket HRMS");
    return loc.length > 1
      ? loc.map((r) => ({ name: r.name, value: r.attendance_pct, employees: r.employees }))
      : a.by_hod.map((r) => ({ name: r.name, value: r.attendance_pct, employees: r.employees }));
  }, [a, band, liveHive]);
  const bandToday = !!band && band.is_today;
  const hiveByLocation = liveHive || (!!a && (a.by_location ?? []).filter((r) => r.name !== "Not in Pocket HRMS").length > 1);
  const pickCell = (n: string) => liveHive
    ? open(`Location: ${n} (live)`, withQuery("/v1/command-centre/live/people", { group: "location", name: n }))
    : open(`${hiveByLocation ? "Location" : "HOD"}: ${n}`, withQuery("/v1/command-centre/attendance",
        { date: a?.date, ...(hiveByLocation ? { location: n } : { hod: n }) }));

  if (!data) {
    return (
      <div className="command-centre cc2" ref={root}>
        <h1 className="sr-only">Command Centre</h1>
        {error ? <ErrorNotice error={error} /> : <Loading lines={6} />}
      </div>
    );
  }

  const stages = data.pipeline ?? [];
  const blocking = stages.filter((s) => s.status === "fail").length;
  const looking = stages.filter((s) => s.status === "warn").length;
  const headline = blocking ? `${blocking} step${blocking > 1 ? "s" : ""} of the morning run ${blocking > 1 ? "have" : "has"} stopped.`
    : looking ? `${looking} thing${looking > 1 ? "s" : ""} need${looking > 1 ? "" : "s"} a look today.` : "Everything is on track.";
  const emails = stages.find((s) => s.key === "emails")?.count ?? 0;

  const prev = a && a.trend.length > 1 ? a.trend[a.trend.length - 2] : null;
  const cur = a && a.trend.length ? a.trend[a.trend.length - 1] : null;
  const dl = (k: "attendance_pct" | "absent" | "late" | "missing_punch" | "present", goodWhen: "up" | "down", unit = ""): Delta | undefined =>
    prev && cur && typeof prev[k] === "number" && typeof cur[k] === "number"
      ? { by: Math.round(((cur[k] as number) - (prev[k] as number)) * 10) / 10, vs: fmtDate(prev.date), goodWhen, unit } : undefined;
  const st = data.sales.trend ?? [];
  const trend = (() => {
    const ho = new Map((a?.trend ?? []).map((t) => [t.date, t.attendance_pct] as const));
    const fs = new Map(st.map((t) => [t.date, t.attendance_pct] as const));
    const dates = [...new Set([...ho.keys(), ...fs.keys()])].sort();
    return { dates, ho: dates.map((d) => ho.get(d) ?? null), fs: dates.map((d) => fs.get(d) ?? null) };
  })();
  const sp = st.length > 1 ? st[st.length - 2] : null, sc = st.length ? st[st.length - 1] : null;
  const sdl = (k: "attendance_pct" | "absent" | "present", goodWhen: "up" | "down", unit = ""): Delta | undefined =>
    sp && sc && typeof sp[k] === "number" && typeof sc[k] === "number"
      ? { by: Math.round(((sc[k] as number) - (sp[k] as number)) * 10) / 10, vs: fmtDate(sp.date), goodWhen, unit } : undefined;
  const att = (status: string, flag?: string, extra: Record<string, string> = {}) =>
    withQuery("/v1/command-centre/attendance", { date: a?.date, status, flag, ...extra });
  const wf = (params: Record<string, string>) => withQuery("/v1/command-centre/workforce", params);
  const groups = { fail: data.attention.filter((i) => i.severity === "fail"), warn: data.attention.filter((i) => i.severity === "warn"),
                   info: data.attention.filter((i) => i.severity === "info") };
  const drillFor = (i: Attention): (() => void) | null => {
    if (i.key.startsWith("conflict_")) return () => open(i.title, withQuery("/v1/command-centre/conflicts", { kind: i.key.slice(9).toUpperCase() }));
    if (!a) return null;
    const m: Record<string, [string, string?]> = { m1_absent: ["ABSENT"], m1_missing_punch: ["MISSING_PUNCH"], m1_late: ["", "LATE"] };
    const hit = m[i.key];
    return hit ? () => open(i.title, att(hit[0], hit[1])) : null;
  };

  return (
    <div className="command-centre cc2" ref={root}>
      {/* the same heading element in every state (loading, error, data), so it is not re-mounted when data arrives */}
      <h1 className="sr-only">Command Centre</h1>
      <section className="cc-today" aria-label="Today">
        <div className="cc-today-text">
          <p className="cc-title" aria-hidden="true">Command Centre</p>
          <p className="cc-when">{new Date().toLocaleDateString("en-IN", { weekday: "long", day: "2-digit", month: "short", year: "numeric" })}
            {" · "}updated {when(data.generated_at)}</p>
          <p className="cc-headline">{greeting()}{me ? `, ${me.display_name.split(" ")[0]}` : ""}. {headline}</p>
          <dl className="cc-today-facts">
            <div className="fact-main">
              <dt>Present now</dt>
              <dd>{bandToday && band.present_pct !== null && band.present_pct !== undefined ? `${band.present_pct}%` : "–"}
                <span>{bandToday ? `${band.counts.in_office + band.counts.left} of ${band.expected} punched in · HO, Plant, Pocket Sales` : "no punches for today yet"}</span></dd>
            </div>
            <div><dt>In office now</dt><dd>{bandToday ? band.counts.in_office : "–"}<span>punched in, not out</span></dd></div>
            <div><dt>Late today</dt><dd className={bandToday && band.late ? "tone-warn" : ""}>{bandToday ? band.late : "–"}<span>after {band?.late_after ?? "–"}</span></dd></div>
            <div><dt>Field Sales</dt><dd>{sl?.attendance_pct === null || !sl ? "–" : `${sl.attendance_pct}%`}<span>{sl ? `Bizom, ${fmtDate(sl.date)}` : "no Bizom day yet"}</span></dd></div>
            <div><dt>Emails waiting</dt><dd><Link to="/mail">{emails}</Link><span>for approval</span></dd></div>
          </dl>
          <div className="cc-today-tools">
            <span className={`cc-band-sync${band?.synced.attendance ? "" : " off"}`}>
              <span className="live-dot" aria-hidden="true" />
              {band?.synced.attendance ? `Pocket HRMS synced ${minutesAgo(band.synced.attendance)}` : "Waiting for the first Pocket HRMS sync"}
            </span>
            <button type="button" className="btn cc-ghost-dark btn-small" onClick={() => { reload(); bandApi.reload(); liveApi.reload(); }} disabled={loading}>
              {loading ? "Refreshing..." : "Refresh"}
            </button>
          </div>
        </div>
        <div className="cc-hive">
          <Hive cells={cells} label={`Attendance by ${hiveByLocation ? "location" : "HOD"}, ${liveHive ? "live today" : a ? fmtDate(a.date) : ""}: taller and greener is better`}
            onPick={pickCell} />
          <div className="cc-hive-key">
            <ul aria-label="Colour key">
              <li><i className="k-ok" />90% and above</li><li><i className="k-warn" />75 to 90%</li><li><i className="k-fail" />below 75%</li>
            </ul>
            <p>{hiveByLocation ? "Each cell is a location" : "Each cell is an HOD"}{liveHive ? ", live from Pocket HRMS" : a ? `, ${fmtDate(a.date)}` : ""}; taller is better. Click one to see its people.</p>
          </div>
        </div>
      </section>

      {flash && <div className="cc-flash" role="status"><span>{flash}</span><button type="button" className="link-btn" onClick={() => setFlash(null)}>Dismiss</button></div>}
      {error && <ErrorNotice error={error} />}

      <section className="cc-reveal panel cc-live" aria-labelledby="live-h">
        <div className="panel-head">
          <h2 id="live-h">{liveDay ? `Pocket HRMS, ${fmtDate(liveDay)}` : "Live today"}</h2>
          <span className="muted small">straight from Pocket HRMS · {liveDay ? "a past day" : "this panel refreshes every minute"}</span>
        </div>
        <LiveToday live={live} error={liveApi.error} scope={scope} setScope={setScope} group={liveGroup} setGroup={setLiveGroup} open={open}
          day={liveDay} setDay={setLiveDay} onSync={hasPermission("MANAGE_EMPLOYEES") ? syncNow : undefined} syncing={syncing}
          onEditPocketSales={() => setEditSales(true)} />
      </section>

      <section className="cc-reveal panel cc-hist" aria-labelledby="hist-h">
        <div className="panel-head"><h2 id="hist-h">Pocket HRMS history</h2><span className="muted small">any range up to 92 days, against the period before it</span></div>
        <PocketHistory key={salesVersion} open={open} openDay={openLiveDay} />
      </section>

      <section className="cc-reveal cc-pipe" aria-labelledby="pipe-h">
        <h2 id="pipe-h" className="cc-h2">Morning run</h2>
        <ol className="cc-stages">
          {stages.map((s) => {
            const spec = s.action ? ACTIONS[s.action] : undefined;
            const can = !!spec && hasPermission(spec.permission);
            return (
              <li key={s.key} className={`cc-stage st-${s.status}`}>
                <span className="cc-stage-state">{STAGE_WORD[s.status]}</span>
                <strong>{s.name}</strong>
                <p>{s.detail}</p>
                {s.at && <span className="cc-stage-at">Last {when(s.at)}</span>}
                <span className="cc-stage-do">
                  {can && (s.status === "fail" || s.status === "warn") && <button type="button" className="btn btn-small cc-go" onClick={() => setRunning(s)}>{s.action_label}</button>}
                  {!(can && (s.status === "fail" || s.status === "warn")) && <Link className="btn btn-ghost btn-small" to={s.link}>{spec ? "Open" : s.action_label}</Link>}
                  {s.key === "ho_job" && s.api_mode === false && s.status === "fail" && <Link className="small" to="/api-mode">Switch on API mode</Link>}
                </span>
              </li>
            );
          })}
        </ol>
      </section>

      <section className="cc-reveal panel cc-inbox" aria-labelledby="inbox-h">
        <div className="panel-head"><h2 id="inbox-h">Action inbox</h2><span className="muted small">{data.attention.length} item(s) · most urgent first</span></div>
        {data.attention.length === 0 ? <p className="muted">Nothing needs attention in the processed data.</p> : (
          (["fail", "warn", "info"] as const).map((sev) => groups[sev].length > 0 && (sev !== "info" || showInfo || (!groups.fail.length && !groups.warn.length)) && (
            <div key={sev} className="cc-inbox-group">
              <h3 className={`sev-h sev-${sev}`}>{SEV_WORD[sev]} <span>{groups[sev].length}</span></h3>
              <ul className="attention-list">
                {groups[sev].map((i) => {
                  const see = drillFor(i);
                  return (
                    <li key={i.key} className={`sev-${i.severity}`}>
                      <span className="att-count num">{i.count}</span>
                      <span className="att-body">
                        <strong>{i.title}</strong>
                        <span className="att-why">{i.rule}</span>
                        <span className="att-src">{i.source}{i.date ? ` · ${fmtDate(i.date)}` : ""}</span>
                      </span>
                      <span className="cc-inbox-do">
                        {see && <button type="button" className="btn btn-ghost btn-small" onClick={see}>See people</button>}
                        {!i.key.startsWith("conflict_") && <Link className="btn btn-ghost btn-small" to={i.link}>Open</Link>}
                      </span>
                    </li>
                  );
                })}
              </ul>
            </div>
          ))
        )}
        {groups.info.length > 0 && (groups.fail.length > 0 || groups.warn.length > 0) && (
          <button type="button" className="link-btn small" onClick={() => setShowInfo((v) => !v)} aria-expanded={showInfo}>
            {showInfo ? "Hide" : "Show"} {groups.info.length} item(s) for information</button>
        )}
      </section>

      <div className="cc-reveal cc-sides">
        <section className="panel" aria-labelledby="ho-h">
          <div className="panel-head">
            <div><h2 id="ho-h">Head Office and Plant</h2> <span className="cc-chip">Module 1</span>
              <span className="muted small">{a ? `${fmtDate(a.date)} · vs previous day` : "no day processed yet"}</span></div>
            <label className="cc-day">
              <span className="sr-only">Module 1 day</span>
              <select value={day} onChange={(e) => setDay(e.target.value)} aria-label="Day to show">
                <option value="">Latest processed day</option>
                {(data.days?.ho ?? []).map((d) => <option key={d} value={d}>{fmtDate(d)}</option>)}
              </select>
            </label>
          </div>
          {!a ? <Notice>No Head Office day processed yet.</Notice> : (
            <div className="kpis">
              <Kpi label="Attendance" value={a.attendance_pct} unit="%" decimals={1} delta={dl("attendance_pct", "up", " pts")}
                trend={a.trend.map((t) => t.attendance_pct)} hint="Opens analytics and forecast" onOpen={() => navigate("/analytics")} />
              <Kpi label="Present" value={a.present + a.on_duty + a.wfh} tone="ok" delta={dl("present", "up")} hint="incl. on duty and WFH"
                onOpen={() => open("Present", att("PRESENT"))} />
              <Kpi label="Absent" value={a.absent} tone={a.absent ? "fail" : undefined} delta={dl("absent", "down")} trend={a.trend.map((t) => t.absent)}
                onOpen={() => open("Absent", att("ABSENT"))} />
              <Kpi label="Missing punch" value={a.missing_punch} tone={a.missing_punch ? "warn" : undefined} delta={dl("missing_punch", "down")}
                onOpen={() => open("Missing punch", att("MISSING_PUNCH"))} />
              <Kpi label="Late" value={a.late} tone={a.late ? "warn" : undefined} delta={dl("late", "down")} onOpen={() => open("Late arrivals", att("", "LATE"))} />
              <Kpi label="Half day / leave" value={a.half_day + a.leave} onOpen={() => open("Half day", att("HALF_DAY"))} />
            </div>
          )}
        </section>
        <section className="panel" aria-labelledby="fs-h">
          <div className="panel-head"><h2 id="fs-h">Field Sales</h2><span className="muted small">{sl ? `${fmtDate(sl.date)} · Bizom` : "no Bizom day yet"}</span></div>
          {!sl ? <Notice>No Bizom day uploaded yet. <Link to="/sales/upload">Upload Bizom files</Link></Notice> : (
            <div className="kpis">
              <Kpi label="Attendance" value={sl.attendance_pct} unit="%" decimals={1} delta={sdl("attendance_pct", "up", " pts")}
                trend={st.map((t) => t.attendance_pct)} onOpen={() => navigate(`/sales/day?date=${sl.date}`)} />
              <Kpi label="Present" value={sl.present} tone="ok" delta={sdl("present", "up")} onOpen={() => navigate(`/sales/day?date=${sl.date}`)} />
              <Kpi label="Absent" value={sl.absent} tone={sl.absent ? "fail" : undefined} delta={sdl("absent", "down")} trend={st.map((t) => t.absent)}
                onOpen={() => navigate(`/sales/day?date=${sl.date}`)} />
              <Kpi label="Needs checking" value={sl.needs_checking} tone={sl.needs_checking ? "warn" : undefined} onOpen={() => navigate("/sales/cases")} />
              <Kpi label="Sales workforce" value={data.sales.sales_workforce_pocket} hint="Active in Pocket HRMS"
                onOpen={() => open("Sales workforce", wf({ category: "Sales" }))} />
              <Kpi label="Bizom reports" value={3 - sl.missing_reports.length} unit=" of 3" tone={sl.complete ? "ok" : "fail"}
                hint={sl.complete ? "complete" : `missing ${sl.missing_reports.join(", ")}`} onOpen={() => navigate("/sales/upload")} />
            </div>
          )}
        </section>
      </div>

      <section className="cc-reveal panel" aria-labelledby="bd-h">
        <div className="panel-head cc-bd-head">
          <h2 id="bd-h">Breakdown</h2>
          <div className="cc-tabs" role="tablist" aria-label="Break down by">
            {TABS.map(([k, l]) => <button key={k} type="button" role="tab" aria-selected={tab === k} className={tab === k ? "on" : ""} onClick={() => setTab(k)}>{l}</button>)}
          </div>
        </div>
        <Breakdown tab={tab} data={data} open={open} att={att} wf={wf} />
      </section>

      <section className="cc-reveal panel" aria-labelledby="ev-h">
        <div className="panel-head"><h2 id="ev-h">People</h2><span className="muted small">joiners, notice, leavers, anniversaries, holidays</span></div>
        <PeopleEvents />
      </section>

      <div className="cc-reveal">
        <ChartFrame title="Attendance trend" subtitle="Head Office (Module 1, processed days) and Field Sales (Bizom) on one % axis · click a day to open it"
          table={<DataTable rows={trend.dates.map((d, i) => ({ d, ho: trend.ho[i], fs: trend.fs[i] }))} rowKey={(r) => r.d} pageSize={10}
            columns={[{ header: "Day", render: (r) => fmtDate(r.d), value: (r) => r.d },
                      { header: "Head Office", render: (r) => (r.ho === null ? "–" : `${r.ho}%`), value: (r) => r.ho ?? -1 },
                      { header: "Field Sales", render: (r) => (r.fs === null ? "–" : `${r.fs}%`), value: (r) => r.fs ?? -1 }]} />}>
          {trend.dates.length > 1
            ? <MultiTrend dates={trend.dates} label="Attendance trend" unit="%"
                series={[{ name: "Head Office", values: trend.ho, color: SERIES[0] }, { name: "Field Sales", values: trend.fs, color: SERIES[1] }]}
                onSelect={(d) => { if ((data.days?.ho ?? []).includes(d)) { setDay(d); window.scrollTo({ top: 0, behavior: "smooth" }); } }} />
            : <p className="muted small">A trend appears after two processed days.</p>}
        </ChartFrame>
      </div>

      {drill && <DrillPanel drill={drill} onClose={() => setDrill(null)} />}
      {editSales && <PocketSalesDialog canEdit={hasPermission("MANAGE_SETTINGS")} onClose={() => setEditSales(false)}
        onSaved={() => { setEditSales(false); setFlash("Pocket Sales people saved."); setSalesVersion((v) => v + 1); liveApi.reload(); }} />}
      {running && <ConfirmRun stage={running} onClose={() => setRunning(null)} onDone={(m) => { setRunning(null); setFlash(m); reload(); }} />}
    </div>
  );
}

function Breakdown({ tab, data, open, att, wf }: {
  tab: Tab; data: Summary; open: (t: string, p: string) => void;
  att: (status: string, flag?: string, extra?: Record<string, string>) => string; wf: (p: Record<string, string>) => string;
}) {
  const a = data.attendance;
  if (tab === "department" || tab === "category") {
    const items = tab === "department" ? data.workforce.by_department : data.workforce.by_category;
    const label = tab === "department" ? "Department" : "Category";
    if (!items.length) return <p className="muted small">The Pocket HRMS employee master is not synchronised yet.</p>;
    const total = items.reduce((n, i) => n + i.count, 0);
    return (
      <>
        <p className="muted small">Active headcount from the Pocket HRMS employee master · {total} people · click a bar to see them</p>
        <ChartOrTable label={`Headcount by ${label.toLowerCase()}`}
          chart={<HBarList label={`Headcount by ${label.toLowerCase()}`} limit={15}
            onSelect={(r) => open(`${label}: ${r.label}`, wf({ [tab]: r.label }))}
            rows={items.map((i) => ({ label: i.name, value: i.count, display: `${i.count}`, sub: `${Math.round((1000 * i.count) / Math.max(1, total)) / 10}% of all` }))} />}
          table={<DataTable rows={items} rowKey={(i) => i.name} pageSize={15} exportName={`headcount-by-${tab}`} search={items.length > 15}
            columns={[{ header: label, render: (i) => <button type="button" className="link-btn" onClick={() => open(`${label}: ${i.name}`, wf({ [tab]: i.name }))}>{i.name}</button>, value: (i) => i.name },
                      { header: "People", render: (i) => i.count, value: (i) => i.count },
                      { header: "Share", render: (i) => `${Math.round((1000 * i.count) / Math.max(1, total)) / 10}%`, value: (i) => i.count }]} />} />
      </>
    );
  }
  if (!a) return <Notice>No Head Office day processed yet.</Notice>;
  const rows: GroupRow[] = tab === "hod"
    ? a.by_hod.map((h) => ({ name: h.name, employees: h.employees, tracked: h.employees, attendance_pct: h.attendance_pct, absent: -1, missing_punch: -1 }))
    : tab === "location" ? a.by_location ?? [] : a.by_manager ?? [];
  const key = tab === "hod" ? "hod" : tab === "location" ? "location" : "manager";
  const label = tab === "hod" ? "HOD" : tab === "location" ? "Location" : "Reporting manager";
  if (!rows.length) {
    return <p className="muted small">{tab === "location" ? "Locations come from the Pocket HRMS employee master: not synchronised yet."
      : "The routing master has no reporting managers for this day. Live today, above, groups by the reporting manager Pocket HRMS sends with each day's status."}</p>;
  }
  const cols: Column<GroupRow>[] = [
    { header: label, render: (r) => <button type="button" className="link-btn" onClick={() => open(`${label}: ${r.name}`, att("", undefined, { [key]: r.name }))}>{r.name}</button>, value: (r) => r.name },
    { header: "Employees", render: (r) => r.employees, value: (r) => r.employees },
    { header: "Attendance", render: (r) => <span className="cc-pct"><span className="cc-pct-bar"><span style={{ width: `${r.attendance_pct ?? 0}%` }}
      className={r.attendance_pct === null ? "" : r.attendance_pct >= 90 ? "ok" : r.attendance_pct >= 75 ? "warn" : "fail"} /></span>
      {r.attendance_pct === null ? "—" : `${r.attendance_pct}%`}</span>, value: (r) => r.attendance_pct ?? -1 },
  ];
  if (tab !== "hod") {
    cols.push({ header: "Absent", render: (r) => r.absent, value: (r) => r.absent },
              { header: "Missing punch", render: (r) => r.missing_punch, value: (r) => r.missing_punch });
  }
  return (
    <>
      <p className="muted small">{fmtDate(a.date)} · lowest attendance first · click a name to see the people</p>
      <ChartOrTable label={`Attendance by ${label}`}
        chart={<HBarList label={`Attendance by ${label}, ${fmtDate(a.date)}`} max={100} limit={15} refs={[{ value: 75, label: "75%" }, { value: 90, label: "90%" }]}
          onSelect={(r) => open(`${label}: ${r.label}`, att("", undefined, { [key]: r.label }))}
          rows={rows.map((r) => ({ label: r.name, value: r.attendance_pct ?? 0, display: r.attendance_pct === null ? "–" : `${r.attendance_pct}%`,
            sub: `${r.employees} people${r.absent > 0 ? ` · ${r.absent} absent` : ""}${r.missing_punch > 0 ? ` · ${r.missing_punch} missing punch` : ""}` }))} />}
        table={<DataTable rows={rows} rowKey={(r) => r.name} pageSize={10} columns={cols} search={rows.length > 10} exportName={`attendance-by-${tab}`} />} />
    </>
  );
}
