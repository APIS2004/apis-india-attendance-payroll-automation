/** The few Sales people who sit in the Head Office and punch in Pocket HRMS: counted as Head Office (the rest of Sales is Bizom). */
import { useState } from "react";
import { api, ApiError } from "../../api/client";
import { useApi } from "../../api/useApi";
import { Loading, Notice } from "../../components/ui";

export interface PocketSalesSettings {
  pocket_sales_codes: string[];
  people: { code: string; name: string | null; category: string | null; active: boolean }[];
}

export function PocketSalesDialog({ canEdit, onClose, onSaved }: { canEdit: boolean; onClose: () => void; onSaved: () => void }) {
  const { data } = useApi<PocketSalesSettings>("/v1/command-centre/settings");
  const [text, setText] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const value = text ?? (data ? data.pocket_sales_codes.join("\n") : "");
  const save = async () => {
    setBusy(true);
    setError(null);
    try {
      await api.put("/v1/command-centre/settings", { pocket_sales_codes: value.split(/[\s,;]+/).filter(Boolean) });
      onSaved();
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "Could not save. Please try again.");
      setBusy(false);
    }
  };
  return (
    <div className="modal-scrim" role="presentation" onClick={busy ? undefined : onClose}>
      <div className="modal" role="dialog" aria-modal="true" aria-labelledby="ps-h" onClick={(e) => e.stopPropagation()}>
        <h3 id="ps-h">Sales people at the Head Office</h3>
        <p className="modal-body">
          They sit in the Head Office and mark attendance in Pocket HRMS, so the Command Centre counts them as Head Office
          (category and location) in Live, History and People, and leaves them out of Field Sales. The rest of Sales is
          counted from the Bizom files.
        </p>
        {!data ? <Loading lines={2} /> : (
          <>
            {data.people.length > 0 && (
              <ul className="ps-list">
                {data.people.map((p) => (
                  <li key={p.code}><strong>{p.code}</strong> {p.name ?? "not in the employee master"}
                    {p.category && <span className="muted"> · {p.category}</span>}{!p.active && <span className="tone-warn"> · not active</span>}</li>
                ))}
              </ul>
            )}
            {canEdit ? (
              <label className="ps-edit">
                <span>Employee codes, one per line</span>
                <textarea rows={5} value={value} onChange={(e) => setText(e.target.value)} spellCheck={false} />
              </label>
            ) : <p className="muted small">Only users who can change settings can edit this list.</p>}
          </>
        )}
        {error && <Notice kind="fail">{error}</Notice>}
        <div className="cc-dialog-actions">
          <button type="button" className="btn btn-ghost" onClick={onClose} disabled={busy}>Close</button>
          {canEdit && <button type="button" className="btn cc-go" onClick={save} disabled={busy || !data}>{busy ? "Saving..." : "Save"}</button>}
        </div>
      </div>
    </div>
  );
}
