# Security Pipeline

Application-level findings are in `docs/repository-intelligence/SECURITY_ASSESSMENT.md` (SEC-01 … SEC-12). This document covers the **delivery pipeline**.

## 1. Evaluation

| Area | Current state (verified) | Target |
|---|---|---|
| Secret scanning | none in GitHub; manual grep found no secrets in tracked files; `.gitignore` excludes `.env`, `*.pem`, `*.key`, data files | gitleaks in CI on every PR + full-history scan once; GitHub push protection if the plan allows |
| Dependency vulnerabilities | never scanned | `pip-audit` + `npm audit --omit=dev` in CI (blocking at high); monthly scheduled run |
| SAST | none | `bandit` (report-only → blocking after baseline); `tsc` strict already |
| AuthN/AuthZ | strong core, gaps SEC-01 (Host header), SEC-04 (module permission mismatch) | regression tests for both before fixing |
| API security | CSRF header, CSP, no-store, sandboxed HTML | add Host allow-list; keep CSRF test in CI |
| Database access | SQLite file; access = whoever can read the file on the server | NTFS ACL: service account + admins only (`ACCESS REQUIRED` to verify) |
| Sensitive configuration | `.env` on the server only | ACL check in runbook; never in GitHub |
| Deployment credentials | server pulls from a **private** repo with an unknown credential (R12) | **read-only** credential scoped to this one repo: a fine-grained PAT with `Contents: read` + `Actions: read` (the second is needed so the server can confirm CI is green — a deploy key alone cannot call the API), stored in Windows Credential Manager for the service account; no write scope on the server |
| Supply chain | pins exact versions; `install.ps1` upgrades pip unpinned; actions not pinned (none yet) | pin pip in install; pin actions by SHA; `npm ci` (lockfile) instead of `npm install` on the server |
| Who can change production | anyone with the shared account can push to `main` | protected `main`, individual accounts, required checks |

## 2. Secrets management

| Secret | Where it lives | Rule |
|---|---|---|
| `GMAIL_CLIENT_ID/SECRET/REFRESH_TOKEN`, `APP_SECRET_KEY` | server `app\.env` | never in GitHub (not even GitHub Secrets — CI never needs them; tests use fakes) |
| Server → GitHub read credential | server (deploy key or Windows Credential Manager) | read-only, single repo, rotated yearly |
| CI tokens | `GITHUB_TOKEN` (automatic, `contents: read`) | workflow `permissions:` minimal |
| Future staging `.env` | staging folder on the server | separate `APP_SECRET_KEY`; **no** Gmail refresh token (email `mode: test`) |

GitHub Secrets are only needed later if CI pushes anything to the server — the recommended pull design avoids that entirely, so **no production credential is ever stored in GitHub**.

## 3. Never commit

Production `.env` or any credential; database files/backups (`*.db` is ignored); HR exports (`*.xlsx/*.csv/*.xls` ignored); outbox `.eml`; logs; screenshots of real employee data. CI secret scanning + `.gitignore` enforce this; reviewers check the PR file list.

## 4. Least privilege on the server (proposed)

| Component | Account | Rights |
|---|---|---|
| Web app + jobs | dedicated service account (e.g. `APIS\svc_attendance`), **not SYSTEM** | modify on `data\`, read+execute on `app\` |
| Deploy/sync task | same service account or a separate deploy account | modify on `app\`, start/stop the web task, read on `data\backups` |
| Interactive admins | named Windows accounts | as today |
| Firewall | only IIS 443 inbound; remove the TCP 8000 rule if IIS is used | (change needs approval) |

## 5. Pipeline security gates

1. PR: gitleaks, pip-audit, npm audit, bandit (report), tests.
2. Release PR: same + human review of migrations and dependency changes.
3. Deploy (server side): deploy only a commit whose CI is green (checked via the GitHub API with the read-only credential) — DEPLOYMENT_ARCHITECTURE §4.
