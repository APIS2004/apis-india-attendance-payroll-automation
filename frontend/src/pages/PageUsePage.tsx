import { useState } from "react";
import { useApi, withQuery } from "../api/useApi";
import { Badge, Card, DataTable, ErrorNotice, Field, KpiCard, Loading, Notice, PageHeader, Toolbar } from "../components/ui";

interface PageUse {
  slug: string; title: string; section: string; rank: number; views: number; by_role: Record<string, number>;
  per_active_day: number; share: number; cumulative_share: number; top: boolean; last_day: string | null;
}
interface Usage {
  from: string; to: string; days: number; active_days: number; total: number; top_n: number; page_count: number;
  pages: PageUse[]; never_opened: { slug: string; title: string; section: string }[];
}

const ROLE_LABEL: Record<string, string> = { ADMIN: "Admin", HR: "HR", VIEWER: "Management", OTHER: "Other" };
const fmt = (iso: string) => new Date(`${iso}T00:00:00`).toLocaleDateString("en-IN", { day: "2-digit", month: "short", year: "numeric" });

/** Administration › Page use: which screens are opened, how often, by which role (no names are recorded). */
export function PageUsePage() {
  const [days, setDays] = useState(30);
  const u = useApi<Usage>(withQuery("/v1/admin/usage", { days }));
  const d = u.data;
  return (
    <>
      <PageHeader title="Page use" subtitle="How often each screen is opened, by role. Only the page, the day and the role are counted - never who." />
      <Toolbar>
        <Field label="Period">
          <select value={days} onChange={(e) => setDays(Number(e.target.value))}>
            <option value={7}>Last 7 days</option><option value={30}>Last 30 days</option><option value={90}>Last 90 days</option>
          </select>
        </Field>
      </Toolbar>
      {u.error && <ErrorNotice error={u.error} />}
      {u.loading && !d ? <Loading /> : d && (
        <>
          <div className="kpi-grid kpi-grid-4">
            <KpiCard label="Page opens" value={d.total.toLocaleString("en-IN")} hint={`${fmt(d.from)} – ${fmt(d.to)}`} />
            <KpiCard label="Days with use" value={d.active_days} />
            <KpiCard label="Pages opened" value={`${d.pages.length} of ${d.page_count}`} />
            <KpiCard label={`Top ${d.top_n} pages`} value={d.pages.length ? `${d.pages.filter((p) => p.top).at(-1)?.cumulative_share ?? 0}%` : "—"} hint="share of all opens" />
          </div>
          {d.total === 0 ? (
            <Notice>No page opens counted yet. Counting started with this release; check back after a few working days.</Notice>
          ) : (
            <Card title="Most used first">
              <DataTable rows={d.pages} rowKey={(p) => p.slug} pageSize={50} exportName="page_use" columns={[
                { header: "#", render: (p) => p.rank, value: (p) => p.rank },
                { header: "Page", render: (p) => <>{p.title} {p.top && <Badge kind="info">top {d.top_n}</Badge>}</>, value: (p) => p.title },
                { header: "Section", render: (p) => p.section, value: (p) => p.section },
                { header: "Opens", render: (p) => p.views.toLocaleString("en-IN"), value: (p) => p.views },
                { header: "Per day used", render: (p) => p.per_active_day, value: (p) => p.per_active_day },
                { header: "Share", render: (p) => `${p.share}%`, value: (p) => p.share },
                { header: "Running share", render: (p) => `${p.cumulative_share}%`, value: (p) => p.cumulative_share },
                { header: "By role", render: (p) => Object.entries(p.by_role).map(([r, n]) => `${ROLE_LABEL[r] ?? r} ${n}`).join(" · "), sortable: false },
                { header: "Last opened", render: (p) => (p.last_day ? fmt(p.last_day) : "—"), value: (p) => p.last_day ?? "" },
              ]} />
            </Card>
          )}
          {d.never_opened.length > 0 && d.total > 0 && (
            <Card title={`Not opened in this period (${d.never_opened.length})`}>
              <p className="small muted">{d.never_opened.map((p) => `${p.title} (${p.section})`).join(" · ")}</p>
            </Card>
          )}
        </>
      )}
    </>
  );
}
