# Pull-based deployment from GitHub (task "APIS GitHub Auto-Sync", every 5 minutes). docs/devops/DEPLOYMENT_ARCHITECTURE.md
#
# A new commit (or, with -Mode tag, a new release tag v*) on origin/<Branch> is deployed only when:
#   * every GitHub check run of that commit has passed (CI)        -> otherwise waits; -SkipCiCheck for emergencies only
#   * it is outside the job windows 08:45-11:15 and 23:15-23:45 IST -> otherwise waits; -IgnoreWindow to override
#   * no application job is running (lock files)                  -> otherwise waits
# Then: pre-deploy database backup (code changes) -> fast-forward -> dependencies -> UI build -> check + init-db
#       -> restart -> verify /api/health says "ok" AND reports the new commit.
# A docs-only change is checked out without a restart. On failure before any migration ran, the previous commit is put
# back and restarted. A failure after a migration is NOT rolled back automatically (escalate: BACKUP_ROLLBACK_GUIDE.md).
# Every attempt is one JSON line in <logs>\deployments.jsonl; `main.py monitor --alert` emails HR-IT about failures.
#
# Exit codes: 0 deployed / nothing to do / waiting, 1 fetch, 2 fast-forward, 3 pip, 4 frontend, 5 check/init-db,
#             6 health, 7 CI gate unavailable or failed, 8 backup, 9 restart (could not stop the old web process)
param(
    [string]$AppDir,                     # another checkout, e.g. staging (default: APIS_APP_ROOT or C:\APIS_Attendance_Automation\app)
    [string]$Branch = "main",
    [ValidateSet("commit", "tag")] [string]$Mode = "commit",
    [string]$WebTask = "APIS Attendance Web",
    [int]$Port = 0,                      # 0 = API_PORT from .env, else 8000
    [switch]$SkipCiCheck,
    [switch]$IgnoreWindow,
    [switch]$NoBackup,                   # staging only (synthetic data)
    [switch]$Force                       # redeploy the current commit (reinstall + rebuild + restart)
)
if ($AppDir) { $env:APIS_APP_ROOT = $AppDir }
. "$PSScriptRoot\common.ps1"

$env:PATH = "C:\Program Files\nodejs;C:\Program Files\Git\cmd;C:\Program Files\GitHub CLI;$env:PATH"
# Unattended: git must never wait for a sign-in prompt (the repository is public; a prompt would hang the task).
$env:GIT_TERMINAL_PROMPT = "0"; $env:GCM_INTERACTIVE = "never"
# npm via node + npm-cli.js: works even when the npm.cmd / npm.ps1 launchers are missing (seen on the server, where
# "npm" then resolved to the bash-only shim and PowerShell refused to run it).
$NpmCli = "C:\Program Files\nodejs\node_modules\npm\bin\npm-cli.js"
function Invoke-Npm {
    if (Test-Path $NpmCli) { & node $NpmCli @args }
    elseif (Test-Path "C:\Program Files\nodejs\npm.cmd") { & "C:\Program Files\nodejs\npm.cmd" @args }
    else { & npm.cmd @args }
}

function Get-EnvValue([string]$Name, [string]$Default) {
    $file = Join-Path $AppRoot ".env"
    if (Test-Path $file) {
        foreach ($line in Get-Content $file) {
            if ($line -match "^\s*$Name\s*=\s*(.*)$") { $v = $Matches[1].Trim().Trim('"'); if ($v) { return $v } }
        }
    }
    return $Default
}

$StorageDir = Get-EnvValue "APP_STORAGE_DIR" "C:\APIS_Attendance_Automation\data\files"
$LogDir = Get-EnvValue "APP_LOG_DIR" $LogDir
if ($Port -eq 0) { $Port = [int](Get-EnvValue "API_PORT" "8000") }
$LockDir = Join-Path $StorageDir "locks"
$LockFile = Join-Path $LockDir "github_sync.lock"
$StateFile = Join-Path $LockDir "github_sync_state.json"
$Record = Join-Path $LogDir "deployments.jsonl"
New-Item -ItemType Directory -Force -Path $LockDir, $LogDir | Out-Null

$log = Join-Path $LogDir ("github_sync_{0:yyyy-MM}.log" -f (Get-Date))
function Write-SyncLog([string]$msg) { "{0:yyyy-MM-dd HH:mm:ss} {1}" -f (Get-Date), $msg | Out-File -Append -Encoding utf8 $log }

