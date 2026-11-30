// Routing from the API: what Pocket HRMS says about each person's manager, manager email and HOD, next to the routing
// masters. Nothing changes until HR applies a suggestion; HR's own values stay unless HR picks the suggestion.
import { useMemo, useState } from "react";
import { api } from "../api/client";
import { useAction, useApi } from "../api/useApi";
import { ActionMessages, Badge, Card, Notice, Toolbar } from "../components/ui";

interface Suggestion {
  id: string; master: "HO" | "SALES"; code: string; name: string; field: string; label: string;
  current: string | null; suggested: string | Record<string, string | null>; source: string | null; kind: "fill" | "differs" | "new";
}
interface Suggestions { items: Suggestion[]; counts: { fill: number; differs: number; new: number } }
interface ApplyResult { applied: string[]; failed: { id: string; error: string }[]; not_found: string[] }

const KIND: Record<Suggestion["kind"], { label: string; kind: "ok" | "warn" | "info" }> = {
  fill: { label: "Fills a gap", kind: "ok" }, differs: { label: "Differs from HR's value", kind: "warn" }, new: { label: "New person", kind: "info" },
};

function show(v: Suggestion["suggested"] | null): string {
  if (v === null || v === undefined || v === "") return "—";
  if (typeof v === "string") return v;
  return [v.department, v.hod_name && `HOD ${v.hod_name}`, v.reporting_manager && `manager ${v.reporting_manager}`, v.team_lead_email]
    .filter(Boolean).join(" · ");
}

export function RoutingSuggestionsCard({ master, canApply }: { master: "HO" | "SALES"; canApply: boolean }) {
  const data = useApi<Suggestions>("/v1/routing/suggestions");
  const [picked, setPicked] = useState<Set<string>>(new Set());
  const [onlyGaps, setOnlyGaps] = useState(true);
  const act = useAction();
  const [result, setResult] = useState<ApplyResult | null>(null);
  // anything but a list of suggestions (an error, an older server) shows nothing: this card must never break the page
  const list = Array.isArray(data.data?.items) ? data.data!.items : [];
  const items = useMemo(() => list.filter((i) => i.master === master && (!onlyGaps || i.kind !== "differs")),
    [list, master, onlyGaps]);
  if (data.error || !list.length) return null;
  const all = list.filter((i) => i.master === master);
  if (!all.length) return null;

  const toggle = (id: string) => setPicked((p) => { const n = new Set(p); if (n.has(id)) n.delete(id); else n.add(id); return n; });
  const applyPicked = async () => {
    const out = await act.run(() => api.post<ApplyResult>("/v1/routing/suggestions/apply", { ids: [...picked] }));
    if (out) { setResult(out); setPicked(new Set()); data.reload(); }
  };

  return (
    <Card title={`From Pocket HRMS: ${all.length} routing suggestion(s)`}>
      <p className="small muted">
        Worked out from Pocket HRMS: each person's reporting manager and that manager's work email, and the HOD's email when the
        HOD name matches exactly one person. Pocket HRMS has no HOD or team-lead email of its own. Nothing changes until you
        apply a suggestion; values HR typed stay unless you pick the suggestion.
      </p>
      <Toolbar>
        <label className="check"><input type="checkbox" checked={onlyGaps} onChange={(e) => setOnlyGaps(e.target.checked)} />
          Only gaps and new people (hide {all.filter((i) => i.kind === "differs").length} that differ from HR's values)</label>
        {canApply && <button type="button" className="btn btn-primary btn-small" disabled={!picked.size || act.busy}
          onClick={() => void applyPicked()}>Apply {picked.size || ""} selected</button>}
      </Toolbar>
      <div className="table-wrap">
        <table className="data-table">
          <thead><tr>
            {canApply && <th scope="col"><span className="sr-only">Pick</span></th>}
            <th scope="col">Person</th><th scope="col">Field</th><th scope="col">Now</th><th scope="col">Pocket HRMS suggests</th><th scope="col">Why</th>
          </tr></thead>
          <tbody>
            {items.map((i) => (
              <tr key={i.id}>
                {canApply && <td><input type="checkbox" aria-label={`Apply ${i.label} for ${i.name}`} checked={picked.has(i.id)} onChange={() => toggle(i.id)} /></td>}
                <td>{i.name}<br /><span className="small muted">{i.code}</span></td>
                <td>{i.label} <Badge kind={KIND[i.kind].kind}>{KIND[i.kind].label}</Badge></td>
                <td>{i.current || <span className="muted">empty</span>}</td>
                <td><strong>{show(i.suggested)}</strong></td>
                <td className="small muted">{i.source}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <ActionMessages error={act.error} message={null} />
      {result && (
        <Notice kind={result.failed.length ? "warn" : "ok"}>
          Applied {result.applied.length}.{result.failed.length ? ` Not applied: ${result.failed.map((f) => `${f.id.split(":")[1]} (${f.error})`).join("; ")}.` : ""}
          {" "}Each change is in the person's history.
        </Notice>
      )}
    </Card>
  );
}
