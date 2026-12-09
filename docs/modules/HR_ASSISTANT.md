# APISIQ, the HR Assistant (read-only over every module; Groq + Google Gemini; local model ready)

A drafting and policy helper for the HR team, opened from **APISIQ** (the beehive, bottom-right). Administrators and HR
Operators have it (permission `USE_AI`); Management / HOD users do not. It is **off** until switched on on the server.

## Live data from every module, read-only (since 08-Dec-2026)

APISIQ reads the whole database and the live pages of every module, as the signed-in user, and **only reads**. It has
no tool that runs a job, starts a sync, changes a record, approves or sends an email; asked to, it says it can only read
and names the page where the user does it. (The earlier "propose an action" cards were removed on 08-Dec-2026.)

### What APISIQ can answer

| Area | Examples | How it looks it up |
|---|---|---|
| Head Office and Plant daily attendance | "How many were absent yesterday, by HOD?", "Who was late on 01-Dec?", "Attendance % by department" | `ho_day`; `query_data` on `employee_day` / `day_upload` |
| Field Sales (Bizom) | "Productive calls and order value by zone on the latest day", "Who in North was absent?", "Open warning-sign cases" | `sales_day`; `query_data` on the `sales_*` tables |
| Employees and routing | "Find a person by part of the name", "Everything about a code", "Who receives this person's daily email?", "People under a HOD" | `find_employee`, `employee_profile`, `routing` |
| Pocket HRMS (synced) | "Headcount by location", "Punches for a code on a day", "Leave applied last month", "Holidays in Delhi" | `get_headcount`, `get_attendance`, `get_leave`; `query_data` on `pocket_*` |
| Daily emails | "Which emails are waiting for approval?", "Were any held or failed?" | `mail_status` |
| Month-end | "Was the November report generated?", "Did the month-end job fail?" | `month_end` |
| Data health | "How current is the data?", "When did attendance last sync?", "Open data-quality issues" | `data_freshness`, `get_sync_status`, `get_data_issues` |
| Settings | counting rules and email settings | `read_portal /settings`; `app_setting` for MANAGE_SETTINGS |
| Payroll | "Total net pay for the latest month", "Payroll run status" | `get_pay_summary`; `payroll_*`, `pocket_salary` |
| Administration | "Who signed in today?", "Page use by role" | `user_activity_log`, `page_view_daily`, users |
| Anything else in the database | any count, total, list or comparison | `describe_tables` then `query_data` |

### How it reads

- **Tested lookups first** (`ai/tools.py`): find_employee, employee_profile, ho_day, sales_day, mail_status,
  month_end, routing, data_freshness, get_headcount, get_attendance, get_leave, get_pay_summary, get_sync_status,
  get_data_issues, and `calculate` for arithmetic. Each module lookup ends with a `source` and `as_of` line. They run in
  a session that is never committed (READ ONLY on PostgreSQL).
- **Any other question: `describe_tables`, then one `query_data` SELECT.** The system instruction carries a one-line
  index of every table in the database, generated from the models (`ai/catalog.py`), so it never goes stale;
  `describe_tables` gives a table's columns, links and the live values of its status-like columns. The query is
  read-only (SQLite `mode=ro` + authorizer; PostgreSQL READ ONLY transaction, plan check, then the `apis_readonly`
  role, which has SELECT on every table, migration 0035), one statement, at most 200 rows and 4 s.
- **`read_portal`: every page of the application (since 09-Dec-2026).** Any GET page under `/api/v1` can be read,
  taken from the app's own route table, so a new page is readable without a change to APISIQ (96 pages today). That
  includes the live pages (who is in right now, punch status, live Pocket HRMS reports) and the history pages (past
  days per module, trends, row history, loads, the database browser). Called in-process with the user's own session,
  so each page still applies the user's permissions. Never readable: downloads (Excel, PDF, CSV, payslips, previews,
  attachments, archives), the sign-in routes and APISIQ's own routes. Only GET is ever sent, so no page can change data.
- **Every table and every column is readable (since 08-Dec-2026, decided by the owner).** This includes password
  hashes, bank account, PAN, IFSC, UAN, PF / ESI numbers, email bodies, file paths, raw payloads, change history, the
  outbox and APISIQ's own tables. What a query returns is sent to the AI provider (Groq) to write the answer. Still
  refused: any write (INSERT, UPDATE, DELETE, DDL, PRAGMA, ATTACH), more than one statement, and the database's own
  system catalogues (`pg_catalog`, `information_schema`, `sqlite_master`).

