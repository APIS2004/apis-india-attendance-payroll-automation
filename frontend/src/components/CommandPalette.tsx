import { useEffect, useMemo, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import { api } from "../api/client";
import type { NavPage } from "../api/types";
import { Icon, PAGE_ICON } from "./icons";
import { pagePath } from "./Layout";

interface Hit { key: string; label: string; hint: string; to: string; icon: string }

/**
 * Quick search (Ctrl+K / ⌘K): jump to any page the user may open, or to an employee (Pocket HRMS directory).
 * Keyboard only is enough: type, ↑ / ↓, Enter, Esc. Pages come from the server-filtered menu, so nothing is offered
 * that the user cannot open.
 */
export function CommandPalette({ pages, canSearchStaff, open, onClose }: {
  pages: NavPage[]; canSearchStaff: boolean; open: boolean; onClose: () => void;
}) {
  const [q, setQ] = useState("");
  const [sel, setSel] = useState(0);
  const [people, setPeople] = useState<Hit[]>([]);
  const input = useRef<HTMLInputElement>(null);
  const navigate = useNavigate();

  useEffect(() => { if (open) { setQ(""); setSel(0); setPeople([]); setTimeout(() => input.current?.focus(), 0); } }, [open]);
  useEffect(() => {
    const term = q.trim();
    if (!open || !canSearchStaff || term.length < 2) { setPeople([]); return; }
    const t = setTimeout(() => {
      api.get<{ employees: { code: string; name: string; department: string | null; designation: string | null }[] }>(
        `/v1/staff/dashboard?q=${encodeURIComponent(term)}&page_size=6&status=ALL`)
        .then((r) => setPeople(r.employees.map((e) => ({ key: `e:${e.code}`, label: `${e.name} (${e.code})`,
          hint: [e.department, e.designation].filter(Boolean).join(" · ") || "Employee", to: `/staff-management?q=${encodeURIComponent(e.code)}&status=ALL`, icon: "employees" }))))
        .catch(() => setPeople([]));
    }, 180);
    return () => clearTimeout(t);
  }, [q, open, canSearchStaff]);

  const pageHits = useMemo<Hit[]>(() => {
    const term = q.trim().toLowerCase();
    return pages.filter((p) => !p.hidden && (!term || `${p.title} ${p.section}`.toLowerCase().includes(term))).slice(0, term ? 8 : 12)
      .map((p) => ({ key: `p:${p.slug}`, label: p.title, hint: p.section, to: pagePath(p), icon: PAGE_ICON[p.slug] ?? p.slug }));
  }, [q, pages]);
  const hits = [...pageHits, ...people];
  useEffect(() => setSel(0), [q]);
  if (!open) return null;

  const go = (h: Hit | undefined) => { if (h) { onClose(); navigate(h.to); } };
  return (
    <div className="modal-scrim palette-scrim" onClick={onClose}>
      <div className="palette" role="dialog" aria-modal="true" aria-label="Quick search" onClick={(e) => e.stopPropagation()}>
        <input ref={input} className="palette-input" value={q} onChange={(e) => setQ(e.target.value)}
          placeholder={canSearchStaff ? "Go to a page, or find an employee by code or name…" : "Go to a page…"}
          role="combobox" aria-expanded="true" aria-controls="palette-list" aria-activedescendant={hits[sel] ? `ph-${sel}` : undefined}
          onKeyDown={(e) => {
            if (e.key === "ArrowDown") { e.preventDefault(); setSel((s) => Math.min(hits.length - 1, s + 1)); }
            else if (e.key === "ArrowUp") { e.preventDefault(); setSel((s) => Math.max(0, s - 1)); }
            else if (e.key === "Enter") { e.preventDefault(); go(hits[sel]); }
            else if (e.key === "Escape") { e.preventDefault(); onClose(); }
          }} />
        <ul id="palette-list" className="palette-list" role="listbox" aria-label="Results">
          {hits.length === 0 && <li className="palette-empty">Nothing found{q.trim().length < 2 && canSearchStaff ? " - type two letters to search employees" : ""}.</li>}
          {hits.map((h, i) => (
            <li key={h.key} id={`ph-${i}`} role="option" aria-selected={i === sel} className={i === sel ? "on" : ""}
              onPointerEnter={() => setSel(i)} onClick={() => go(h)}>
              <Icon name={h.icon} /><span className="palette-label">{h.label}</span><span className="palette-hint">{h.hint}</span>
            </li>
          ))}
        </ul>
        <div className="palette-foot"><kbd>↑</kbd><kbd>↓</kbd> move · <kbd>Enter</kbd> open · <kbd>Esc</kbd> close</div>
      </div>
    </div>
  );
}
