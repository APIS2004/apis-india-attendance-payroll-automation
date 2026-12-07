import { useCallback, useEffect, useRef, useState, type KeyboardEvent } from "react";
import { Link } from "react-router-dom";
import type { NavPage } from "../api/types";
import { BrandMark } from "./Brand";
import { entryTarget, menuEntries, pagePath, type MenuEntry, type Side } from "./EntryFrame";
import { Icon, PAGE_ICON } from "./icons";

/**
 * The main menu: sections that fold, one icon per entry, the open page marked, and a narrow icon-only rail on desktop.
 * Keyboard: Up / Down / Home / End move between items, Left / Right fold a section, Ctrl+B narrows or widens the menu.
 * Fold and rail state are kept in this browser only.
 */

const RAIL_KEY = "apis.nav.rail";
const FOLD_KEY = "apis.nav.folded";

function readJson<T>(key: string, fallback: T): T {
  try {
    const raw = localStorage.getItem(key);
    return raw === null ? fallback : (JSON.parse(raw) as T);
  } catch {
    return fallback;
  }
}
function writeJson(key: string, value: unknown) {
  try {
    localStorage.setItem(key, JSON.stringify(value));
  } catch {
    /* private mode: nothing to remember */
  }
}

/** Menu sections in order, each with its entries (pages that share an entry are listed once). */
export function groupBySection(pages: NavPage[]): [string, MenuEntry[]][] {
  const groups = new Map<string, NavPage[]>();
  for (const page of pages) {
    if (page.hidden) continue;
    const list = groups.get(page.section) ?? [];
    list.push(page);
    groups.set(page.section, list);
  }
  return [...groups.entries()].map(([section, list]) => [section, menuEntries(list)]);
}

/** Narrow (icons only) or wide menu; Ctrl+B toggles it from anywhere. */
export function useRail(): [boolean, () => void] {
  const [rail, setRail] = useState(() => readJson<boolean>(RAIL_KEY, false));
  const toggle = useCallback(() => setRail((r) => { writeJson(RAIL_KEY, !r); return !r; }), []);
  useEffect(() => {
    const onKey = (e: globalThis.KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && !e.shiftKey && !e.altKey && e.key.toLowerCase() === "b") { e.preventDefault(); toggle(); }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [toggle]);
  return [rail, toggle];
}

export function Sidebar({ navigation, currentEntry, currentSection, side, rail, onToggleRail, signInMode }: {
  navigation: NavPage[]; currentEntry: string | undefined; currentSection: string | undefined; side: Side;
  rail: boolean; onToggleRail: () => void; signInMode: boolean;
}) {
  const [folded, setFolded] = useState<string[]>(() => readJson<string[]>(FOLD_KEY, []));
  const navRef = useRef<HTMLElement>(null);
  const sections = groupBySection(navigation);

  const setFold = (section: string, fold: boolean) => setFolded((f) => {
    const next = fold ? [...new Set([...f, section])] : f.filter((s) => s !== section);
    writeJson(FOLD_KEY, next);
    return next;
  });

  // Up / Down / Home / End move through every visible item (section headers and links) in order.
  function onKeyDown(e: KeyboardEvent<HTMLElement>) {
    const items = [...(navRef.current?.querySelectorAll<HTMLElement>("[data-nav-item]") ?? [])];
    const at = items.indexOf(document.activeElement as HTMLElement);
    if (at < 0) return;
    const go = (i: number) => { e.preventDefault(); items[(i + items.length) % items.length]?.focus(); };
    if (e.key === "ArrowDown") go(at + 1);
    else if (e.key === "ArrowUp") go(at - 1);
    else if (e.key === "Home") go(0);
    else if (e.key === "End") go(items.length - 1);
  }

  return (
    <aside className={`sidebar${rail ? " rail" : ""}`} aria-label="Main navigation">
      <Link to="/command-centre" className="sidebar-brand" title="APIS HR Command Centre">
        <BrandMark />
        <div className="sidebar-brand-text">
          <span className="sidebar-product">HR Command Centre</span>
          <span className="sidebar-company">APIS India Limited</span>
        </div>
      </Link>
      <nav ref={navRef} onKeyDown={onKeyDown}>
        {sections.map(([section, entries], i) => {
          // the section holding the open page never folds away; one-entry sections (Overview) have no header
          const header = entries.length > 1;
          const open = !header || rail || section === currentSection || !folded.includes(section);
          const id = `nav-sec-${i}`;
          return (
            <div className={`nav-section${open ? "" : " folded"}`} key={section}>
              {header && (
                <button type="button" className="nav-section-title" data-nav-item aria-expanded={open} aria-controls={id}
                  onClick={() => setFold(section, open)}
                  onKeyDown={(e) => {
                    if (e.key === "ArrowLeft" && open) { e.preventDefault(); setFold(section, true); }
                    if (e.key === "ArrowRight" && !open) { e.preventDefault(); setFold(section, false); }
                  }}>
                  <span>{section}</span>
                  <Icon name="chevron" className="nav-chevron" />
                </button>
              )}
              <ul id={id} className="nav-list" role="list" hidden={!open}>
                {entries.map((entry) => {
                  const target = entryTarget(entry, side);
                  const first = entry.pages[0]!;
                  const active = entry.key === currentEntry;
                  return (
                    <li key={entry.key}>
                      <Link to={pagePath(target)} className={active ? "nav-link active" : "nav-link"} data-nav-item
                        aria-current={active ? "page" : undefined} title={rail ? entry.title : undefined}
                        aria-label={rail ? entry.title : undefined}>
                        <Icon name={PAGE_ICON[first.slug] ?? first.slug} />
                        <span className="nav-label">{entry.title}</span>
                        {!first.implemented && <span className="nav-phase">Soon</span>}
                      </Link>
                    </li>
                  );
                })}
              </ul>
            </div>
          );
        })}
      </nav>
      <div className="sidebar-footer">
        <span className="sidebar-status" title={signInMode ? "Signed-in access" : "Local access · this PC only"}>
          <span className="dot" aria-hidden="true" />
          <span className="nav-label">{signInMode ? "Signed-in access" : "Local access · this PC only"}</span>
        </span>
        <button type="button" className="rail-btn" onClick={onToggleRail} aria-pressed={rail}
          aria-label={rail ? "Expand menu (Ctrl+B)" : "Collapse menu (Ctrl+B)"} title={rail ? "Expand menu (Ctrl+B)" : "Collapse menu (Ctrl+B)"}>
          <Icon name="panel-left" />
        </button>
      </div>
    </aside>
  );
}