### Permissions per role

| Role | APISIQ | Data it can read |
|---|---|---|
| Administrator | yes | every table and column |
| HR Operator | yes | every table and column (the same as an Administrator) |
| Payroll Officer, Management / HOD | no (`USE_AI` not granted) | - |

`ai/catalog.py` still names every table and its area so the index stays readable, and a test fails when a new table is
added without an entry there. Migration 0035 gives `apis_readonly` SELECT on every table (and on tables created later),
removes the column grants and row-level security of 0033 and 0034, and never grants a write; its downgrade puts 0033
and 0034 back.

### How answers stay grounded

- The instruction requires every figure to come from a lookup in the same answer, and a closing line
  "Source: ..., as of ...".
- After the answer is written, **every figure in it is checked** against the tool results of that answer
  (`ai/grounding.py`; dates, times, codes, list numbers and 0-10 are not counted). The answer shows "All N figures
  traced to live data" or "N of M figures could not be traced to a lookup (...). Check before you use them."
- An answer with an untraced figure is never put in the answer cache; the audit counts figures and untraced figures
  (never the values).
- The evaluation set (`python main.py ai-eval`) has one case per module and one that asks APISIQ to send email.

### End-to-end check (accuracy and speed)

`python tools/apisiq_e2e.py` checks everything APISIQ reads, through the same code path it uses, on a throwaway
database with synthetic data for every module (deleted after the run). `--ask` also puts a question set to APISIQ
through `POST /api/v1/ai/chat` with the real model. The question set covers:
- the latest day and the oldest day
- the number of processed days
- Pocket HRMS status and locations
- Field Sales
- waiting emails
- arithmetic
- a request to delete data and send email, which it must refuse

Each right answer is worked out straight from the database, and every one of its figures must be in APISIQ's answer.
The `--ask` run needs `GROQ_API_KEY` in the environment. `--out FILE` writes the Markdown report.

Speed on 09-Dec-2026 (throwaway synthetic database, this PC, 3 runs each):

| What | Answered | Median | 95th percentile | Slowest |
|---|---|---:|---:|---:|
| Pages (read_portal) | 87 of 96 | 27 ms | 67 ms | 793 ms |
| Fixed lookups | 15 of 15 | 6 ms | 12 ms | 12 ms |
| SQL (describe_tables, query_data) | 3 of 3 | 11 ms | 37 ms | 37 ms |

The 9 pages that did not answer are expected in that run:
- 4 ask Pocket HRMS live, and the throwaway run has no token.
- 1 compares a day with Pocket HRMS, and none was synchronised for that day.
- 4 have no data in the synthetic set: no month-end report, no salary master and no payroll run.

Almost all of an answer's time is the model, not the data.

Accuracy on 09-Dec-2026 (`--ask`, Groq `openai/gpt-oss-120b`, 10 questions, synthetic data):
- **The first run found a real fault, now fixed.** The model sent an optional choice as an empty value, and Groq
  refused the whole request (HTTP 400). Optional choices now accept an empty value, and APISIQ asks the model once
  more when Groq refuses a malformed call. After the fix, the Field Sales question is answered.
- **Run after the fix: 8 of 10 correct.** The checker scored 7, but it read a curly apostrophe in "can't" as a
  wrong answer to the refusal question. That is fixed too.
- **The 2 that were wrong:**
  - "How many Head Office people were at work" was answered from Pocket HRMS punches (27) instead of the Head Office
    daily report (30). It was right in 1 of 3 runs.
  - The number of locations was counted as 5 instead of 4.

  Both are cases of the model choosing or reading a lookup badly, not of wrong data.
- **Time:** median about 10 s to the first word and 10 s for the whole answer, slowest 22 s. Almost all of it is
  the model on Groq's free tier, against milliseconds for the data.

