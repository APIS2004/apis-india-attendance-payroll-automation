/** Joiners, leavers, notice periods, work anniversaries and the next holidays, from the Pocket HRMS employee master. */
import { useState } from "react";
import { useApi } from "../../api/useApi";
import { ErrorNotice, Loading } from "../../components/ui";
import { formatDate } from "../../format";

interface Person { code: string; name: string; department: string | null; designation: string | null; location: string | null;
  category: string | null; date: string | null; last_day?: string | null; years?: number }
interface Holiday { date: string; name: string | null; locations: string[]; optional: boolean; days_away: number }
interface Events { joiners: Person[]; leavers: Person[]; notice: Person[]; anniversaries: Person[]; holidays: Holiday[]; window_days: number; source: string }

const SHOW = 5;

function List({ title, people, empty, detail }: { title: string; people: Person[]; empty: string; detail: (p: Person) => string }) {
  const [all, setAll] = useState(false);
  const shown = all ? people : people.slice(0, SHOW);
  return (
    <section className="ev-col" aria-label={title}>
      <h3>{title} <span className="ev-n">{people.length}</span></h3>
      {people.length === 0 ? <p className="muted small">{empty}</p> : (
        <ul className="ev-list">
          {shown.map((p) => (
            <li key={`${p.code}-${p.date}`}>
              <span className="ev-avatar" aria-hidden="true">{p.name.split(/\s+/).map((w) => w[0]).slice(0, 2).join("").toUpperCase()}</span>
              <span className="ev-who">
                <strong>{p.name}</strong>
                <span>{[p.designation, p.department].filter(Boolean).join(", ") || p.code}</span>
              </span>
              <span className="ev-when">{detail(p)}</span>
            </li>
          ))}
        </ul>
      )}
      {people.length > SHOW && <button type="button" className="link-btn small" onClick={() => setAll((v) => !v)}>{all ? "Show fewer" : `Show all ${people.length}`}</button>}
    </section>
  );
}

export function PeopleEvents() {
  const { data, error } = useApi<Events>("/v1/command-centre/people-events");
  if (!data) return error ? <ErrorNotice error={error} /> : <Loading lines={3} />;
  const d = (iso: string | null | undefined) => (iso ? formatDate(iso) : "date not set");
  return (
    <>
      <div className="ev-grid">
        <List title={`New joiners, last ${data.window_days} days`} people={data.joiners} empty="Nobody joined." detail={(p) => `Joined ${d(p.date)}`} />
        <List title="Serving notice" people={data.notice} empty="Nobody is serving notice." detail={(p) => `Last day ${d(p.last_day)}`} />
        <List title={`Left, last ${data.window_days} days`} people={data.leavers} empty="Nobody left." detail={(p) => `Last day ${d(p.date)}`} />
        <List title="Work anniversaries this week" people={data.anniversaries} empty="None this week."
          detail={(p) => `${p.years} year${p.years === 1 ? "" : "s"} on ${d(p.date)}`} />
        <section className="ev-col" aria-label="Next holidays">
          <h3>Next holidays</h3>
          {data.holidays.length === 0 ? <p className="muted small">No holidays from Pocket HRMS yet.</p> : (
            <ul className="ev-list ev-hol">
              {data.holidays.map((h) => (
                <li key={h.date}>
                  <span className="ev-cal" aria-hidden="true">
                    <b>{new Date(`${h.date}T00:00:00`).getDate()}</b>
                    <span>{new Date(`${h.date}T00:00:00`).toLocaleDateString("en-IN", { month: "short" })}</span>
                  </span>
                  <span className="ev-who">
                    <strong>{h.name ?? "Holiday"}{h.optional ? " (optional)" : ""}</strong>
                    <span>{h.locations.length} location{h.locations.length === 1 ? "" : "s"}</span>
                  </span>
                  <span className="ev-when">{h.days_away === 0 ? "today" : h.days_away === 1 ? "tomorrow" : `in ${h.days_away} days`}</span>
                </li>
              ))}
            </ul>
          )}
        </section>
      </div>
      <p className="muted small">Source: {data.source}.</p>
    </>
  );
}
