// Module 1 API mode (P13): HR maps Pocket HRMS values to Module 1 meanings, compares an API-built day with the uploaded
// day (parallel run), switches the mode, and builds a day from Pocket HRMS. Nothing is mapped automatically.
import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { api } from "../api/client";
import { useAction, useApi, withQuery } from "../api/useApi";
import { useAuth } from "../auth/AuthContext";
import { ActionMessages, Badge, Card, DataTable, ErrorNotice, Field, KpiCard, Loading, Notice, PageHeader, Toolbar } from "../components/ui";

interface Target { kind: string; code: string | null }
interface Kind { value: string; label: string; needs_code: boolean; application_only: boolean }
interface ApiModeState {
  mode: "off" | "parallel" | "on"; status_map: Record<string, Target>; apply_map: Record<string, Target>; categories: string[];
  updated_by: string | null; kinds: Kind[]; seen: { status: Record<string, number>; apply_type: Record<string, number>; since: string };
  unmapped: { status: string[]; apply_type: string[] }; pocket_categories: string[]; file_categories: string[];
  last_file_day: string | null; on_duty_code: string | null; wfh_code: string | null;
}
interface CompareItem { code: string; name: string; kind: string; file_status: string | null; api_status: string | null;
  file_late: number | null; api_late: number | null; pocket_status: string | null; pocket_application: string | null }
interface Compare { date: string; counts: Record<string, number>; compared: number; agreement_pct: number | null; items: CompareItem[];
  build: { rows?: number; applications_applied?: number; pending_applications: { code: string; application: string; status: string }[] };
  file_employees: number; api_employees: number }

const KIND_TEXT: Record<string, string> = { STATUS_DIFFERS: "Status differs", LATE_DIFFERS: "Late minutes differ",
  ONLY_IN_FILE: "Only in the uploaded file", ONLY_IN_API: "Only in Pocket HRMS" };
const label = (s: string | null) => (s ? s.replace(/_/g, " ").toLowerCase() : "—");
const yesterday = () => new Date(Date.now() + 5.5 * 3600 * 1000 - 86400 * 1000).toISOString().slice(0, 10);

function MapTable({ values, map, kinds, application, editable, onChange }: {
  values: Record<string, number>; map: Record<string, Target>; kinds: Kind[]; application: boolean; editable: boolean;
  onChange: (value: string, t: Target | null) => void;
}) {
  const rows = Object.entries(values).map(([value, n]) => ({ value, n }));
  return (
    <DataTable rows={rows} rowKey={(r) => r.value} pageSize={30} empty="No values seen yet - sync day status first." columns={[
      { header: "Pocket HRMS value", render: (r) => <code>{r.value}</code>, value: (r) => r.value },
      { header: "Records (45 days)", render: (r) => r.n, value: (r) => r.n },
      { header: "Module 1 meaning", sortable: false, render: (r) => {
        const t = map[r.value];
        const k = kinds.find((x) => x.value === t?.kind);
        return editable ? (
          <span className="inline-fields">
            <select aria-label={`Meaning of ${r.value}`} value={t?.kind ?? ""}
              onChange={(e) => onChange(r.value, e.target.value ? { kind: e.target.value, code: t?.code ?? null } : null)}>
              <option value="">— not mapped —</option>
              {kinds.filter((x) => application || !x.application_only).map((x) => <option key={x.value} value={x.value}>{x.label}</option>)}
            </select>
            {k?.needs_code && <input aria-label={`Leave code for ${r.value}`} size={5} placeholder="PL" value={t?.code ?? ""}
              onChange={(e) => onChange(r.value, { kind: t!.kind, code: e.target.value.toUpperCase() })} />}
          </span>
        ) : t ? `${k?.label ?? t.kind}${t.code ? ` (${t.code})` : ""}` : <Badge kind="warn">not mapped</Badge>;
      } },
    ]} />
  );
}

interface Refetch { status: "SUCCESS" | "FAILED" | "BUSY" | "NOT_CONFIGURED"; from: string; records?: number; error?: string | null }

export function refetchNote(r: Refetch | null | undefined): string {
  if (!r) return "";
  return {
    SUCCESS: `Re-fetched ${r.from} from Pocket HRMS (${r.records ?? 0} records).`,
    FAILED: `Re-fetching ${r.from} from Pocket HRMS failed${r.error ? `: ${r.error}` : ""}.`,
    BUSY: "Another Pocket HRMS sync is running; the day was not re-fetched. Try again in a minute.",
    NOT_CONFIGURED: "The Pocket HRMS token is not configured; the day was not re-fetched.",
  }[r.status];
}