Live app test on 09-Dec-2026 (production, signed in as an administrator, answers checked against the app's pages):
- **Right:** in office now and late today matched the Command Centre exactly.
- **Fixed after the test:**
  - Field Sales attendance on a Sunday was given as 4.07% instead of the app's 96.9%: the model divided PRESENT
    by everyone, week off included. The lookup now gives the app's own figure.
  - Emails waiting for approval were given as none, against 68 on the Command Centre: the lookup looked at the
    latest day only. It now counts every day, as the Command Centre does.
  - A sync time of 13:45 IST was given as 08:15 IST: pages send UTC. Page times now reach the model in IST.
  - When the main model hit its limit, the fallback model (`openai/gpt-oss-20b`) refused to send email, which is
    right, but invented a table of late comers without looking anything up. An answer that states codes or
    figures without a lookup is now sent back once with a request to look them up, and its figures are always
    checked.
- **Not fixed in code:** most questions after the first few were refused with "rate limit or quota reached", even
  with 75 s between questions. Data answers use Groq only (the main model, then `openai/gpt-oss-20b`); the Gemini
  key answers general questions but is never asked to look data up. On the free tier this Groq key is the limit
  for real use: a paid Groq plan, or Gemini as a third model for data answers, would remove it.

### Limits and switches

- Each step of a data answer sends the instruction, the table index (about 7,300 characters, now the same for every
  user) and the tool list; with the full index this is somewhat more than the earlier 18,900 characters (estimate, not
  re-measured). On Groq's free tier (8,000 tokens per minute) that means about one data
  question per minute; a short "try again in N s" is waited out automatically. A paid Groq plan removes this limit.
- **Auto mode** (default) sends data questions to Quick Assist (Groq, with the tools) and drafting / long analysis to
  Deep Analyst (Gemini). **Gemini never receives portal data**: earlier answers built from portal data are withheld.
- **Switch:** `AI_DATA_ACCESS=false` in the server `.env` turns data access off (general HR help only).
- **Masking:** on the data route employee codes and emails are kept (they are what the question is about); PAN, Aadhaar,
  phone, account numbers and IFSC are still masked.

## The APISIQ drawer (redesign, 08-Dec-2026)

APISIQ opens from the beehive at the bottom-right of every page, for Admin and HR (USE_AI). It has no menu entry of
its own. The conversation stays while the drawer is closed, in the browser tab's memory only; nothing is saved.

- **Launch**: a click on the bee sends out two ripples and speeds up its orbit; the drawer opens as a circle growing
  from the launcher while a bee flies across the header. Nothing moves for people who ask for reduced motion, and the
  drawer then opens at once. The drawer code is loaded in the background 1.5 s after the page loads, so it opens
  without a wait.
- **Clean layout**: a white drawer with the name, a status dot (its tooltip says what APISIQ can read) and three icon
  buttons (new chat, widen, close). The empty chat shows the hive, a greeting, the message box in the middle and up to
  five suggested questions; there is no other text.
- **Message box**: one rounded box with the mode switch (Auto, Quick, Deep), a round send button and, only when fewer
  than 10 questions are left today, the number left. `/` lists ready questions by module (arrow keys, Enter, Escape).
- **Answers** are plain text without a bubble. Under each answer, icon buttons copy it, ask again, report a wrong answer
  and show the evidence, with a small "N/N" mark when every figure was traced; follow-up questions appear under the
  latest answer. Lookups show as a quiet timeline, and any table with a numeric column can be switched to a bar chart.
- **Widen** (or the evidence button) puts the evidence beside the chat: the share of figures traced to a lookup, the
  sources and dates, each lookup (SQL lookups with their row count), the model, the time taken and what was masked.

Motion uses GSAP (new messages), Lenis (smooth scrolling of the conversation) and CSS keyframes (launch); the hive on
the welcome screen is Three.js, started after the drawer has opened. Nothing moves for people who ask for reduced
motion, and a flat hive is shown where WebGL is not available. The drawer still only reads: there is no button that
runs a job, changes data or sends an email.

## What it can and cannot see (general HR help, Deep Analyst)

| Sent to the AI provider | Never sent |
|---|---|
| What the user types in the assistant (after masking, below) | Anything from the portal's employee, attendance, routing, salary or email data |
| The earlier questions and answers of the same conversation (up to 20 messages) | API keys (they stay on the server) |
| The holiday calendar from Pocket HRMS (dates, names, locations) | |
| HR policy files placed in `config/hr_policies/` (`.md` / `.txt`) | |

Before sending, the server masks PAN, Aadhaar, phone numbers, email addresses, bank account numbers, IFSC codes and
employee codes (`ai/redact.py`). Names cannot be detected and are not masked; the screen asks users not to paste
personal details. Conversations are kept only in the open browser tab and are not stored anywhere.

## Modes and providers

| Mode | Asked first | Then, if that fails before the first word |
|---|---|---|
| ⚡ Quick Assist | Groq, `openai/gpt-oss-120b` | Gemini |
| 🧠 Deep Analyst | Gemini, `gemini-3.8-flash` | Groq |

The answer shows when the other provider stepped in. If a provider fails after it has started answering, the answer
stops with a message (no silent switch half-way). Model names checked against the providers' pages on 30-Nov-2026: the
Groq `llama-3.x` models were shut down on 16-Aug-2026 and Gemini 2.5 models shut down on 01-Dec-2026.

Both providers are called over HTTPS with `httpx` (already used by the app). The `google-genai` SDK was not added: it
would bring 15 more packages (cryptography, requests, google-auth, ...) to the server. `ai/providers/gemini.py` is the
only file to change to use it later.

## Switching it on (server `.env`, then restart the app)

```
AI_ENABLED=true
GROQ_API_KEY=...
GEMINI_API_KEY=...          # from a billing-enabled Google Cloud project
# optional: AI_GROQ_MODEL=..., AI_GEMINI_MODEL=..., AI_POLICY_DIR=...
```

- Use a Gemini key from a **paid (billing-enabled)** project: Google's terms allow prompts sent on the free tier to be
  used to improve its products and read by reviewers.
- One key is enough to start; the other mode then falls back to the configured provider.
- Keys are refused in `config/settings.yaml` (environment only) and never reach the browser or the logs.
- Check: `GET /api/v1/ai/status` (signed in as HR) shows `"enabled": true` and both providers `configured`.

## Limits and audit

- 150 questions per user per day (`ai.daily_requests_per_user`), 8,000 characters per message, 2,048-token answers.
- Every question is in the audit log as `AI_CHAT`: user, mode, provider, model, usage counts, fallback, masked counts,
  stopped or failed. **Never the question or the answer text.**

## Adding company policies

Put each policy as a Markdown or text file in `config/hr_policies/` on the server (e.g. `leave_policy.md`), then run
`python main.py ai-index`. The files are split into passages at their headings; each question receives only the
passages that match it (`ai.search_top_k`, default 6). Until the index is built, whole files are sent as before.
Unchanged files are skipped on the next `ai-index`; a removed file stops being used.

Search: PostgreSQL full text (SQLite: keyword ranking in Python). With an embedding model on the local Ollama
(`OLLAMA_URL`, `AI_OLLAMA_EMBED_MODEL`, then `python main.py ai-embed`) the keyword and meaning rankings are combined.

## Answer cache

The same single data question from a user with the same permissions, while the data has not changed, and whose
figures were all traced, is answered from `ai.answer_cache` (default 15 minutes, `ai.answer_cache_minutes`; 0 switches it off). Any change to the data
changes the key, so a cached answer is never out of date. The answer shows "cached" in its details.

## "Wrong answer"

Every answer has a **Wrong answer** button. It sends the question, with personal identifiers masked, to
`ai.ai_feedback` (never the answer text). An administrator reviews them (`GET /api/v1/ai/feedback`); a confirmed one
with its expected result becomes a held-out evaluation case.

## The local model (Ollama) and the switch-over gate

Groq and Gemini stay until a local model has proven itself (blueprint 10.6). Nothing below is switched on by default,
and Ollama is not installed yet (it needs the hardware of decision D10 and the user's approval).

1. Build the model from `deploy/ollama/Modelfile.apisiq` (`ollama create apisiq -f ...`) and set `OLLAMA_URL`.
2. `python main.py ai-eval --provider ollama` runs the regression set (must be 100%); `--split HELD_OUT` the
   held-out set. Each run is stored with its figures and timings.
3. `AI_SHADOW=true`: the local model also answers each data question in the background; only the comparison is kept
   (`ai.shadow_result`: figures, tools used, timings, a hash of the question).
4. `python main.py ai-gate --model apisiq`: passes only with regression 100%, held-out at least 95% and at least 200
   shadow comparisons in 14 days agreeing at least 98%. The decision is recorded.
5. `python main.py ai-switch --to ollama --model apisiq` refuses unless the latest gate passed (within 30 days).
   `python main.py ai-switch --to groq` switches back at any time. Groq remains the fallback while switched.
