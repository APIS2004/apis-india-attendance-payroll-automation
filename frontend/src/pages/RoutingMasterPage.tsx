// Routing master: who receives whose attendance, per module, live from the staff lists and settings (GET /v1/routing/map).
// Same structure for Head Office and Field Sales: at a glance, the rules in order, every recipient with the people in
// their email, the people in no email and why, and the data HR has to fix. Head Office keeps its employee editor as a view.
import { useMemo, useRef, useState, type KeyboardEvent, type ReactNode } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { useApi } from "../api/useApi";
import { Badge, DataTable, ErrorNotice, Loading, Notice, PageHeader, type BadgeKind } from "../components/ui";
import { formatDate } from "../format";
import { EmployeesPage } from "./EmployeesPage";

type Module = "HO" | "FS";
interface Person { code: string; name: string; group: string; head: string; joined: string | null; notes: string }
interface Recipient { key: string; name: string; role: string; to: string[]; cc: string[]; bcc: string[]; status: string; note: string | null; people: Person[] }
interface Glance {
  staff_active: number; staff_left: number; recipients: number; emails_per_day: number; who_gets_email: string;
  daily_subject: string; monthly_subject: string; always_cc: string[]; always_bcc: string[]; director_email: string; hr_email: string;
  mode: string; approval_required: boolean; auto_send: boolean; waits_for: string | null; sender: string | null;
}
export interface RoutingMap {
  module: Module; glance: Glance;
  rules: { n: number; key: string; rule: string; result: string; people: number }[];
  notes: string[]; counting: { label: string; value: string }[];
  recipients: Recipient[];
  not_in_email: { code: string; name: string; group: string; reason: string }[];
  to_fix: { code: string; name: string; issue: string; detail: string }[];
  change: { what: string; where: string; link?: string }[];
}

const MODULE: Record<Module, { name: string; staff: string; group: string }> = {
  HO: { name: "Head Office (Module 1)", staff: "Employee master", group: "Department" },
  FS: { name: "Field Sales (Module 2)", staff: "Field Sales staff list", group: "Designation · zone" },
};
const STATUS: Record<string, { label: string; kind: BadgeKind }> = {
  OK: { label: "Sending", kind: "ok" }, HELD: { label: "Held", kind: "fail" }, DISABLED: { label: "Off", kind: "warn" },
};
const list = (a: string[]) => (a.length ? a.join(", ") : "–");
const issueText = (s: string) => s.replace(/_/g, " ").toLowerCase().replace(/^./, (c) => c.toUpperCase());

/** In-page views as an accessible tab list: arrow keys / Home / End move between tabs, the view is kept in the address. */
function Tabs({ tabs, value, onChange, label }: { tabs: { key: string; label: ReactNode }[]; value: string; onChange: (k: string) => void; label: string }) {
  const refs = useRef<(HTMLButtonElement | null)[]>([]);
  const at = tabs.findIndex((t) => t.key === value);
  const move = (e: KeyboardEvent, i: number) => {
    const n = tabs.length;
    const next = e.key === "ArrowRight" ? (i + 1) % n : e.key === "ArrowLeft" ? (i - 1 + n) % n : e.key === "Home" ? 0 : e.key === "End" ? n - 1 : -1;
    if (next < 0) return;
    e.preventDefault();
    onChange(tabs[next]!.key);
    refs.current[next]?.focus();
  };
  return (
    <div className="rm-tabs" role="tablist" aria-label={label}>
      {tabs.map((t, i) => (
        <button key={t.key} ref={(el) => { refs.current[i] = el; }} type="button" role="tab" id={`rm-tab-${t.key}`}
          aria-selected={i === at} aria-controls="rm-panel" tabIndex={i === at ? 0 : -1}
          className={i === at ? "on" : undefined} onClick={() => onChange(t.key)} onKeyDown={(e) => move(e, i)}>{t.label}</button>
      ))}
    </div>
  );
}