export function ApiModePage() {
  const state = useApi<ApiModeState>("/v1/api-mode");
  const { hasPermission } = useAuth();
  const canEdit = hasPermission("MANAGE_SETTINGS");
  const canBuild = hasPermission("UPLOAD_AND_SEND");
  const { busy, error, message, run } = useAction();
  const [draft, setDraft] = useState<Pick<ApiModeState, "mode" | "status_map" | "apply_map" | "categories"> | null>(null);
  const [day, setDay] = useState(yesterday());
  const [cmpDay, setCmpDay] = useState<string | null>(null);
  const cmp = useApi<Compare>(cmpDay ? withQuery("/v1/api-mode/compare", { day: cmpDay }) : null);
  const d = state.data;
  useEffect(() => {
    if (d) setDraft({ mode: d.mode, status_map: d.status_map, apply_map: d.apply_map, categories: d.categories });
  }, [d]);

  async function save() {
    if (!draft) return;
    const ok = await run(() => api.put("/v1/api-mode", draft), "API mode settings saved.");
    if (ok) state.reload();
  }
  async function build() {
    await run(() => api.post<{ employees: number; emails: number; note: string | null; refetch: Refetch | null }>("/v1/api-mode/build", { day }),
      (r) => `Day built from Pocket HRMS: ${r.employees} employees. ${r.note ?? ""} ${refetchNote(r.refetch)}`.trim());
  }
  async function refetchDay() {
    const ok = await run(() => api.post<Refetch>("/v1/api-mode/refetch", { day }), (r) => refetchNote(r));
    if (ok) { setCmpDay(day); cmp.reload(); }
  }
  const setMap = (which: "status_map" | "apply_map") => (value: string, t: Target | null) => {
    if (!draft) return;
    const next = { ...draft[which] };
    if (t) next[value] = t; else delete next[value];
    setDraft({ ...draft, [which]: next });
  };
  const unmapped = d && draft ? [...Object.keys(d.seen.status).filter((v) => !draft.status_map[v]),
    ...Object.keys(d.seen.apply_type).filter((v) => !draft.apply_map[v])] : [];

  return (
    <>
      <PageHeader title="API mode settings" subtitle="Map Pocket HRMS values, compare with uploaded days, and build HO/Plant days from Pocket HRMS"
        actions={<Link className="btn btn-ghost btn-small" to="/api-mode">Back to API coverage</Link>} />
      <Notice kind="info">Nothing is mapped automatically. You choose what each Pocket HRMS value means for Module 1; a day that
        contains a value you have not mapped is not built. Only <strong>approved</strong> applications are applied. The
        <strong> Permission Report is still uploaded</strong> (Pocket HRMS has no permission data in its APIs). In API mode the
        emails always wait on “Approve emails”.</Notice>
      <ActionMessages error={error} message={message} />
      {state.error && <ErrorNotice error={state.error} />}
      {state.loading && !d && <Loading lines={5} />}
      {d && draft && (
        <>
          <Card title="1. Mode" actions={canEdit ? <button type="button" className="btn btn-primary btn-small" disabled={busy} onClick={() => void save()}>Save</button> : undefined}>
            <div className="seg" role="radiogroup" aria-label="API mode">
              {(["off", "parallel", "on"] as const).map((m) => (
                <button key={m} type="button" role="radio" aria-checked={draft.mode === m} className={draft.mode === m ? "on" : ""}
                  disabled={!canEdit} onClick={() => setDraft({ ...draft, mode: m })}>
                  {m === "off" ? "Off (files only)" : m === "parallel" ? "Parallel run (compare only)" : "On (build from Pocket HRMS)"}</button>
              ))}
            </div>
            <p className="muted small">Off: today's behaviour. Parallel run: compare API days with uploaded days below; nothing changes.
              On: build days from Pocket HRMS; uploading files stays possible as a fallback. {d.updated_by ? `Last changed by ${d.updated_by}.` : ""}</p>
            {unmapped.length > 0 && <Notice kind="warn">{unmapped.length} value(s) are not mapped yet; API mode cannot be switched on until they are.</Notice>}
            <Field label="Categories to include" hint={`empty = everyone in the Pocket HRMS day status${d.file_categories.length ? `; the last uploaded day had: ${d.file_categories.join(", ")}` : ""}`}>
              <select multiple disabled={!canEdit} value={draft.categories} aria-label="Categories to include"
                onChange={(e) => setDraft({ ...draft, categories: Array.from(e.target.selectedOptions).map((o) => o.value) })}>
                {d.pocket_categories.map((c) => <option key={c} value={c}>{c}</option>)}
              </select>
            </Field>
            {canEdit && d.file_categories.length > 0 && (
              <button type="button" className="btn btn-ghost btn-small" onClick={() => setDraft({ ...draft, categories: d.file_categories.filter((c) => d.pocket_categories.includes(c)) })}>
                Use the categories of the last uploaded day</button>
            )}
          </Card>
          <Card title={`2. Pocket HRMS day status values (since ${d.seen.since})`}>
            <MapTable values={d.seen.status} map={draft.status_map} kinds={d.kinds} application={false} editable={canEdit} onChange={setMap("status_map")} />
          </Card>
          <Card title="3. Pocket HRMS application types (approved applications only)">
            <p className="muted small">On duty uses code {d.on_duty_code ?? "—"} and work from home uses code {d.wfh_code ?? "—"} from the counting rules.</p>
            <MapTable values={d.seen.apply_type} map={draft.apply_map} kinds={d.kinds} application editable={canEdit} onChange={setMap("apply_map")} />
          </Card>
          <Card title="4. Parallel run: Pocket HRMS vs the uploaded day">
            <Toolbar>
              <Field label="Day"><input type="date" value={day} onChange={(e) => setDay(e.target.value)} /></Field>
              <button type="button" className="btn btn-ghost btn-small" onClick={() => setCmpDay(day)}>Compare</button>
              {canBuild && (
                <button type="button" className="btn btn-ghost btn-small" disabled={busy} onClick={() => void refetchDay()}
                  title="The automatic sync only takes yesterday and today; an older day may hold an unfinished copy">Re-fetch this day from Pocket HRMS</button>
              )}
              {d.mode === "on" && canBuild && (
                <button type="button" className="btn btn-primary btn-small" disabled={busy} onClick={() => void build()}>Build this day from Pocket HRMS</button>
              )}
            </Toolbar>
            {cmp.error && <ErrorNotice error={cmp.error} />}
            {cmp.loading && <Loading />}
            {cmp.data && (
              <>
                <div className="kpi-grid kpi-grid-4">
                  <KpiCard label="Agreement" value={cmp.data.agreement_pct === null ? "—" : `${cmp.data.agreement_pct}%`}
                    tone={(cmp.data.agreement_pct ?? 0) >= 99 ? "ok" : "warn"} hint={`${cmp.data.compared} people in both`} />
                  <KpiCard label="Status differs" value={cmp.data.counts.STATUS_DIFFERS ?? 0} />
                  <KpiCard label="Only in the file" value={cmp.data.counts.ONLY_IN_FILE ?? 0} />
                  <KpiCard label="Only in Pocket HRMS" value={cmp.data.counts.ONLY_IN_API ?? 0} />
                </div>
                {cmp.data.build.pending_applications.length > 0 && (
                  <Notice kind="info">{cmp.data.build.pending_applications.length} application(s) were not approved in Pocket HRMS and were not applied.</Notice>
                )}
                <DataTable rows={cmp.data.items} rowKey={(i) => i.code} pageSize={15} search exportName={`api-mode-compare-${cmp.data.date}`}
                  empty="Every person has the same status in both." columns={[
                    { header: "Code", render: (i) => i.code }, { header: "Name", render: (i) => i.name },
                    { header: "Difference", render: (i) => <Badge kind="warn">{KIND_TEXT[i.kind] ?? i.kind}</Badge>, value: (i) => i.kind },
                    { header: "Uploaded file", render: (i) => `${label(i.file_status)}${i.file_late ? ` · late ${i.file_late} min` : ""}` },
                    { header: "From Pocket HRMS", render: (i) => `${label(i.api_status)}${i.api_late ? ` · late ${i.api_late} min` : ""}` },
                    { header: "Pocket HRMS value", render: (i) => [i.pocket_status, i.pocket_application].filter(Boolean).join(" · ") || "—" },
                  ]} />
              </>
            )}
          </Card>
        </>
      )}
    </>
  );
}
