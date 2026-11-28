# Deployment Architecture — target design

## 1. Mechanism options (evaluated against the actual server)

| Option | Fit | Verdict |
|---|---|---|
| **Pull-based sync (existing `sync_from_github.ps1`)** | already built and (apparently) running; outbound HTTPS only; no inbound ports; no GitHub secrets for production | **Recommended — harden it, don't replace it** |
| Self-hosted GitHub Actions runner on the server | native environment approvals, but installs an always-on agent that executes workflow code on the HR data server; workflow edits on any branch could run there | Not recommended now; reconsider for an isolated staging box |
| SSH/WinRM push from GitHub | needs inbound access + production credentials in GitHub Secrets | Rejected |
| Containers | no Docker on the server; Windows + SQLite file design | Rejected (unnecessary change) |
| Existing company automation | none found in the repo (`NOT FOUND`); ask IT | Open question |

## 2. Target pipeline

```mermaid
flowchart TB
  PR["PR → develop"] --> CI1["CI (tests, build, security)"]
  CI1 --> DEV["develop"] --> STG["Staging sync (server, port 8100, synthetic data)"]
  DEV --> RPR["Release PR develop → main<br/>+ approval"]
  RPR --> MAIN["main"] --> CI2["CI on main + release artifact"]
  CI2 --> TAG["Tag vYYYY.MM.DD.N (= deployment approval)"]
  TAG --> SYNC["Production sync (server)"]
  subgraph SYNC_STEPS["Hardened sync_from_github.ps1 (phase B)"]
    direction TB
    S1["1 Find newest release tag; skip if already deployed"]
    S2["2 Verify CI conclusion = success for that SHA (GitHub API, read-only token)"]
    S3["3 Deployment window check (not 08:45–11:15 IST, not during a running job lock)"]
    S4["4 Record pre-state: current SHA, timestamp → deployments.jsonl"]
    S5["5 main.py backup (verified) — mandatory if migrations changed"]
    S6["6 Prepare: checkout tag into a new release folder / venv sync / dist from CI artifact"]
    S7["7 main.py check; init-db (migrations)"]
    S8["8 Switch + restart web; only if code changed (skip for docs-only)"]
    S9["9 Verify: /api/health JSON status == ok, /api/v1/auth/me, version == tag SHA"]
    S10["10 Success → log; Failure → stop, keep diagnostics, roll back code (not DB), alert"]
    S1-->S2-->S3-->S4-->S5-->S6-->S7-->S8-->S9-->S10
  end
  SYNC --> SYNC_STEPS
```

## 3. What "deployment approval" means here

With one shared account, a GitHub "required reviewer" cannot be enforced (BRANCHING_STRATEGY §4). The approval is therefore made explicit and auditable in two places:
1. the release PR into `main` (description = release checklist; approval comment by the approver), and
2. **creating the release tag** — the server deploys tags, not every commit on `main`. Until a tag exists, merged code is not deployed.

When individual accounts / a paid plan exist, add a GitHub Environment `production` with required reviewers on the tag workflow for a native approval record.

## 4. Implementation status (approved 2026-11-28; delivered in the PR from `claude/festive-brown-eg2gn9`)

| Item | Status |
|---|---|
| CI workflow, PR template | **done** in the repo |
| `develop` branch | **created** on GitHub |
| Branch protection on `main`/`develop` | **not done — needs the repository owner in GitHub Settings** (no API access from Claude; plan-dependent) |
| `/api/health` 503 when not ready + `version` | **done** (app) |
| Host allow-list (SEC-01) | **done**: enforced in no-login mode; in sign-in mode once `API_ALLOWED_HOSTS` is set |
| Hardened `sync_from_github.ps1` (CI gate, windows, job locks, backup, docs-only no-restart, port-based restart check, JSON health + version, rollback, `deployments.jsonl`) | **done in the repo — not yet running on the server** (see §4.1) |
| `register_github_sync.ps1 -User` (service account, runs without sign-in) | **done in the repo**; needs to be run on the server |
| `main.py monitor`, `run_monitor.ps1`, `register_monitor.ps1` | **done**; registration on the server pending |
| Staging: `setup_staging.ps1`, `.env.staging.example` | **done**; one-time run on the server pending |
| Release tags `v*` / `-Mode tag` | available; the server stays in `commit` mode (deploys CI-green `main`) until you switch |

