# CI Pipeline — proposed GitHub Actions design

**Status: implemented** in `.github/workflows/ci.yml` (approved 2026-11-28). The authoritative definition is that file; the YAML below was the reviewed draft. Differences from the draft: actions are pinned to commit SHAs; bandit is **blocking** at medium+ (baseline was clean after one fix); `npm audit` covers dev dependencies too; a step parses every `deploy/scripts/*.ps1` with Windows PowerShell 5.1; weekly scheduled re-scan.

Day-one scanner baseline (run locally 2026-11-28): `pip-audit -r requirements.txt --strict` → no known vulnerabilities; `npm audit` → 0 vulnerabilities; `bandit -ll` → 0 after replacing one literal in the new monitor; **gitleaks not run locally** (running a downloaded binary was not permitted here) — its first result will come from CI.

## 1. Design principles

- Use only the repository's own toolchain: Python 3.12 + pip + pytest; Node + npm + TypeScript + Vitest + Vite.
- Add **no application dependencies**. Security scanners (`pip-audit`, `bandit`, `gitleaks`) run only inside CI and are not added to `requirements.txt`.
- Run the backend suite on **Windows** (`windows-latest`) — production is Windows and one test (`test_cli_backup_and_restore`) relies on Windows file-lock behaviour (it fails on Linux; see TESTING_ASSESSMENT §5).
- Never skip, quarantine or weaken tests to get green.
- Pin third-party actions to full commit SHAs before enabling (shown here with major tags for readability).

## 2. Stages → requirements mapping

| Requirement | Job / step | Tool (already in repo unless noted) |
|---|---|---|
| 1 Source-code validation | `backend: compileall`; `frontend: tsc -b` | Python stdlib, TypeScript |
| 2 Dependency validation | `pip install -r requirements.txt` + `pip check`; `npm ci` (lockfile must match) | pip, npm |
| 3 Linting | phase A: `compileall` + `tsc` (strict, `noUnused*`). Phase B option: `ruff` in **report-only** mode (new CI-only tool, needs approval; the code base has never been linted) | |
| 4 Static analysis | `tsc` strict; `bandit` (CI-only, report-only at first) | bandit (new, CI-only) |
| 5 Unit tests | `pytest tests/unit tests/security` | pytest |
| 6 Integration tests | `pytest tests/integration` (SQLite, synthetic data, no network) | pytest |
| 7 Build verification | `npm run build`; app factory smoke: start `main.py serve --demo` and call `/api/health` | Vite, demo builder |
| 8 Security scanning | secret scan of the diff/history | gitleaks (CI-only) or GitHub secret scanning if the plan allows |
| 9 Dependency vulnerability scanning | `pip-audit -r requirements.txt`; `npm audit --omit=dev --audit-level=high` | pip-audit (CI-only), npm |
| 10 Artifact generation | on `main`/tags: release zip (code + `frontend/dist` + `build-info.json` + SHA-256) | zip/PowerShell |

## 3. Draft workflow

