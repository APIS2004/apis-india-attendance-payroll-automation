import { lazy, Suspense, useEffect, useState } from "react";
import { Link, Outlet, useLocation } from "react-router-dom";
import { useAuth } from "../auth/AuthContext";
import { api } from "../api/client";
import { useApi } from "../api/useApi";
import type { AiStatus } from "../features/assistant/AssistantDrawer";
import { AssistantLauncher } from "../features/assistant/AssistantLauncher";
import { AssistantContext, AssistantStore } from "../features/assistant/store";
import type { NavPage } from "../api/types";
import { CommandPalette } from "./CommandPalette";
import { EntryFrame, SIDE_LABEL, entryKey, pagePath, preferredSide, rememberSide, type Side } from "./EntryFrame";
import { ErrorBoundary, PageCrashed } from "./ErrorBoundary";
import { UpdateNotice } from "./UpdateNotice";
import { Icon } from "./icons";
import { Sidebar, useRail } from "./Sidebar";

// loaded on first use (and preloaded while the browser is idle, so the bee's launch runs straight into it): keeps the
// Markdown renderer and the animations out of the main bundle
const loadDrawer = () => import("../features/assistant/AssistantDrawer");
const AssistantDrawer = lazy(() => loadDrawer().then((m) => ({ default: m.AssistantDrawer })));

export { pagePath };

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
  // one APISIQ conversation store, kept while the drawer is closed (memory only)
  const [aiStore] = useState(() => new AssistantStore());
  const [navOpen, setNavOpen] = useState(false);
  useEffect(() => setNavOpen(false), [location.pathname]); // close the phone menu after choosing a page
  useEffect(() => {                                       // Esc closes the phone menu
    if (!navOpen) return;
    const onKey = (e: KeyboardEvent) => { if (e.key === "Escape") setNavOpen(false); };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [navOpen]);
  const [rail, toggleRail] = useRail();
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
  const aiOn = !!aiStatus.data?.enabled;
  useEffect(() => {
    if (!aiOn) return;
    // mount it closed once loaded, so the first click opens it at once (no Suspense wait after the bee's launch)
    const t = window.setTimeout(() => { loadDrawer().then(() => setAiUsed(true), () => { /* loaded again on open */ }); }, 1500);
    return () => window.clearTimeout(t);
  }, [aiOn]);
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
    <AssistantContext.Provider value={aiStore}>
    <div className={`shell${inSales ? " sales-module" : ""}${navOpen ? " nav-open" : ""}${rail ? " shell-rail" : ""}`}>
      <a className="skip-link" href="#main-content">Skip to content</a>
      <Sidebar navigation={me.navigation} currentEntry={currentEntry} currentSection={current && !current.hidden ? current.section : undefined}
        side={side} rail={rail} onToggleRail={toggleRail} signInMode={signInMode} />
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
        <main className="content" id="main-content" tabIndex={-1}>
          <UpdateNotice />
          {/* a crash in one page leaves the menu working; a new path starts with a fresh boundary */}
          <EntryFrame navigation={me.navigation} current={current} search={location.search} />
          <ErrorBoundary key={location.pathname} fallback={(retry) => <PageCrashed retry={retry} />}>
            <Outlet />
          </ErrorBoundary>
        </main>
        {aiStatus.data?.enabled && (
          <AssistantLauncher hidden={aiOpen} onOpen={() => { setAiUsed(true); setAiOpen(true); }} />
        )}
        {aiStatus.data?.enabled && aiUsed && (
          <Suspense fallback={null}>
            <AssistantDrawer open={aiOpen} onClose={() => setAiOpen(false)} status={aiStatus.data} onAsked={aiStatus.reload}
              page={current?.slug} userName={me.display_name} permissions={me.permissions} />
          </Suspense>
        )}
        <CommandPalette pages={me.navigation} canSearchStaff={me.navigation.some((pg) => pg.slug === "employee-report")}
          open={paletteOpen} onClose={() => setPaletteOpen(false)} />
      </div>
    </div>
    </AssistantContext.Provider>
  );
}