# Another sync holds the lock: wait for it - unless its process is gone (killed run) or the lock is over 30 minutes old.
# A lock left by a killed run used to block every deploy for 30 minutes without a word in the log.
if (Test-Path $LockFile) {
    $holder = 0
    try { $holder = [int]((Get-Content $LockFile -Raw -ErrorAction Stop).Trim().Split(" ")[0]) } catch { $holder = 0 }
    $age = ((Get-Date) - (Get-Item $LockFile).LastWriteTime).TotalMinutes
    $alive = $holder -gt 0 -and [bool](Get-Process -Id $holder -ErrorAction SilentlyContinue)
    if ($alive -and $age -le 30) { exit 0 }
    Remove-Item $LockFile -Force -ErrorAction SilentlyContinue
    Write-SyncLog ("Cleared a stale deploy lock (PID {0}, {1:N0} min old, process {2})" -f $holder, $age, $(if ($alive) { "still running" } else { "gone" }))
}

# Log a waiting reason only when it changes (the task runs every 5 minutes).
function Write-Waiting([string]$sha, [string]$reason) {
    $key = "$sha|$reason"
    $prev = if (Test-Path $StateFile) { (Get-Content $StateFile -Raw) } else { "" }
    if ($prev -ne $key) { Write-SyncLog "WAITING $($sha.Substring(0,7)): $reason"; Set-Content -Path $StateFile -Value $key -Encoding ascii }
}

