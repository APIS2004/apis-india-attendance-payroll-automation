/** What APISIQ offers on screen: module cards, slash commands, suggestions per page and follow-up questions. */
import type { Mode, Step } from "./store";

export interface Suggestion { label: string; prompt: string; mode?: Mode }

export interface ModuleCard {
  key: string;          // also the slash command: /ho, /sales ...
  title: string;
  icon: string;         // name in components/icons
  blurb: string;
  accent: string;
  questions: Suggestion[];
  needs?: string;       // permission the questions need (payroll)
}

export const MODULES: ModuleCard[] = [
  { key: "ho", title: "Head Office & Plant", icon: "office", accent: "#1e5aa8", blurb: "Daily attendance, late, absent, by HOD",
    questions: [
      { label: "Latest day by HOD", prompt: "Summarise the latest Head Office and Plant attendance day: absent, late, and the HODs with the lowest attendance." },
      { label: "Who was absent?", prompt: "List the people absent on the latest Head Office day, grouped by HOD." },
      { label: "Late arrivals", prompt: "Who was late on the latest Head Office day, and by how many minutes?" }] },
  { key: "sales", title: "Field Sales", icon: "field", accent: "#f47230", blurb: "Bizom days, calls, orders, warning signs",
    questions: [
      { label: "Latest day by zone", prompt: "Summarise the latest Field Sales day by zone: people, productive calls and order value." },
      { label: "Absent in the field", prompt: "Who in Field Sales was absent on the latest day?" },
      { label: "Warning signs", prompt: "Which Field Sales warning-sign cases are still open?" }] },
  { key: "people", title: "Employees", icon: "employees", accent: "#00b894", blurb: "Find a person, profile, headcount",
    questions: [
      { label: "Find a person", prompt: "Find employee " },
      { label: "Headcount by department", prompt: "Give me the active headcount by department." },
      { label: "Joined this month", prompt: "Who joined this month, according to Pocket HRMS?" }] },
  { key: "routing", title: "Routing", icon: "route", accent: "#6c5ce7", blurb: "Who receives which daily email",
    questions: [
      { label: "Who gets a person's email?", prompt: "Who receives the daily attendance email for employee " },
      { label: "People under a HOD", prompt: "Which active employees are under HOD " },
      { label: "Routing problems", prompt: "Which employees in the routing master have a routing issue?" }] },
  { key: "mail", title: "Daily emails", icon: "mail", accent: "#d97706", blurb: "Waiting for approval, held, failed",
    questions: [
      { label: "Waiting for approval", prompt: "Which daily emails are still waiting for approval?" },
      { label: "Held or failed", prompt: "Were any daily emails held or failed in the last 7 days?" }] },
  { key: "pocket", title: "Pocket HRMS", icon: "database", accent: "#0f766e", blurb: "Punches, leave, holidays, syncs",
    questions: [
      { label: "Punched in today", prompt: "How many people punched in today, and how many are missing an out-punch?" },
      { label: "Leave this month", prompt: "How much leave and on-duty was applied this month, by type?" },
      { label: "Upcoming holidays", prompt: "What are the next holidays in the Pocket HRMS calendar?" }] },
  { key: "month", title: "Month-end", icon: "reports", accent: "#14213d", blurb: "Reports and month-end jobs",
    questions: [
      { label: "Last month's report", prompt: "Has the month-end report been generated for last month, for both modules?" }] },
  { key: "fresh", title: "Data health", icon: "automation", accent: "#16a34a", blurb: "How current, syncs, data issues",
    questions: [
      { label: "How current is the data?", prompt: "How up to date is each data source right now?" },
      { label: "Data-quality issues", prompt: "Are there any open data-quality issues?" }] },
  { key: "payroll", title: "Payroll", icon: "payroll", accent: "#b45309", blurb: "Salary totals and runs", needs: "VIEW_PAYROLL",
    questions: [
      { label: "Latest salary totals", prompt: "What are the latest salary totals from Pocket HRMS?" },
      { label: "Payroll run status", prompt: "What is the status of the latest payroll run?" }] },
  { key: "draft", title: "Drafting", icon: "assistant", accent: "#7c3aed", blurb: "Letters, policies, templates",
    questions: [
      { label: "Draft a leave application", mode: "quick",
        prompt: "Draft a short, formal leave application email from an employee to their reporting manager. Leave placeholders for name, dates, leave type and reason." },
      { label: "Appraisal self-review template", mode: "deep",
        prompt: "Create an annual appraisal self-review template for APIS India employees: sections, guiding questions, a rating scale and space for goals for next year. Present it as a table where useful." },
      { label: "New joiner onboarding guide", mode: "deep",
        prompt: "Prepare a new joiner onboarding guide for APIS India: a checklist for day 1, week 1 and month 1, documents to collect, and who is responsible for each step (HR, manager, IT, admin)." }] },
];

