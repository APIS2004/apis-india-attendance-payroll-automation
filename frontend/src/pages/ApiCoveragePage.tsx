// API mode (Pocket HRMS): live state of every Pocket HRMS feed and of the attendance inputs, nothing else.
// Sources: GET /v1/sync-centre (feeds, last runs) and GET /v1/api-mode/coverage (mode, inputs). Refreshed every 30 s
// while the tab is visible; the manual sync needs MANAGE_EMPLOYEES and a configured token.
import { useCallback, useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { api } from "../api/client";
import { useAction, useApi } from "../api/useApi";
import { useAuth } from "../auth/AuthContext";
import { ActionMessages, Badge, ErrorNotice, Loading, Notice, PageHeader, type BadgeKind } from "../components/ui";
import { formatDateTime } from "../format";

interface Run {
  id: number; status: string; started_at: string | null; finished_at: string | null; seconds: number | null; fetched: number;
  inserted: number; updated: number; unchanged: number; rejected: number; error_kind: string | null; error: string | null;
  triggered_by: string; sync_type?: string; target_from: string | null; target_to: string | null;
}
interface Feed { label: string; core?: boolean; status: string; next_due: string | null; last_run: Run | null; last_success: Run | null }
interface Sync { token_configured: boolean; schedule: string; apis: Record<string, Feed>; history: Run[] }

type InputStatus = "API" | "PARTIAL" | "MANUAL" | "MISSING";
interface Input { key: string; need: string; source: string; status: InputStatus; have: number | null; of: number | null; pct: number | null }
interface Coverage {
  generated_at: string; rows: Input[]; summary: Record<InputStatus, number>;
  readiness: { mode: string; ready: boolean; blockers: string[]; still_manual: string[] };
}

const REFRESH_MS = 30_000;
const MODE: Record<string, { label: string; kind: BadgeKind }> = {
  off: { label: "Off · files only", kind: "info" },
  parallel: { label: "Parallel run", kind: "warn" },
  on: { label: "On · built from Pocket HRMS", kind: "ok" },
};
const FEED: Record<string, { label: string; kind: BadgeKind }> = {
  SUCCESS: { label: "OK", kind: "ok" }, FAILED: { label: "Failed", kind: "fail" }, RUNNING: { label: "Running", kind: "info" },
  NEVER_RUN: { label: "Never run", kind: "warn" }, NOT_SET_UP: { label: "Not set up", kind: "warn" },
};
const INPUT: Record<InputStatus, { label: string; kind: BadgeKind }> = {
  API: { label: "From API", kind: "ok" }, PARTIAL: { label: "Incomplete", kind: "warn" },
  MANUAL: { label: "Manual", kind: "info" }, MISSING: { label: "Missing", kind: "fail" },
};
const n = (v: number) => v.toLocaleString("en-IN");

/** "3 min ago", "2 h ago", or the date for anything older than a day. */
export function ago(iso: string | null | undefined, now: number): string {
  if (!iso) return "never";
  const s = Math.round((now - new Date(iso).getTime()) / 1000);
  if (s < 0) return `in ${s > -3600 ? `${Math.ceil(-s / 60)} min` : `${Math.round(-s / 3600)} h`}`;
  if (s < 60) return "just now";
  if (s < 3600) return `${Math.floor(s / 60)} min ago`;
  if (s < 86400) return `${Math.floor(s / 3600)} h ago`;
  return formatDateTime(iso);
}

/** Re-runs `tick` every `ms` while the browser tab is visible, and once on coming back to it. */
function usePolling(tick: () => void, ms: number) {
  useEffect(() => {
    const t = setInterval(() => { if (!document.hidden) tick(); }, ms);
    const back = () => { if (!document.hidden) tick(); };
    document.addEventListener("visibilitychange", back);
    return () => { clearInterval(t); document.removeEventListener("visibilitychange", back); };
  }, [tick, ms]);
}

export function ApiCoveragePage() {
  const sync = useApi<Sync>("/v1/sync-centre?limit=6");
  const cov = useApi<Coverage>("/v1/api-mode/coverage");
  const { hasPermission } = useAuth();
  const { busy, error: actError, message, run } = useAction();
  const [now, setNow] = useState(() => Date.now());
  const [checked, setChecked] = useState(() => Date.now());
  const reloadSync = sync.reload;
  const reloadCov = cov.reload;
  const refresh = useCallback(() => { reloadSync(); reloadCov(); setChecked(Date.now()); }, [reloadSync, reloadCov]);
  usePolling(refresh, REFRESH_MS);
  useEffect(() => { const t = setInterval(() => setNow(Date.now()), 15_000); return () => clearInterval(t); }, []);

  const s = sync.data;
  const c = cov.data;
  const feeds = s ? Object.entries(s.apis) : [];
  const healthy = feeds.filter(([, f]) => f.status === "SUCCESS").length;
  const failed = feeds.filter(([, f]) => f.status === "FAILED");
  const lastFetch = feeds.map(([, f]) => f.last_success?.finished_at).filter((x): x is string => !!x).sort().at(-1) ?? null;
  const received = feeds.reduce((t, [, f]) => t + (f.last_success?.fetched ?? 0), 0);
  const canSync = hasPermission("MANAGE_EMPLOYEES") && !!s?.token_configured;
  const mode = c ? MODE[c.readiness.mode] ?? { label: c.readiness.mode, kind: "info" as BadgeKind } : null;

  async function syncNow() {
    const res = await run(() => api.post<{ status: string }>("/v1/staff/sync", {}),
      (r) => (r.status === "SUCCESS" ? "Sync finished." : "Sync finished with errors: see the feeds below."));
    if (res) refresh();
  }

  return (
    <div className="apimode">
      <PageHeader title="API mode (Pocket HRMS)"
        subtitle={<span className="live-line"><span className={`live-dot${sync.error ? " off" : ""}`} aria-hidden="true" />
          {sync.error ? "Not reachable" : "Live"} · checked {ago(new Date(checked).toISOString(), now)}{s ? ` · ${s.schedule}` : ""}</span>}
        actions={<>
          <Link className="btn btn-ghost btn-small" to="/api-mode/settings">Settings</Link>
          {canSync && <button type="button" className="btn btn-primary btn-small" disabled={busy} onClick={() => void syncNow()}>
            {busy ? "Syncing…" : "Sync now"}</button>}
        </>} />
      <ActionMessages error={actError} message={message} />
      {sync.error && <ErrorNotice error={sync.error} />}
      {sync.loading && !s && <Loading lines={4} />}
      {s && !s.token_configured && (
        <Notice kind="warn">The Pocket HRMS token is not set on this server, so nothing is fetched.</Notice>
      )}

      {s && (
        <div className="am-stats" role="list" aria-label="Pocket HRMS at a glance">
          <div className="am-stat" role="listitem"><span>Mode</span>
            <strong>{mode ? <Badge kind={mode.kind}>{mode.label}</Badge> : "—"}</strong></div>
          <div className="am-stat" role="listitem"><span>Feeds OK</span>
            <strong className={failed.length ? "bad" : undefined}>{healthy} of {feeds.length}</strong></div>
          <div className="am-stat" role="listitem"><span>Last fetch</span>
            <strong title={lastFetch ? formatDateTime(lastFetch) : undefined}>{ago(lastFetch, now)}</strong></div>
          <div className="am-stat" role="listitem"><span>Records in last fetches</span><strong>{n(received)}</strong></div>
        </div>
      )}

      {failed.map(([k, f]) => (
        <Notice key={k} kind={f.core === false ? "warn" : "fail"}>
          {f.label}: {f.last_run?.error_kind ?? "error"}{f.last_run?.error ? ` - ${f.last_run.error}` : ""}
        </Notice>
      ))}

      {s && (
        <section className="card am-card" aria-labelledby="am-feeds">
          <h2 id="am-feeds" className="am-title">Feeds</h2>
          <div className="table-wrap">
            <table className="data-table">
              <thead><tr><th scope="col">Feed</th><th scope="col">Status</th><th scope="col">Last fetch</th>
                <th scope="col" className="num">Received</th><th scope="col" className="num">New / updated</th><th scope="col">Next</th></tr></thead>
              <tbody>
                {feeds.map(([k, f]) => {
                  const ok = f.last_success;
                  const st = FEED[f.status] ?? { label: f.status.toLowerCase(), kind: "info" as BadgeKind };
                  return (
                    <tr key={k}>
                      <th scope="row">{f.label}</th>
                      <td><Badge kind={st.kind}>{st.label}</Badge></td>
                      <td title={ok?.finished_at ? formatDateTime(ok.finished_at) : undefined}>{ago(ok?.finished_at, now)}</td>
                      <td className="num">{ok ? n(ok.fetched) : "—"}</td>
                      <td className="num">{ok ? `${n(ok.inserted)} / ${n(ok.updated)}` : "—"}</td>
                      <td className="muted">{f.next_due ? ago(f.next_due, now) : "—"}</td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </section>
      )}

      {cov.error && <ErrorNotice error={cov.error} />}
      {c && (
        <section className="card am-card" aria-labelledby="am-inputs">
          <h2 id="am-inputs" className="am-title">Attendance inputs
            <span className="am-sum">{c.summary.API} from API · {c.summary.PARTIAL} incomplete · {c.summary.MANUAL} manual · {c.summary.MISSING} missing</span>
          </h2>
          {!c.readiness.ready && c.readiness.blockers.length > 0 && (
            <Notice kind="info">Before switching API mode on: {c.readiness.blockers.join(" · ")}</Notice>
          )}
          <ul className="am-inputs">
            {c.rows.map((r) => (
              <li key={r.key}>
                <span className="am-in-name">{r.need}<span className="muted small"> · {r.source}</span></span>
                {r.pct !== null && <span className="cov-bar" aria-hidden="true"><span style={{ width: `${Math.min(100, r.pct)}%` }} /></span>}
                <span className="num small">{r.have !== null && r.of !== null ? `${n(r.have)} / ${n(r.of)}` : ""}</span>
                <Badge kind={INPUT[r.status].kind}>{INPUT[r.status].label}</Badge>
              </li>
            ))}
          </ul>
        </section>
      )}

      {s && s.history.length > 0 && (
        <section className="card am-card" aria-labelledby="am-runs">
          <h2 id="am-runs" className="am-title">Latest runs</h2>
          <ol className="am-runs">
            {s.history.map((r) => (
              <li key={r.id}>
                <Badge kind={FEED[r.status]?.kind ?? "info"}>{FEED[r.status]?.label ?? r.status.toLowerCase()}</Badge>
                <span>{(r.sync_type ?? "SYNC").replace(/_/g, " ").toLowerCase()}</span>
                <span className="num muted">{n(r.fetched)} received</span>
                <span className="muted" title={r.started_at ? formatDateTime(r.started_at) : undefined}>{ago(r.started_at, now)} · {r.triggered_by}</span>
              </li>
            ))}
          </ol>
        </section>
      )}
    </div>
  );
}