function Invoke-Native([string]$cmdline) {
    # PowerShell 5.1 turns native stderr into errors under $ErrorActionPreference='Stop'; let cmd.exe redirect it.
    cmd.exe /c "$cmdline >> `"$log`" 2>&1"
    return $LASTEXITCODE
}

$deploy = [ordered]@{ started = (Get-Date).ToUniversalTime().ToString("o"); branch = $Branch; mode = $Mode; host = $env:COMPUTERNAME }
function Save-Record([string]$result, [string]$step, [string]$note) {
    $deploy.finished = (Get-Date).ToUniversalTime().ToString("o")
    $deploy.result = $result
    if ($step) { $deploy.step = $step }
    if ($note) { $deploy.note = $note }
    ($deploy | ConvertTo-Json -Compress) | Out-File -Append -Encoding utf8 $Record
}

function Stop-Web {
    # Stop the task, then whatever listens on $Port (and its venv launcher parent). Only this instance's port is touched,
    # so a staging deploy never stops production. Returns $false if the port is still taken (e.g. the web runs as SYSTEM
    # and this task cannot stop it - the OLD code would keep serving).
    Stop-ScheduledTask -TaskName $WebTask -ErrorAction SilentlyContinue
    $owners = @(Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue | Select-Object -ExpandProperty OwningProcess -Unique)
    foreach ($procId in $owners) {
        $p = Get-CimInstance Win32_Process -Filter "ProcessId = $procId" -ErrorAction SilentlyContinue
        if ($p -and $p.CommandLine -match 'main\.py\s+serve') {
            $parent = Get-CimInstance Win32_Process -Filter "ProcessId = $($p.ParentProcessId)" -ErrorAction SilentlyContinue
            Stop-Process -Id $procId -Force -ErrorAction SilentlyContinue
            if ($parent -and $parent.Name -like "python*" -and $parent.CommandLine -match 'main\.py\s+serve') {
                Stop-Process -Id $parent.ProcessId -Force -ErrorAction SilentlyContinue
            }
        }
    }
    for ($i = 0; $i -lt 15; $i++) {
        if (-not (Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue)) { return $true }
        Start-Sleep -Seconds 1
    }
    return $false
}

function Test-Health([string]$expectSha) {
    $want = $expectSha.Substring(0, 12)
    for ($i = 0; $i -lt 60; $i++) {
        Start-Sleep -Seconds 1
        try {
            $r = Invoke-RestMethod -UseBasicParsing -Uri "http://127.0.0.1:$Port/api/health" -TimeoutSec 3
            if ($r.status -eq "ok" -and $r.version -eq $want) { return $true }
        } catch {}
    }
    return $false
}

function Write-BuildInfo([string]$sha) {
    $info = [ordered]@{ commit = $sha; branch = $Branch; deployed_at = (Get-Date).ToUniversalTime().ToString("o"); deployed_by = "$env:USERDOMAIN\$env:USERNAME" }
    ($info | ConvertTo-Json -Compress) | Set-Content -Path (Join-Path $AppRoot "build-info.json") -Encoding ascii
}

function Test-CiGreen([string]$sha) {
    # "ok" | "pending" | "failed: ..." | "unavailable: ..."
    $url = (git remote get-url origin).Trim()
    if ($url -notmatch 'github\.com[:/]+([^/]+/[^/]+?)(\.git)?$') { return "unavailable: origin is not a GitHub URL" }
    $repo = $Matches[1]
    # Call gh directly and parse its JSON here: passing a --jq filter through cmd.exe broke on the "|" characters
    # (cmd treated them as pipes), so the gate always reported "unavailable" and nothing was ever deployed.
    # PowerShell 5.1 turns native stderr into errors under 'Stop', so relax it for this call only.
    $prev = $ErrorActionPreference; $ErrorActionPreference = "Continue"
    try {
        $raw = & gh api "repos/$repo/commits/$sha/check-runs?per_page=100" 2>$null
        $code = $LASTEXITCODE
    } catch { $code = 1 } finally { $ErrorActionPreference = $prev }
    $result = $null
    if ($code -eq 0 -and $raw) {
        try { $result = ($raw -join "`n") | ConvertFrom-Json } catch { $result = $null }
    }
    if (-not $result) {
        # Public repository: the check runs can be read without signing in (GitHub allows 60 anonymous requests an
        # hour; this runs only when there is a new commit). Lets the task run with nobody signed in to GitHub CLI.
        try {
            [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
            $result = Invoke-RestMethod -UseBasicParsing -TimeoutSec 30 -Headers @{ "User-Agent" = "apis-deploy-sync"; "Accept" = "application/vnd.github+json" } `
                -Uri "https://api.github.com/repos/$repo/commits/$sha/check-runs?per_page=100"
        } catch {
            return "unavailable: GitHub check runs could not be read (gh not signed in and anonymous API access failed)"
        }
    }
    $runs = @($result.check_runs)
    if (-not $runs.Count) { return "pending" }
    $bad = @(); $waiting = $false
    foreach ($r in $runs) {
        if ($r.status -ne "completed") { $waiting = $true }
        elseif ($r.conclusion -notin @("success", "skipped", "neutral")) { $bad += "$($r.name)=$($r.conclusion)" }
    }
    if ($bad.Count) { return "failed: " + ($bad -join ", ") }
    if ($waiting) { return "pending" }
    return "ok"
}

function Test-Window {
    try { $ist = [TimeZoneInfo]::ConvertTimeBySystemTimeZoneId((Get-Date), "India Standard Time") } catch { $ist = Get-Date }
    $m = $ist.Hour * 60 + $ist.Minute
    if (($m -ge 525 -and $m -lt 675) -or ($m -ge 1395 -and $m -lt 1425)) { return "inside a job window (08:45-11:15 / 23:15-23:45 IST)" }
    foreach ($job in "daily", "backup", "monthly", "cleanup", "sales_daily", "sales_monthly") {
        if (Test-Path (Join-Path $LockDir "$job.lock")) { return "the $job job is running" }
    }
    return $null
}

Set-Content -Path $LockFile -Value "$PID $(Get-Date -Format o)" -Encoding ascii
Push-Location $AppRoot
try {
    if ((Invoke-Native "git fetch --tags origin $Branch") -ne 0) { Write-SyncLog "ERROR: git fetch origin $Branch failed"; exit 1 }
    $local = (git rev-parse HEAD).Trim()
    if ($Mode -eq "tag") {
        $tag = (git tag --merged "origin/$Branch" --list "v*" --sort=-creatordate | Select-Object -First 1)
        if (-not $tag) { exit 0 }
        $target = (git rev-list -n 1 $tag).Trim()
        $deploy.tag = $tag
    } else {
        $target = (git rev-parse "origin/$Branch").Trim()
    }
    if (($local -eq $target) -and (-not $Force)) { exit 0 }
    cmd.exe /c "git merge-base --is-ancestor $local $target > NUL 2>&1"
    if (($LASTEXITCODE -ne 0) -and ($local -ne $target)) { Write-Waiting $target "not a fast-forward from $($local.Substring(0,7)) - needs a person"; exit 2 }
    $deploy.sha = $target; $deploy.previous_sha = $local

    if (-not $SkipCiCheck) {
        $ci = Test-CiGreen $target
        if ($ci -eq "pending") { Write-Waiting $target "CI not finished"; exit 0 }
        if ($ci -ne "ok") { Write-Waiting $target "CI $ci"; if ($ci -like "unavailable*") { exit 7 } else { exit 0 } }
    } else { $deploy.ci = "skipped" }
    if (-not $IgnoreWindow) {
        $why = Test-Window
        if ($why) { Write-Waiting $target $why; exit 0 }
    }

    $changed = @(git diff --name-only $local $target)
    $docsOnly = ($changed.Count -gt 0) -and -not ($changed | Where-Object { $_ -notmatch '^(docs/|\.github/)' -and $_ -notmatch '\.md$' })
    $migrations = @($changed | Where-Object { $_ -like "database/migrations/versions/*" })
    $deploy.files_changed = $changed.Count; $deploy.migrations = $migrations.Count
    Write-SyncLog "==== Deploying $($local.Substring(0,7)) -> $($target.Substring(0,7)) ($($changed.Count) files, $($migrations.Count) migration files, docs only: $docsOnly, Force=$Force)"

    if ($docsOnly -and -not $Force) {
        if ((Invoke-Native "git merge --ff-only $target") -ne 0) { Save-Record "failed" "fast-forward" ""; exit 2 }
        Write-BuildInfo $target
        Save-Record "success" "" "documentation only: no restart"
        Write-SyncLog "Deploy OK (documentation only, no restart)"
        exit 0
    }

    if (-not $NoBackup) {
        Write-SyncLog "Pre-deploy database backup..."
        if ((Invoke-Native "`"$Python`" main.py backup --manual") -ne 0) {
            Write-SyncLog "ERROR: pre-deploy backup failed - nothing was changed"; Save-Record "failed" "backup" "nothing changed"; exit 8
        }
        $newest = Get-ChildItem (Join-Path $StorageDir "backups") -Filter "attendance_*.db" -ErrorAction SilentlyContinue | Sort-Object LastWriteTime | Select-Object -Last 1
        if ($newest) { $deploy.backup = $newest.Name }
    }

    $migrated = $false
    function Undo([string]$step, [int]$code) {
        # Put the previous commit back (only when no migration has run) and restart it.
        if ($migrated) {
            Write-SyncLog "ERROR at $step after migrations ran: NOT rolling back automatically - escalate (BACKUP_ROLLBACK_GUIDE.md)"
            Save-Record "failed" $step "migrations applied; manual decision needed"; exit $code
        }
        Write-SyncLog "ERROR at ${step}: rolling back to $($local.Substring(0,7))"
        if ((Invoke-Native "git reset --keep $local") -ne 0) {
            Write-SyncLog "ERROR: could not return the checkout to $($local.Substring(0,7)) - escalate"
            Save-Record "failed" $step "rollback of the checkout failed"; exit $code
        }
        if ($changed -contains "requirements.txt") { Invoke-Native "`"$Python`" -m pip install -r requirements.txt" | Out-Null }
        if ($changed | Where-Object { $_ -like "frontend/*" }) {
            $prev = $ErrorActionPreference; $ErrorActionPreference = "Continue"
            Invoke-Npm --prefix frontend ci --no-audit --no-fund 2>&1 | Out-File -Append -Encoding utf8 $log
            Invoke-Npm --prefix frontend run build 2>&1 | Out-File -Append -Encoding utf8 $log
            $ErrorActionPreference = $prev
        }
        Write-BuildInfo $local
        $null = Stop-Web; Start-ScheduledTask -TaskName $WebTask
        $back = Test-Health $local
        Save-Record "rolled_back" $step ("previous release " + ($(if ($back) { "healthy" } else { "NOT healthy" })))
        Write-SyncLog ("Rollback " + ($(if ($back) { "OK" } else { "FAILED - the app is not healthy" })))
        exit $code
    }

    if ((Invoke-Native "git merge --ff-only $target") -ne 0) { Write-SyncLog "ERROR: fast-forward failed (local changes?)"; Save-Record "failed" "fast-forward" ""; exit 2 }

    if ($Force -or ($changed -contains "requirements.txt")) {
        Write-SyncLog "Installing Python dependencies..."
        if ((Invoke-Native "`"$Python`" -m pip install -r requirements.txt") -ne 0) { Undo "pip" 3 }
    }
    if ($Force -or ($changed | Where-Object { $_ -like "frontend/*" })) {
        Write-SyncLog "Building frontend (npm ci from the lockfile)..."
        $prev = $ErrorActionPreference; $ErrorActionPreference = "Continue"
        Invoke-Npm --prefix frontend ci --no-audit --no-fund 2>&1 | Out-File -Append -Encoding utf8 $log
        $ok = ($LASTEXITCODE -eq 0)
        if ($ok) { Invoke-Npm --prefix frontend run build 2>&1 | Out-File -Append -Encoding utf8 $log; $ok = ($LASTEXITCODE -eq 0) }
        $ErrorActionPreference = $prev
        if (-not $ok) { Undo "frontend" 4 }
    }

    if ((Invoke-Native "`"$Python`" main.py check") -ne 0) { Undo "check" 5 }
    # init-db runs every migration in ONE transaction (database/migrate.py): if it fails, the schema is unchanged.
    if ((Invoke-Native "`"$Python`" main.py init-db") -ne 0) { Undo "init-db" 5 }
    $migrated = ($migrations.Count -gt 0)

    Write-BuildInfo $target
    Write-SyncLog "Restarting $WebTask..."
    if (-not (Stop-Web)) { Undo "restart (old web process could not be stopped - permissions?)" 9 }
    Start-ScheduledTask -TaskName $WebTask
    if (-not (Test-Health $target)) { Undo "health" 6 }

    Save-Record "success" "" ""
    Write-SyncLog "Deploy OK: healthy on port $Port at $($target.Substring(0,7))"
    if (Test-Path $StateFile) { Remove-Item $StateFile -Force -ErrorAction SilentlyContinue }
} finally {
    Pop-Location
    Remove-Item $LockFile -Force -ErrorAction SilentlyContinue
}
