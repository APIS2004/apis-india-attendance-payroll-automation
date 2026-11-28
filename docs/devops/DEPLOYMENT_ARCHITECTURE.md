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

## 4. Changes required (none made yet — each needs approval)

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
