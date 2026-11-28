# GitHub Workflow — from change request to production (proposed)

## 1. Target flow

```mermaid
flowchart LR
  A["Change request"] --> B["Claude Code / developer<br/>branch feature/* or claude/* from develop"]
  B --> C["Push → CI on PR<br/>(tests, build, security)"]
  C -->|green + review| D["Merge to develop"]
  D --> E["Staging auto-deploys develop<br/>(phase C)"]
  E --> F["Release PR develop → main<br/>checklist + approval"]
  F -->|merge| G["Tag vYYYY.MM.DD.N<br/>CI builds release artifact"]
  G --> H["Server sync: deploy only CI-green main/tag<br/>backup → migrate → restart → verify"]
  H --> I["Deployment record + monitoring"]
```

## 2. Step by step

| Step | Who | What | Evidence kept |
|---|---|---|---|
| 1 | Requester | Describe the business change (issue or message) | GitHub issue |
| 2 | Claude Code / developer | Branch from `develop`; implement with tests; run `pytest`, `npm test`, `npm run typecheck` locally | commits |
| 3 | GitHub Actions | CI on the PR (CI_PIPELINE.md) | check runs, test reports |
| 4 | Reviewer | Reviews diff, risk section, test evidence | PR review / comment |
| 5 | Reviewer | Merge into `develop` (squash or merge commit) | merge commit |
| 6 | Staging | Auto-deploys `develop`; smoke checks (STAGING_PRODUCTION_GUIDE.md) | staging deploy log |
| 7 | Release owner | Opens release PR `develop → main` using the release checklist | PR |
| 8 | Approver (HR-IT) | Approves in a deployment window (not 09:00–11:00 IST: daily jobs) | PR approval |
| 9 | Release owner | Merge; create tag `vYYYY.MM.DD.N` | tag, release notes |
| 10 | Server | Deploys (DEPLOYMENT_ARCHITECTURE.md), logs commit SHA + time + result | deployment log |
| 11 | Release owner | Confirms health + critical workflow checks; closes the release | release notes updated |

## 3. Pull request template (to add as `.github/pull_request_template.md` — phase A)

```markdown
## What and why
## Risk
- [ ] Touches counting rules / routing / mail sending / migrations / cleanup / security
- Migration: none | additive | destructive (explain)
## Tests
- [ ] pytest green  - [ ] npm test + typecheck green  - [ ] new/changed tests listed below
## Deployment notes
- Restart needed: yes/no · Backup required: yes/no · Settings change on server: yes/no
```

## 4. Claude Code conventions

- Claude works on its session branch (`claude/<name>`), never on `main`/`develop`, and does not merge.
- Claude opens PRs only when asked, targeting `develop` once it exists.
- Claude never commits secrets, production data or `.env`; uses synthetic data for tests.
- Every Claude commit carries the session link trailer for traceability.

## 5. Hotfix

`hotfix/<name>` from `main` → CI → PR to `main` (approval still required) → tag → deploy → PR `main → develop` to bring the fix back.
