# APISIQ, the HR Assistant (Groq + Google Gemini; local model ready)

A drafting and policy helper for the HR team, opened from **APISIQ** (the beehive, bottom-right). Administrators and HR
Operators have it (permission `USE_AI`); Management / HOD users do not. It is **off** until switched on on the server.

## Portal data and actions (since Dec-2026)

HR asked for the assistant to read the whole application, read-only, and to start syncs, daily jobs and month-end
reports on command. How that works:

- **Reading.** In Quick Assist (and Auto, for data questions) the assistant calls the portal's own read endpoints
  in-process **as the signed-in user** (`ai/portal.py`). It sees exactly what that user can see on screen; a page the user
  cannot open returns "not authorised" to the assistant too. Downloads (Excel, PDF, payslips, previews) and the sign-in and
  AI routes are refused. Each read is shown in the answer ("Read N portal pages") and audited (page paths only).
- **Exact answers from the database (`query_data`, Dec-2026).** For counts, totals, lists and person lookups the assistant
  writes one read-only SQL `SELECT` and the database computes the answer. The connection is opened read-only by SQLite;
  an authorizer checks every table and column the query touches against the asking user's permissions (payroll tables
  only with VIEW_PAYROLL, users / audit only for administrators) and never allows password hashes, bank account, PAN,
  IFSC, UAN, PF / ESI numbers or email bodies. One statement, at most 200 rows and 4 seconds. Each query is shown in the
  answer ("Query SELECT ...") and counted in the audit (never its text).
- **Limits.** On Groq's free tier (8,000 tokens per minute) a data question costs about 2,500-5,000 tokens, so only one
  or two can be answered per minute; a short "try again in N s" is waited out automatically. A paid Groq plan removes
  this limit.
- **Actions.** The assistant can only *propose* a Pocket HRMS sync, a Head Office or Field Sales daily job, or month-end
  reports. The user sees a card and must click **Confirm and run**; the browser then calls the normal endpoint with the
  user's own permissions (job locks, audit log exactly as for the buttons). Daily jobs keep emails waiting for approval
  unless the user explicitly asked to send now. Changing the times of the Windows scheduled tasks stays with HR-IT.
- **Auto mode** (default) sends questions about portal data or actions to Quick Assist (Groq, with the tools above) and
  drafting / long analysis to Deep Analyst (Gemini). **Gemini never receives portal data**: earlier answers built from
  portal data are withheld from it. Its tool format for this API could not be confirmed, and Gemini's paid tier is not
  confirmed for this key.
- **Switch:** `AI_DATA_ACCESS=false` in the server `.env` turns portal reading and actions off (the assistant then only
  gives general HR help).
- **Masking:** on the data route, employee codes and emails are kept (they are what the question is about); PAN, Aadhaar,
  phone, account numbers and IFSC are still masked.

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

## Exact figures (fixed tools)

For the common questions the data route calls tested lookups instead of writing SQL: `get_headcount`,
`get_attendance`, `get_leave`, `get_pay_summary` (needs `VIEW_PAYROLL`), `get_sync_status`, `get_data_issues`, and
`calculate` for arithmetic. `query_data` stays for everything else.

## Answer cache

The same single data question from a user with the same permissions, while the data has not changed, is answered
from `ai.answer_cache` (default 15 minutes, `ai.answer_cache_minutes`; 0 switches it off). Any change to the data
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