```yaml
name: CI
on:
  pull_request:
    branches: [main, develop]
  push:
    branches: [main, develop]
    tags: ["v*"]
permissions:
  contents: read
concurrency:
  group: ci-${{ github.ref }}
  cancel-in-progress: true

jobs:
  backend:
    runs-on: windows-latest
    timeout-minutes: 30
    steps:
      - uses: actions/checkout@v4
      - uses: actions/setup-python@v5
        with: { python-version: "3.12", cache: pip }
      - name: Install pinned dependencies
        run: python -m pip install -r requirements.txt
      - name: Dependency consistency
        run: python -m pip check
      - name: Source validation
        run: python -m compileall -q api core daily database ingestion monitoring sales security demo main.py
      - name: Unit + security tests
        run: python -m pytest tests/unit tests/security -p no:cacheprovider --junitxml=reports/unit.xml
      - name: Integration tests
        run: python -m pytest tests/integration -p no:cacheprovider --junitxml=reports/integration.xml
      - name: Migrations apply on an empty database
        env: { APP_ENV: testing, DB_SQLITE_PATH: "${{ runner.temp }}\\ci.db", APP_STORAGE_DIR: "${{ runner.temp }}\\storage", APP_LOG_DIR: "${{ runner.temp }}\\logs" }
        run: python main.py init-db
      - uses: actions/upload-artifact@v4
        if: always()
        with: { name: backend-test-reports, path: reports/, retention-days: 30 }

  frontend:
    runs-on: ubuntu-latest
    timeout-minutes: 15
    defaults: { run: { working-directory: frontend } }
    steps:
      - uses: actions/checkout@v4
      - uses: actions/setup-node@v4
        with: { node-version: "22", cache: npm, cache-dependency-path: frontend/package-lock.json }
      - run: npm ci --no-audit --no-fund
      - run: npm run typecheck
      - run: npm test
      - run: npx vite build
      - uses: actions/upload-artifact@v4
        with: { name: frontend-dist, path: frontend/dist/, retention-days: 30 }

  security:
    runs-on: ubuntu-latest
    timeout-minutes: 15
    steps:
      - uses: actions/checkout@v4
        with: { fetch-depth: 0 }
      - uses: actions/setup-python@v5
        with: { python-version: "3.12" }
      - name: Python dependency vulnerabilities
        run: pipx run pip-audit -r requirements.txt --strict
      - name: npm production dependency vulnerabilities
        working-directory: frontend
        run: npm audit --omit=dev --audit-level=high
      - name: Python SAST (report-only until baselined)
        run: pipx run bandit -r api core daily database ingestion monitoring sales security -ll || true
      - name: Secret scan
        uses: gitleaks/gitleaks-action@v2
        env: { GITHUB_TOKEN: "${{ secrets.GITHUB_TOKEN }}" }

  smoke:
    needs: [backend, frontend]
    runs-on: windows-latest
    timeout-minutes: 15
    steps:
      - uses: actions/checkout@v4
      - uses: actions/setup-python@v5
        with: { python-version: "3.12", cache: pip }
      - run: python -m pip install -r requirements.txt
      - uses: actions/download-artifact@v4
        with: { name: frontend-dist, path: frontend/dist }
      - name: Start demo app and verify health + SPA
        shell: pwsh
        run: |
          python main.py demo --days 3
          $p = Start-Process python -ArgumentList "main.py","serve","--demo","--port","8010" -PassThru
          $ok = $false
          for ($i=0; $i -lt 60; $i++) { Start-Sleep 1; try { $r = Invoke-RestMethod http://127.0.0.1:8010/api/health; if ($r.status -eq "ok") { $ok=$true; break } } catch {} }
          $html = (Invoke-WebRequest -UseBasicParsing http://127.0.0.1:8010/).Content
          Stop-Process -Id $p.Id -Force
          if (-not $ok -or $html -notmatch '<div id="root">') { throw "smoke failed" }

  package:
    if: github.event_name == 'push' && (github.ref == 'refs/heads/main' || startsWith(github.ref, 'refs/tags/v'))
    needs: [backend, frontend, security, smoke]
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: actions/download-artifact@v4
        with: { name: frontend-dist, path: frontend/dist }
      - name: Build release archive
        run: |
          printf '{"commit":"%s","ref":"%s","run_id":"%s","built_at":"%s"}\n' "$GITHUB_SHA" "$GITHUB_REF_NAME" "$GITHUB_RUN_ID" "$(date -u +%FT%TZ)" > build-info.json
          git archive --format=tar HEAD -o release.tar
          tar --append -f release.tar frontend/dist build-info.json
          gzip -9 release.tar && sha256sum release.tar.gz > release.tar.gz.sha256
      - uses: actions/upload-artifact@v4
        with: { name: "release-${{ github.sha }}", path: "release.tar.gz*", retention-days: 90 }
```

Notes:
- `security` uses `|| true` only for **bandit** during baselining (report-only, agreed exception); `pip-audit` and `npm audit` fail the build. If either fails on day one, the findings are triaged — never ignored silently.
- `gitleaks-action` is free for personal accounts; an organisation needs a licence key, or use GitHub secret scanning instead (plan-dependent, `NOT VERIFIED`).
- The release archive excludes `.env`, `storage/`, data and `node_modules` because it is built from `git archive` (tracked files only) + `frontend/dist`.
- Cost: private repos consume Actions minutes; Windows minutes count 2×. Estimated per PR: ~10–15 Windows minutes + ~5 Linux minutes (`INFERRED` from the 61 s local test run plus installs).

## 4. Required status checks (once branch protection is available)

`backend`, `frontend`, `security`, `smoke` on `develop` and `main`.

## 5. Known blockers before enabling

1. `pip-audit` / `npm audit` results are unknown (never run) — first run may need triage.
2. Decide on the plan/organisation question (BRANCHING_STRATEGY §4).
3. Pin actions to SHAs.
