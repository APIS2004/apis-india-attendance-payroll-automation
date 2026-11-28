# Pulls updates from GitHub (origin/main) into C:\APIS_Attendance_Automation\app,
# installs changed dependencies, rebuilds frontend if needed, runs check + init-db,
# and restarts "APIS Attendance Web". Safe for scheduled polling (no-op when up to date).
param(
    [switch]$Force
)
. "$PSScriptRoot\common.ps1"

$env:PATH = "C:\Program Files\nodejs;C:\Program Files\Git\cmd;C:\Program Files\GitHub CLI;$env:PATH"
$Npm = if (Test-Path "C:\Program Files\nodejs\npm.ps1") { "C:\Program Files\nodejs\npm.ps1" } else { "npm" }

$LockDir = "C:\APIS_Attendance_Automation\data\files\locks"
$LockFile = Join-Path $LockDir "github_sync.lock"
New-Item -ItemType Directory -Force -Path $LockDir, $LogDir | Out-Null

# Stale lock cleanup (> 30 minutes)
if ((Test-Path $LockFile) -and (((Get-Date) - (Get-Item $LockFile).LastWriteTime).TotalMinutes -gt 30)) {
    Remove-Item $LockFile -Force -ErrorAction SilentlyContinue
}
if (Test-Path $LockFile) {
    exit 0
}

$log = Join-Path $LogDir ("github_sync_{0:yyyy-MM}.log" -f (Get-Date))
function Write-SyncLog([string]$msg) {
    "{0:yyyy-MM-dd HH:mm:ss} {1}" -f (Get-Date), $msg | Out-File -Append -Encoding utf8 $log
}

Set-Content -Path $LockFile -Value "$PID $(Get-Date -Format o)" -Encoding ascii
Push-Location $AppRoot
try {
    # PowerShell 5.1 treats native stderr under $ErrorActionPreference='Stop' as a terminating error; run git via cmd.exe.
    cmd.exe /c "git fetch origin main > NUL 2>&1"
    if ($LASTEXITCODE -ne 0) {
        Write-SyncLog "ERROR: git fetch origin main failed (exit $LASTEXITCODE)"
        exit 1
    }

    $local = (git rev-parse HEAD).Trim()
    $remote = (git rev-parse origin/main).Trim()
    if (($local -eq $remote) -and (-not $Force)) {
        exit 0
    }

    Write-SyncLog "==== Updating from $($local.Substring(0,7)) to $($remote.Substring(0,7)) (Force=$Force)"
    if ($local -ne $remote) {
        cmd.exe /c "git pull --ff-only origin main >> `"$log`" 2>&1"
        if ($LASTEXITCODE -ne 0) {
            Write-SyncLog "ERROR: git pull --ff-only failed (exit $LASTEXITCODE)"
            exit 2
        }
        $changed = @(git diff --name-only $local $remote)
    } else {
        $changed = @()
    }

    if ($Force -or ($changed -contains "requirements.txt")) {
        Write-SyncLog "Installing Python dependencies (requirements.txt changed)..."
        cmd.exe /c "`"$Python`" -m pip install -r requirements.txt >> `"$log`" 2>&1"
        if ($LASTEXITCODE -ne 0) {
            Write-SyncLog "ERROR: pip install failed (exit $LASTEXITCODE)"
            exit 3
        }
    }

    $frontendChanged = $changed | Where-Object { $_ -like "frontend/*" -and $_ -notlike "frontend/dist/*" }
    if ($Force -or $frontendChanged) {
        Write-SyncLog "Building frontend..."
        $prevEap = $ErrorActionPreference
        $ErrorActionPreference = "Continue"
        try {
            & $Npm --prefix frontend install --no-audit --no-fund 2>&1 | Out-File -Append -Encoding utf8 $log
            if ($LASTEXITCODE -ne 0) {
                Write-SyncLog "ERROR: frontend npm install failed (exit $LASTEXITCODE)"
                exit 4
            }
            & $Npm --prefix frontend run build 2>&1 | Out-File -Append -Encoding utf8 $log
            if ($LASTEXITCODE -ne 0) {
                Write-SyncLog "ERROR: frontend build failed (exit $LASTEXITCODE)"
                exit 4
            }
        } finally {
            $ErrorActionPreference = $prevEap
        }
    }

    cmd.exe /c "`"$Python`" main.py check >> `"$log`" 2>&1 && `"$Python`" main.py init-db >> `"$log`" 2>&1"
    if ($LASTEXITCODE -ne 0) {
        Write-SyncLog "ERROR: check or init-db failed (exit $LASTEXITCODE)"
        exit 5
    }

    Write-SyncLog "Restarting APIS Attendance Web..."
    Stop-ScheduledTask -TaskName "APIS Attendance Web" -ErrorAction SilentlyContinue
    Get-CimInstance Win32_Process -Filter "Name like 'python%'" -ErrorAction SilentlyContinue |
        Where-Object { $_.CommandLine -match 'main\.py\s+serve' } |
        ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
    Start-Sleep -Seconds 1
    Start-ScheduledTask -TaskName "APIS Attendance Web"

    $healthy = $false
    for ($i = 0; $i -lt 20; $i++) {
        Start-Sleep -Seconds 1
        try {
            $resp = Invoke-WebRequest -UseBasicParsing -Uri "http://127.0.0.1:8000/api/health" -TimeoutSec 2
            if ($resp.StatusCode -eq 200) { $healthy = $true; break }
        } catch {}
    }
    if ($healthy) {
        Write-SyncLog "Deploy OK: server healthy on http://127.0.0.1:8000 at $((git rev-parse --short HEAD).Trim())"
    } else {
        Write-SyncLog "WARNING: APIS Attendance Web did not respond to /api/health within 20s"
        exit 6
    }
} finally {
    Pop-Location
    Remove-Item $LockFile -Force -ErrorAction SilentlyContinue
}
