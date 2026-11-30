import { lazy, Suspense, useEffect, useState } from "react";
import { Link, Outlet, useLocation } from "react-router-dom";
import { useAuth } from "../auth/AuthContext";
import { api } from "../api/client";
import { useApi } from "../api/useApi";
import type { AiStatus } from "../features/assistant/AssistantDrawer";
import type { NavPage } from "../api/types";
import { BrandMark } from "./Brand";
import { CommandPalette } from "./CommandPalette";
import { EntryFrame, SIDE_LABEL, entryKey, entryTarget, menuEntries, pagePath, preferredSide, rememberSide, type MenuEntry, type Side } from "./EntryFrame";
import { ErrorBoundary, PageCrashed } from "./ErrorBoundary";
import { UpdateNotice } from "./UpdateNotice";
import { Icon, PAGE_ICON } from "./icons";

// loaded on first use: keeps the Markdown renderer out of the main bundle
const AssistantDrawer = lazy(() => import("../features/assistant/AssistantDrawer").then((m) => ({ default: m.AssistantDrawer })));

/** Module tag shown next to a menu section (the four modules of the Command Centre). */
const MODULE_TAG: Record<string, string> = {
  "Attendance Automation": "M1·M2",
  "Staff & Attendance": "M3",
  "Payroll Management": "M4",
};

export { pagePath };

/** Menu sections in order, each with its entries (pages that share an entry are listed once). */
function groupBySection(pages: NavPage[]): [string, MenuEntry[]][] {
  const groups = new Map<string, NavPage[]>();
  for (const page of pages) {
    if (page.hidden) continue;
    const list = groups.get(page.section) ?? [];
    list.push(page);
    groups.set(page.section, list);
  }
  return [...groups.entries()].map(([section, list]) => [section, menuEntries(list)]);
}

function initials(name: string): string {
  return name
    .split(/\s+/)
    .filter(Boolean)
    .slice(0, 2)
    .map((part) => part[0]!.toUpperCase())
    .join("");
}

/** The page the current URL belongs to: the longest matching path ("/sales/day" beats "/sales"). */
export function currentPage(pages: NavPage[], pathname: string): NavPage | undefined {
  return [...pages]
    .sort((a, b) => pagePath(b).length - pagePath(a).length)
    .find((p) => pathname === pagePath(p) || pathname.startsWith(`${pagePath(p)}/`));
}