function Overview({ m }: { m: RoutingMap }) {
  const g = m.glance;
  const facts: [string, ReactNode][] = [
    ["Staff list", `${MODULE[m.module].staff}: ${g.staff_active} active, ${g.staff_left} left`],
    ["Who gets an email", g.who_gets_email],
    ["Emails per day", `${g.emails_per_day} (one per recipient)`],
    ["Daily subject", <code key="d">{g.daily_subject}</code>],
    ["Month-end subject", <code key="m">{g.monthly_subject}</code>],
    ["Always CC", list(g.always_cc)],
    ["Always BCC", list(g.always_bcc)],
    ["Director / HR emails", `Director ${g.director_email} · HR ${g.hr_email}`],
    ["Sending", `Mode ${g.mode}; ${g.approval_required ? "approval required" : g.auto_send ? "auto send on" : "auto send off"}${g.waits_for ? `; waits for ${g.waits_for}` : ""}`],
  ];
  if (g.sender) facts.push(["Sender", g.sender]);
  return (
    <div className="rm-overview">
      <section className="card" aria-labelledby="rm-glance">
        <h2 id="rm-glance" className="rm-h">At a glance</h2>
        <dl className="rm-facts">{facts.map(([k, v]) => <div key={k}><dt>{k}</dt><dd>{v}</dd></div>)}</dl>
        <p className="muted small">The same rules apply to the daily and month-end emails: a recipient's month-end covers the same people as their daily email.</p>
      </section>
      <section className="card" aria-labelledby="rm-rules">
        <h2 id="rm-rules" className="rm-h">Routing rules <span className="rm-sub">in the order they are applied</span></h2>
        <ol className="rm-rules">
          {m.rules.map((r) => (
            <li key={r.key}>
              <span className="rm-n" aria-hidden="true">{r.n}</span>
              <span className="rm-rule"><strong>{r.rule}</strong><span>{r.result}</span></span>
              <span className={`rm-count${r.people ? "" : " zero"}`}>{r.people} {r.people === 1 ? "person" : "people"}</span>
            </li>
          ))}
        </ol>
        <ul className="rm-notes">{m.notes.map((n) => <li key={n}>{n}</li>)}</ul>
        <h3 className="rm-h3">Counting rules <span className="rm-sub">decide who appears, not who receives</span></h3>
        <dl className="rm-facts compact">{m.counting.map((c) => <div key={c.label}><dt>{c.label}</dt><dd>{c.value}</dd></div>)}</dl>
      </section>
      <section className="card" aria-labelledby="rm-change">
        <h2 id="rm-change" className="rm-h">How to change the routing</h2>
        <dl className="rm-facts">{m.change.map((c) => (
          <div key={c.what}><dt>{c.what}</dt><dd>{c.link ? <Link to={c.link}>{c.where}</Link> : c.where}</dd></div>))}</dl>
        <p className="muted small">Every change applies from the next prepared email. Emails already sent are not changed.</p>
      </section>
    </div>
  );
}

function Recipients({ m }: { m: RoutingMap }) {
  const [q, setQ] = useState("");
  const [open, setOpen] = useState<string | null>(null);
  const term = q.trim().toLowerCase();
  const hit = (p: Person) => !term || `${p.code} ${p.name}`.toLowerCase().includes(term);
  const shown = useMemo(() => m.recipients
    .map((r) => ({ r, people: r.people.filter(hit), self: !term || `${r.name} ${r.to.join(" ")}`.toLowerCase().includes(term) }))
    .filter((x) => x.self || x.people.length), [m, term]);   // eslint-disable-line react-hooks/exhaustive-deps
  const total = m.recipients.reduce((n, r) => n + r.people.length, 0);
  return (
    <section className="card" aria-labelledby="rm-recips">
      <div className="rm-head">
        <h2 id="rm-recips" className="rm-h">{m.recipients.length} {m.recipients.length === 1 ? "recipient" : "recipients"} <span className="rm-sub">{total} {total === 1 ? "person" : "people"} in emails</span></h2>
        <input type="search" className="rm-search" aria-label="Find a recipient or an employee" placeholder="Find a recipient, employee name or code"
          value={q} onChange={(e) => setQ(e.target.value)} />
      </div>
      {shown.length === 0 && <p className="muted">Nobody matches.</p>}
      <ul className="rm-recipients">
        {shown.map(({ r, people, self }) => {
          const st = STATUS[r.status] ?? { label: r.status, kind: "info" as BadgeKind };
          const expanded = open === r.key || (!!term && !self);
          const rows = self ? r.people : people;
          return (
            <li key={r.key} className={expanded ? "open" : undefined}>
              <button type="button" className="rm-recipient" aria-expanded={expanded} aria-controls={`rm-p-${r.key}`}
                onClick={() => setOpen(open === r.key ? null : r.key)}>
                <span className="rm-who"><strong>{r.name}</strong><span className="muted small">{r.role}</span></span>
                <span className="rm-addr"><span><b>To</b> {list(r.to)}</span><span><b>CC</b> {list(r.cc)}</span><span><b>BCC</b> {list(r.bcc)}</span></span>
                <span className="rm-ppl">{r.people.length ? `${r.people.length} people` : r.note ?? ""}</span>
                <Badge kind={st.kind}>{st.label}</Badge>
              </button>
              {expanded && (
                <div id={`rm-p-${r.key}`} className="rm-people">
                  {r.note && r.status !== "OK" && <Notice kind={st.kind}>{r.note}</Notice>}
                  {rows.length > 0 && (
                    <DataTable rows={rows} rowKey={(p) => p.code} exportName={`routing-${m.module}-${r.name}`} pageSize={50} columns={[
                      { header: "Code", render: (p) => p.code },
                      { header: "Name", render: (p) => <strong>{p.name}</strong>, value: (p) => p.name },
                      { header: MODULE[m.module].group, render: (p) => p.group },
                      { header: "HOD", render: (p) => p.head },
                      { header: "Joined", render: (p) => (p.joined ? formatDate(p.joined) : ""), value: (p) => p.joined ?? "" },
                      { header: "Notes", render: (p) => p.notes },
                    ]} />
                  )}
                </div>
              )}
            </li>
          );
        })}
      </ul>
    </section>
  );
}

