# Branching Strategy — proposed (not yet applied)

## 1. Current practice (verified)

- Single long-lived branch `main`, **unprotected**; direct pushes are normal (4 direct pushes on 2026-11-28 after PR #1).
- Commits follow a "change" + "Release: …" message pairing.
- The server auto-deploys whatever is on `main` (see ENVIRONMENT_ARCHITECTURE §4). **`main` is therefore the production branch today.**
- One GitHub account, apparently shared by the people who commit.

## 2. Adapted target

Because the server already deploys `main`, the least disruptive design is to keep **`main` = production** and add **`develop`** as the integration branch. That matches the requested structure **and** needs no server change in the first phase.

```
main            ← production. Only changed by an approved PR from develop (release) or hotfix/*.
 │                 The server's 5-minute sync deploys it (later: deploys only CI-green, tagged commits).
 ├── develop    ← integration. All feature/bugfix PRs land here first. Deployed to STAGING (phase C).
 │    ├── feature/<short-name>     new functionality
 │    ├── bugfix/<short-name>      non-urgent fixes
 │    └── claude/<session-name>    branches created by Claude Code sessions (treated like feature/*)
 └── hotfix/<short-name>           urgent production fix: from main → PR to main → merged back to develop
```

| Branch | Created from | Merges into | Who | Protection (target) |
|---|---|---|---|---|
| `main` | — | — | release PRs only | PR required, CI checks required, no force-push, no deletion, linear or merge commits, "include administrators" |
| `develop` | `main` (once) | `main` via release PR | integration | PR required, CI checks required, no force-push |
| `feature/*`, `bugfix/*`, `claude/*` | `develop` | `develop` | any developer / Claude | none (CI runs on PR) |
| `hotfix/*` | `main` | `main`, then `develop` | on-call | none |

Releases: each merge to `main` gets an annotated tag `vYYYY.MM.DD.N` (e.g. `v2026.12.02.1`) — used for traceability and rollback (DEPLOYMENT_ARCHITECTURE §4).

## 3. Rules

1. Never commit directly to `main` or `develop` (enforced by protection once enabled).
2. One branch per feature/fix; keep it short-lived; rebase or merge `develop` in before the PR.
3. Every PR: green CI, description of the change + risk + test evidence, linked to the business request.
4. Changes touching **counting rules, routing, mail sending, migrations, cleanup/retention, security** need a named reviewer from HR-IT and a test that would fail without the change.
5. A migration PR must state: backward compatible? needs backup? expected duration on production DB size.
6. No dependency bumps bundled with features (one pin at a time — `requirements.txt` policy).
7. Docs-only PRs still restart production when merged to `main` today (R13) — batch them into releases.

## 4. Constraints to resolve (need your decision)

| Constraint | Why it matters | Options |
|---|---|---|
| Shared single account | GitHub does not let an author approve their own PR, so "required approvals ≥ 1" would block all merges | (a) create individual accounts in a GitHub **organisation** (recommended); (b) for now require PR + CI but 0 approvals, and record the reviewer in the PR description |
| Plan for private repos | Branch protection / rulesets on private repos of a **Free** personal account are not available (`NOT VERIFIED` which plan is active) | upgrade to Pro/Team, or move the repo into an organisation on Team |
| Claude session branch naming | this environment pushes to `claude/<name>` only | keep `claude/*` as an accepted feature-branch prefix targeting `develop` |