/** One application shell for all four modules: APIS HR Command Centre. */
export function Layout() {
  const { me, logout } = useAuth();
  const location = useLocation();
  const [navOpen, setNavOpen] = useState(false);
  useEffect(() => setNavOpen(false), [location.pathname]); // close the phone menu after choosing a page
  const [paletteOpen, setPaletteOpen] = useState(false);
  useEffect(() => {                                       // Ctrl+K / Cmd+K opens the quick search from anywhere
    const onKey = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") { e.preventDefault(); setPaletteOpen((o) => !o); }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);
  const inSales = location.pathname.startsWith("/sales");
  useEffect(() => {
    // the browser tab shows the Field Sales icon inside Module 2
    const link = document.getElementById("favicon") as HTMLLinkElement | null;
    if (link) link.href = inSales ? "/favicon-fs.svg" : "/favicon-ho.svg";
  }, [inSales]);
  // Page-use count (roadmap step 0): the page's slug only, once each time a page is opened. Never blocks or fails a page.
  const viewed = !me ? undefined : location.pathname === "/account" ? "account" : currentPage(me.navigation, location.pathname)?.slug;
  useEffect(() => {
    if (viewed) api.post("/v1/usage/page-view", { slug: viewed }).catch(() => { /* counting is best effort */ });
  }, [viewed]);
  // HR Assistant: only for USE_AI users, and only once it is switched on on the server (GET /ai/status)
  const canAi = !!me?.permissions.includes("USE_AI");
  const aiStatus = useApi<AiStatus>(canAi ? "/v1/ai/status" : null);
  const [aiOpen, setAiOpen] = useState(false);
  const [aiUsed, setAiUsed] = useState(false);     // mounted from the first open on, so the conversation survives closing
  // Head Office or Field Sales: remembered from the last page of either side, so shared menu entries open that side
  const [side, setSide] = useState<Side>(preferredSide);
  const currentSide = !me ? undefined : currentPage(me.navigation, location.pathname)?.side;
  useEffect(() => {
    if (currentSide) { rememberSide(currentSide); setSide(currentSide); }
  }, [currentSide]);
  if (!me) return null;
  const signInMode = me.auth_mode === "local";
  const current = currentPage(me.navigation, location.pathname);
  const currentEntry = current && !current.hidden ? entryKey(current) : undefined;
  const roleText = (me.role_labels?.length ? me.role_labels : me.roles).join(" · ");

  return (
    <div className={`shell${inSales ? " sales-module" : ""}${navOpen ? " nav-open" : ""}`}>
      <aside className="sidebar" aria-label="Main navigation">
        <Link to="/command-centre" className="sidebar-brand">
          <BrandMark />
          <div className="sidebar-brand-text">
            <span className="sidebar-product">HR Command Centre</span>
            <span className="sidebar-company">APIS India Limited</span>
          </div>
        </Link>
        <nav>
          {groupBySection(me.navigation).map(([section, pages]) => (
            <div className="nav-section" key={section}>
              <div className="nav-section-title">
                {MODULE_TAG[section] && <span className="nav-module">{MODULE_TAG[section]}</span>}
                {section}
              </div>
              {pages.map((entry) => {
                const target = entryTarget(entry, side);
                const first = entry.pages[0]!;
                const active = entry.key === currentEntry;
                return (
                  <Link key={entry.key} to={pagePath(target)} className={active ? "nav-link active" : "nav-link"}
                    aria-current={active ? "page" : undefined}>
                    <Icon name={PAGE_ICON[first.slug] ?? first.slug} />
                    <span>{entry.title}</span>
                    {!first.implemented && <span className="nav-phase">Soon</span>}
                  </Link>
                );
              })}
            </div>
          ))}
        </nav>
        <div className="sidebar-footer">
          <span className="dot" aria-hidden="true" />
          {signInMode ? "Signed-in access" : "Local access · this PC only"}
        </div>
      </aside>
      <div className="scrim" onClick={() => setNavOpen(false)} aria-hidden="true" />

      <div className="main">
        <header className="topbar">
          <button type="button" className="menu-btn" aria-label={navOpen ? "Close menu" : "Open menu"} aria-expanded={navOpen}
            onClick={() => setNavOpen((v) => !v)}>
            <Icon name={navOpen ? "close" : "menu"} />
          </button>
          <nav className="crumbs" aria-label="Breadcrumb">
            <span className="section">{current?.section ?? "Overview"}</span>
            <span className="sep" aria-hidden="true">/</span>
            <strong>{current?.entry_title ?? current?.title ?? "APIS HR Command Centre"}</strong>
            {current?.side && current.entry && <span className="crumb-side">{current.side_label ?? SIDE_LABEL[current.side]}</span>}
          </nav>
          <button type="button" className="palette-trigger" onClick={() => setPaletteOpen(true)} aria-label="Quick search (Ctrl+K)">
            <Icon name="search" /><span className="hide-sm">Quick search</span><kbd className="hide-sm">Ctrl K</kbd>
          </button>
          {aiStatus.data?.enabled && (
            <button type="button" className="btn btn-ghost btn-small ai-open" onClick={() => { setAiUsed(true); setAiOpen(true); }} aria-haspopup="dialog" aria-label="HR Assistant">
              <Icon name="assistant" className="btn-icon" /><span className="hide-sm">HR Assistant</span>
            </button>
          )}
          <div className="topbar-right">
            {me.environment !== "production" && <span className="env-chip">{me.environment}</span>}
            <div className="user-chip" title={roleText}>
              <span className="avatar" aria-hidden="true">{initials(me.display_name)}</span>
              <span className="user-chip-text">
                <span className="user-name">{me.display_name}</span>
                <span className="user-roles">{roleText}</span>
              </span>
            </div>
            {signInMode && (
              <>
                <Link className="btn btn-ghost btn-small hide-sm" to="/account">Password</Link>
                <button type="button" className="btn btn-ghost btn-small" onClick={() => void logout()}>
                  <Icon name="logout" className="btn-icon" /> Sign out
                </button>
              </>
            )}
          </div>
        </header>
        <main className="content">
          <UpdateNotice />
          {/* a crash in one page leaves the menu working; a new path starts with a fresh boundary */}
          <EntryFrame navigation={me.navigation} current={current} search={location.search} />
          <ErrorBoundary key={location.pathname} fallback={(retry) => <PageCrashed retry={retry} />}>
            <Outlet />
          </ErrorBoundary>
        </main>
        {aiStatus.data?.enabled && aiUsed && (
          <Suspense fallback={null}>
            <AssistantDrawer open={aiOpen} onClose={() => setAiOpen(false)} status={aiStatus.data} onAsked={aiStatus.reload} />
          </Suspense>
        )}
        <CommandPalette pages={me.navigation} canSearchStaff={me.navigation.some((pg) => pg.slug === "staff-management")}
          open={paletteOpen} onClose={() => setPaletteOpen(false)} />
      </div>
    </div>
  );
}
