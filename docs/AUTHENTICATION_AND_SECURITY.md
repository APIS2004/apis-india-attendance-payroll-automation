# Authentication and security

Full assessment and finding history: `docs/repository-intelligence/SECURITY_ASSESSMENT.md`; CI scans:
`docs/devops/SECURITY_PIPELINE.md`; audit of the current state: `docs/audit/PHASE_A_AUDIT.md` §6.

## Sign-in (`AUTH_MODE=local`, production)

| Control | Implementation |
|---|---|
| Passwords | bcrypt hashes only (`security/authentication.py`); policy enforced on every new password |
| Bootstrap | `main.py init-db` creates `root` from `APP_BOOTSTRAP_PASSWORD` in `.env` **only when no user exists**; the account must change its password at first sign-in and until then every other API answers 403. Remove the variable after setup — the monitor and the Command Centre warn while it is still set or the password is unchanged |
| Sessions | HttpOnly cookie with a signed token carrying a session version; sign-out, password change and admin actions (deactivate, role change, reset, "end sessions") revoke old tokens on the server; sliding idle timeout |
| Brute force | per-IP limit (10 failures / 10 min) plus per-account lockout; `main.py unlock-user` for recovery |
| CSRF | every unsafe API request must carry `X-APIS-Request: 1` (forces a CORS preflight cross-origin); the frontend sends it |
| Host | requests with an unexpected Host header are refused (DNS rebinding) |
| Headers | CSP, `X-Content-Type-Options`, `Referrer-Policy`, `Cache-Control: no-store` on the API |
| No-login mode | `AUTH_MODE=none` only answers loopback Host names (this PC only); not for production |

## Roles (2–3 users)

| Role (shown as) | Permissions |
|---|---|
| Administrator (`ADMIN`) | everything: users, audit log, settings, sync control, uploads, emails, and **`VIEW_PAYROLL`** (P12: Pocket HRMS latest salary and expense claims) |
| HR Operator (`HR`) | view, upload files and send emails, maintain employee masters |
| Management / HOD (`VIEWER`) | dashboards, reports and exports, read-only |

`VIEW_PAYROLL` belongs to ADMIN only by default. Giving it to HR is HR's decision (`config/security.yaml`, then `main.py init-db`).

Every route checks its permission on the server (`api/deps.py: require`); the menu only hides what the server refuses.
**Open:** a Management / HOD user still sees all departments (data scoping needs a decision on how users map to HODs).

## Secrets

`.env` on the server only (never in Git; gitleaks scans the full history in CI): `APP_SECRET_KEY`,
`POCKET_HRMS_AUTH_TOKEN`, `GMAIL_CLIENT_ID` / `_SECRET` / `_REFRESH_TOKEN`, optional `APP_BOOTSTRAP_PASSWORD`. Logs are
JSON with secret redaction; the Pocket HRMS token is masked in `repr` and errors; API errors return generic messages.

## Files and data

- Uploads: size limits (Module 1 10 MB, Bizom 25 MB), extension allow-list, signature checks, no macros / encrypted /
  archives / binary CSV, row caps — the same inspection for Module 1 and Module 2 (`ingestion/file_inspector.py`).
- Excel is written with formulas disabled; every CSV export (server and browser) prefixes formula-like text (`core/safecsv.py`).
- ORM only (no string SQL); Jinja autoescape; JSON embedded in dashboards is escaped.
- Bizom phone numbers are never stored; phone IMEIs only as keyed codes; locations and photo links kept 6 months.

## Audit

`audit.user_activity_log`: sign-ins (success / failure), uploads, email sends, settings, users, Module 1 actions, and
every Module 2 change (route, parameters, outcome, user — never bodies or file contents). Administration → Audit log.

## Remaining items (need a decision or server access)

SEC-02 run the always-on task as a least-privilege service account and close the direct port · SEC-04 HOD scoping ·
SEC-03 a dedicated phone-code key (changes every stored code: needs approval) · IIS TLS configuration **NOT VERIFIED**.
