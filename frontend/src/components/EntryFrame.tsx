import { Link } from "react-router-dom";
import type { NavPage } from "../api/types";

/**
 * Head Office and Field Sales share one menu entry where they do the same job (api/navigation.py ENTRIES).
 * The pages stay separate; this frame above them switches between the two sides and between a side's views (tabs).
 * Both are plain links: every view keeps its own URL, so bookmarks and links in emails keep working.
 */

export type Side = "HO" | "FS";
export const SIDE_LABEL: Record<Side, string> = { HO: "HO/Plant", FS: "Sales" };
const labelOf = (page: NavPage | undefined, side: Side) => page?.side_label ?? SIDE_LABEL[side];
const SIDE_KEY = "apis.side";

export function preferredSide(): Side {
  try {
    return localStorage.getItem(SIDE_KEY) === "FS" ? "FS" : "HO";
  } catch {
    return "HO";
  }
}

export function rememberSide(side: Side | null | undefined) {
  if (!side) return;
  try {
    localStorage.setItem(SIDE_KEY, side);
  } catch {
    /* private mode: nothing to remember */
  }
}

export function pagePath(page: NavPage): string {
  return page.path ?? `/${page.slug}`;
}

export const entryKey = (page: NavPage) => page.entry ?? page.slug;

/** One menu item: a page, or several pages (Head Office / Field Sales, tabs) that share an entry. */
export interface MenuEntry { key: string; title: string; pages: NavPage[] }

export function menuEntries(pages: NavPage[]): MenuEntry[] {
  const out = new Map<string, MenuEntry>();
  for (const page of pages) {
    if (page.hidden) continue;
    const key = entryKey(page);
    const item = out.get(key) ?? { key, title: page.entry_title ?? page.title, pages: [] };
    item.pages.push(page);
    out.set(key, item);
  }
  return [...out.values()];
}

/** Where a menu entry leads: the first view of the side used last, else its first view. */
export function entryTarget(entry: MenuEntry, side: Side): NavPage {
  return entry.pages.find((p) => p.side === side) ?? entry.pages[0]!;
}

export function EntryFrame({ navigation, current, search }: { navigation: NavPage[]; current: NavPage | undefined; search: string }) {
  if (!current?.entry) return null;
  const siblings = navigation.filter((p) => !p.hidden && p.entry === current.entry);
  const sides = (["HO", "FS"] as Side[]).filter((s) => siblings.some((p) => p.side === s));
  const tabs = siblings.filter((p) => p.side === current.side);
  if (sides.length < 2 && tabs.length < 2 && !current.side) return null;

  const sideTarget = (side: Side) =>
    siblings.find((p) => p.side === side && current.tab && p.tab === current.tab) ?? siblings.find((p) => p.side === side)!;

  return (
    <div className="entry-frame">
      {sides.length > 1 ? (
        <nav className="side-switch" aria-label={`${current.entry_title ?? current.title}: choose ${sides.map((s) => labelOf(sideTarget(s), s)).join(" or ")}`}>
          {sides.map((side) => {
            const on = side === current.side;
            return (
              <Link key={side} to={pagePath(sideTarget(side))} className={on ? "on" : undefined}
                aria-current={on ? "page" : undefined} onClick={() => rememberSide(side)}>
                {labelOf(sideTarget(side), side)}
              </Link>
            );
          })}
        </nav>
      ) : current.side ? (
        <span className="side-only">{labelOf(current, current.side)} only</span>
      ) : null}
      {tabs.length > 1 && (
        <nav className="entry-tabs" aria-label={`${current.entry_title ?? current.title} views`}>
          {tabs.map((p) => {
            const on = p.slug === current.slug;
            // the date and filters in the address carry over between views of the same side (Review -> Emails)
            return (
              <Link key={p.slug} to={`${pagePath(p)}${search}`} className={on ? "on" : undefined} aria-current={on ? "page" : undefined}>
                {p.tab ?? p.title}
              </Link>
            );
          })}
        </nav>
      )}
    </div>
  );
}
