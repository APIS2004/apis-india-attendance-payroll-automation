/** Where an answer came from: lookups with source and date, the figure check, the model and what was masked. */
import { Icon } from "../../components/icons";
import { GroundingRing, maskedNote, Steps } from "./parts";
import type { ChatTurn } from "./store";

export function EvidencePanel({ turn }: { turn: ChatTurn | undefined }) {
  if (!turn) {
    return (
      <div className="ai-evidence-empty">
        <Icon name="check" />
        <p>Ask a question about portal data. Each lookup, its source and how current it is shows here, with a check of every figure.</p>
      </div>
    );
  }
  const m = turn.meta;
  const masked = m ? maskedNote(m.masked) : null;
  const sources = [...new Set((turn.steps ?? []).filter((s) => s.status === "done" && s.source).map((s) => `${s.source}${s.as_of ? ` · ${s.as_of}` : ""}`))];
  return (
    <div className="ai-evidence-body">
      <GroundingRing meta={m} />
      {m?.grounding && m.grounding.untraced > 0 && m.grounding.examples.length > 0 && (
        <p className="ai-note ai-untraced" role="note">Not traced: {m.grounding.examples.join(", ")}</p>
      )}
      <dl className="ai-facts">
        {m && <><dt>Answered by</dt><dd title={m.model}>{m.auto ? `Auto · ${m.label}` : m.label}</dd></>}
        {m && <><dt>Model</dt><dd className="ai-mono">{m.model}</dd></>}
        <dt>Data</dt><dd>{m?.data ? "Live portal data (read-only)" : "No portal data"}</dd>
        {turn.ms != null && <><dt>Time</dt><dd>{(turn.ms / 1000).toFixed(1)} s{m?.cached ? " · cached" : ""}</dd></>}
        {m?.fallback && <><dt>Fallback</dt><dd>{m.fallback.from} was unavailable</dd></>}
        {masked && <><dt>Masked</dt><dd>{masked.replace("Masked before sending: ", "")}</dd></>}
      </dl>
      {sources.length > 0 && (
        <section className="ai-sources" aria-label="Sources">
          <h4>Sources</h4>
          <ul>{sources.map((s) => <li key={s}>{s}</li>)}</ul>
        </section>
      )}
      {(turn.steps?.length ?? 0) > 0 && (
        <section aria-label="Lookups"><h4>Lookups</h4><Steps steps={turn.steps} streaming={turn.streaming} detailed /></section>
      )}
      {(m?.references?.length ?? 0) > 0 && (
        <section className="ai-sources" aria-label="References"><h4>References</h4><ul>{m!.references!.map((r) => <li key={r}>{r}</li>)}</ul></section>
      )}
    </div>
  );
}