export function modulesFor(permissions: string[] | undefined, dataOn: boolean): ModuleCard[] {
  return MODULES.filter((m) => (m.key === "draft" || dataOn) && (!m.needs || !permissions || permissions.includes(m.needs)));
}

/** Suggestions for the page the user has open (by page slug). */
export const PAGE_SUGGESTIONS: [RegExp, Suggestion[]][] = [
  [/^command-centre$/, [{ label: "What needs my attention today?", prompt: "What needs HR's attention today? Use the Command Centre." }]],
  [/^(reports|employee-report|analytics)$/, [{ label: "Summarise the latest day", prompt: "Summarise the latest Head Office attendance day: totals, absent, late, and the HODs with the lowest attendance." }]],
  [/^(mail|sales-mail)$/, [{ label: "Emails waiting for approval", prompt: "Which daily emails are still waiting for approval, and for which days?" }]],
  [/^(upload|api-mode|api-mode-settings|sales-upload)$/, [{ label: "What still needs uploading?", prompt: "What does Pocket HRMS cover today and what is still manual? Use the API coverage." }]],
  [/^(automation|sales-automation)$/, [{ label: "Job schedule and last runs", prompt: "When do the scheduled jobs run, and how did the last runs go?" }]],
  [/^sales/, [{ label: "Warning signs to check", prompt: "Which Field Sales warning signs still need checking?" }]],
  [/^employees$/, [{ label: "Who gets a person's email?", prompt: "Who receives the daily attendance email for employee " }]],
  [/^payroll/, [{ label: "Latest payroll run", prompt: "Summarise the latest payroll run and anything waiting for approval." }]],
];

export function pageSuggestions(page: string | undefined): Suggestion[] {
  return PAGE_SUGGESTIONS.find(([re]) => page && re.test(page))?.[1] ?? [];
}

/** Questions that follow naturally from the lookups an answer used. */
const FOLLOW_UPS: Record<string, Suggestion[]> = {
  ho_day: [{ label: "By department", prompt: "Show the same day by department." },
           { label: "List the absent", prompt: "List the absent people for that day with their HOD." },
           { label: "Compare with the day before", prompt: "Compare that day with the processed day before it." }],
  sales_day: [{ label: "By manager", prompt: "Show the same Field Sales day by manager." },
              { label: "List the absent", prompt: "List the Field Sales people absent that day." }],
  find_employee: [{ label: "Full profile", prompt: "Show the full profile of the first person found." }],
  employee_profile: [{ label: "This month day by day", prompt: "Show that person's attendance this month day by day." },
                     { label: "Who gets their email?", prompt: "Who receives that person's daily attendance email?" }],
  mail_status: [{ label: "Why held?", prompt: "Why were the held emails held?" }],
  month_end: [{ label: "Month-end job errors", prompt: "Did any month-end job fail, and with what error?" }],
  data_freshness: [{ label: "Open data issues", prompt: "Are there any open data-quality issues?" }],
  get_headcount: [{ label: "By location", prompt: "Show the active headcount by location." }],
};

export function followUps(steps: Step[] | undefined): Suggestion[] {
  const seen = new Set<string>();
  const out: Suggestion[] = [];
  for (const s of steps ?? []) {
    if (s.status !== "done" || !s.tool) continue;
    for (const f of FOLLOW_UPS[s.tool] ?? []) {
      if (!seen.has(f.label)) { seen.add(f.label); out.push(f); }
    }
  }
  return out.slice(0, 3);
}