### 4.1 What happens when the PR is merged (verified from the scripts)
1. Within 5 minutes the **currently running (old) sync script** deploys the merge: pull, `check`, `init-db` (no new migrations), restart. One short restart — merge outside 08:45–11:15 IST.
2. From then on the **new script** runs. For every later change it requires all GitHub checks of the commit to be green, read with **GitHub CLI on the server**. If `gh` is not signed in there with read access, deployments **pause** (logged once as `CI unavailable`, exit 7) — production keeps running the last good version. Fix: `gh auth login` as the account running the task, with a fine-grained token (this repo, Contents: read, Actions: read). Emergency override: add `-SkipCiCheck` to the task's arguments (documented in the runbook).
3. Code deploys now take a database backup first and do not run in the job windows; docs-only changes no longer restart the app.

## 4a. Original change list (for reference)

### Phase A — GitHub only (no server or production impact)
1. Create `develop` from `main`.
2. Add `.github/workflows/ci.yml` (CI_PIPELINE.md), PR template.
3. Protect `main` and `develop` (if the plan allows): PR required, required checks, no force-push.
   *Effect on production: none — the server still deploys `main`, but `main` can now only change through CI-green PRs.*

### Phase B — harden the server sync (needs someone with server access)
Changes to `deploy/scripts/sync_from_github.ps1` (reviewed in a PR, then copied/pulled to the server):
- deploy **tags** (`v*`) instead of every `main` commit;
- check CI status via `gh api repos/{owner}/{repo}/commits/{sha}/check-runs` (gh is already on the server's PATH) — refuse if not all success;
- deployment window + skip while a job lock exists in `data\files\locks`;
- **pre-deploy backup** via `main.py backup` and verify its result (refuse to migrate if it fails);
- install dependencies **before** switching code (or into a new venv), and use `npm ci` — or download `frontend-dist` from the CI artifact so the server no longer builds;
- skip restart for changes outside code paths;
- health check must parse JSON `status == "ok"` and check the running version (see app change below);
- on failure: `git checkout <previous SHA>`, reinstall if needed, restart, alert HR-IT; **do not** downgrade the database;
- append a JSON line per deployment to `data\logs\deployments.jsonl` (sha, tag, start/end time, steps, result, backup file).
- Re-register the sync task under the service account with "run whether user is logged on or not" (fixes R8/R9).

Small application changes (separate PRs, tests first):
- `/api/health` → HTTP **503** when `not_ready`; include `"version": <commit SHA>` read from `build-info.json` (no internal detail).
- `TrustedHost` allow-list (SEC-01).

### Phase C — staging
Second checkout `C:\APIS_Attendance_Automation_staging\app` tracking `develop`, own `.env` (port 8100, `APP_ENV=testing` or `development`, `AUTH_MODE=local`, separate `APP_SECRET_KEY`, own SQLite + storage, email `mode: test`), populated with `main.py demo` synthetic data. Same sync script with `-Branch develop -AppRoot … -Port 8100 -NoTags`.

### Phase D — monitoring (MONITORING_GUIDE.md)

## 5. Release artifact

CI produces `release.tar.gz` + `.sha256` + `build-info.json` for every `main`/tag build (retention 90 days). Phase B can deploy from it (no compiler/npm on the server, byte-identical to what CI tested). Until then the server uses the git tag; `build-info.json` is still the record of what was tested.

## 6. Ownership

| Role | Responsibility |
|---|---|
| Developer / Claude Code | feature branches, tests, PRs |
| Reviewer | PR review |
| Release owner (HR-IT) | release PR, tag, post-deploy checks |
| Server admin | server scripts, service account, backups off-server, firewall |
