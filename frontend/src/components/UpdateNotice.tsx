import { useEffect, useRef, useState } from "react";
import { useLocation } from "react-router-dom";
import { apiUrl } from "../api/client";

/**
 * Continuous delivery, last step: when the server starts a new build (the version in /api/health changes), open tabs
 * pick it up without anyone doing anything:
 *   - a tab in the background reloads straight away;
 *   - a tab in use shows a notice and reloads on the next page change, so nothing typed on the current page is lost.
 * Checked every minute and whenever the tab comes back into view.
 */
export const CHECK_EVERY_MS = 60_000;

async function serverVersion(): Promise<string | null> {
  try {
    const r = await fetch(apiUrl("/health"), { cache: "no-store" });
    if (!r.ok) return null;
    const body = await r.json();
    return typeof body?.version === "string" ? body.version : null;
  } catch {
    return null;
  }
}

export function UpdateNotice({ reload = () => window.location.reload() }: { reload?: () => void }) {
  const loaded = useRef<string | null>(null);
  const [updated, setUpdated] = useState(false);
  const { pathname } = useLocation();
  const firstPath = useRef(pathname);

  useEffect(() => {
    let stopped = false;
    const check = async () => {
      const v = await serverVersion();
      if (stopped || !v) return;
      if (loaded.current === null) { loaded.current = v; return; }
      if (v !== loaded.current) {
        if (document.visibilityState === "hidden") reload();
        else setUpdated(true);
      }
    };
    void check();
    const t = setInterval(() => void check(), CHECK_EVERY_MS);
    const onVisible = () => { if (document.visibilityState === "visible") void check(); };
    document.addEventListener("visibilitychange", onVisible);
    return () => { stopped = true; clearInterval(t); document.removeEventListener("visibilitychange", onVisible); };
  }, [reload]);

  useEffect(() => {                                   // the next page change loads the new version
    if (updated && pathname !== firstPath.current) reload();
    if (!updated) firstPath.current = pathname;
  }, [pathname, updated, reload]);

  if (!updated) return null;
  return (
    <div className="update-notice" role="status">
      <span>A new version of the HR Command Centre is live. It loads when you open another page.</span>
      <button type="button" className="btn btn-small" onClick={reload}>Load it now</button>
    </div>
  );
}