export function RoutingMaster({ module }: { module: Module }) {
  const map = useApi<RoutingMap>(`/v1/routing/map?module=${module}`);
  const [params, setParams] = useSearchParams();
  // an unexpected answer never breaks the page: it is reported like an error
  const valid = (d: RoutingMap | null): d is RoutingMap => !!d && typeof d === "object" && !!d.glance && Array.isArray(d.recipients)
    && Array.isArray(d.rules) && Array.isArray(d.not_in_email) && Array.isArray(d.to_fix);
  const m = valid(map.data) ? map.data : null;
  const odd = !!map.data && !m;
  const tabs = [
    { key: "overview", label: "Overview" },
    { key: "recipients", label: <>Recipients{m && <span className="rm-tab-n">{m.recipients.length}</span>}</> },
    { key: "missing", label: <>Not in any email{m && <span className="rm-tab-n">{m.not_in_email.length}</span>}</> },
    { key: "fix", label: <>Data to fix{m && <span className={`rm-tab-n${m.to_fix.length ? " bad" : ""}`}>{m.to_fix.length}</span>}</> },
    ...(module === "HO" ? [{ key: "employees", label: "Employees" }] : []),
  ];
  const view = tabs.some((t) => t.key === params.get("view")) ? params.get("view")! : "overview";
  const setView = (v: string) => { const next = new URLSearchParams(params); if (v === "overview") next.delete("view"); else next.set("view", v); setParams(next, { replace: true }); };

  return (
    <>
      <PageHeader title="Routing master" subtitle={`${MODULE[module].name} · who receives whose attendance, live from the ${MODULE[module].staff.toLowerCase()} and settings`} />
      {m && (
        <div className="rm-strip" role="list" aria-label="Routing at a glance">
          <div role="listitem"><span>Active staff</span><strong>{m.glance.staff_active}</strong></div>
          <div role="listitem"><span>Recipients</span><strong>{m.glance.recipients}</strong></div>
          <div role="listitem"><span>Emails per day</span><strong>{m.glance.emails_per_day}</strong></div>
          <div role="listitem"><span>Not in any email</span><strong>{m.not_in_email.length}</strong></div>
          <div role="listitem"><span>Data to fix</span><strong className={m.to_fix.length ? "bad" : undefined}>{m.to_fix.length}</strong></div>
        </div>
      )}
      <Tabs tabs={tabs} value={view} onChange={setView} label="Routing master views" />
      <div id="rm-panel" role="tabpanel" aria-labelledby={`rm-tab-${view}`}>
        {view === "employees" ? <EmployeesPage embedded /> : (
          <>
            {map.error && <ErrorNotice error={map.error} />}
            {odd && <Notice kind="warn">The routing could not be read from the server's answer. Reload the page; if it stays, tell IT.</Notice>}
            {map.loading && !m && <Loading lines={6} />}
            {m && view === "overview" && <Overview m={m} />}
            {m && view === "recipients" && <Recipients m={m} />}
            {m && view === "missing" && (
              <section className="card">
                <DataTable rows={m.not_in_email} rowKey={(x) => x.code} search exportName={`routing-${module}-not-in-email`}
                  empty="Everyone in scope is in an email." columns={[
                    { header: "Code", render: (x) => x.code },
                    { header: "Name", render: (x) => <strong>{x.name}</strong>, value: (x) => x.name },
                    { header: MODULE[module].group, render: (x) => x.group },
                    { header: "Reason", render: (x) => x.reason },
                  ]} />
              </section>
            )}
            {m && view === "fix" && (
              <section className="card">
                {m.to_fix.length === 0 ? <Notice kind="ok">Nothing to fix: every record can be routed.</Notice> : (
                  <DataTable rows={m.to_fix} rowKey={(x) => `${x.code}-${x.issue}-${x.name}`} exportName={`routing-${module}-to-fix`} columns={[
                    { header: "Code", render: (x) => x.code || "–" },
                    { header: "Name", render: (x) => <strong>{x.name}</strong>, value: (x) => x.name },
                    { header: "Issue", render: (x) => <Badge kind="fail">{issueText(x.issue)}</Badge>, value: (x) => x.issue },
                    { header: "Detail", render: (x) => x.detail },
                  ]} />
                )}
              </section>
            )}
          </>
        )}
      </div>
    </>
  );
}

export const HoRoutingMasterPage = () => <RoutingMaster module="HO" />;
export const FsRoutingMasterPage = () => <RoutingMaster module="FS" />;
