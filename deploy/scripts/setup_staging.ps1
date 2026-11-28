# One-time STAGING setup on the company server (elevated PowerShell). docs/devops/STAGING_PRODUCTION_GUIDE.md
# Creates a second, independent checkout tracking `develop`, with synthetic demo data, port 8100, email in test mode,
# and two tasks: "APIS Staging Web" and "APIS Staging Auto-Sync". Production (app, data, tasks) is not touched.
#
#   .\deploy\scripts\setup_staging.ps1 -User "APIS\svc_attendance" -RepoUrl "https://github.com/APIS2004/apis-india-attendance-payroll-automation.git"
param(
    [Parameter(Mandatory = $true)][string]$User,
    [Parameter(Mandatory = $true)][string]$RepoUrl,
    [string]$Root = "C:\APIS_Attendance_Automation_staging",
    [string]$Branch = "develop"
)
$ErrorActionPreference = "Stop"
$env:PATH = "C:\Program Files\nodejs;C:\Program Files\Git\cmd;C:\Program Files\GitHub CLI;$env:PATH"
$App = Join-Path $Root "app"
$Npm = if (Test-Path "C:\Program Files\nodejs\npm.ps1") { "C:\Program Files\nodejs\npm.ps1" } else { "npm" }
if ($App -like "C:\APIS_Attendance_Automation\*") { throw "Staging must not live inside the production folder." }

New-Item -ItemType Directory -Force -Path $Root, (Join-Path $Root "logs") | Out-Null
if (-not (Test-Path (Join-Path $App ".git"))) {
    cmd.exe /c "git clone --branch $Branch `"$RepoUrl`" `"$App`""
    if ($LASTEXITCODE -ne 0) { throw "git clone failed (does the server have read access to the repository?)" }
}
Push-Location $App
try {
    if (-not (Test-Path ".venv\Scripts\python.exe")) { py -3.12 -m venv .venv }
    cmd.exe /c ".venv\Scripts\python.exe -m pip install -r requirements.txt"
    if ($LASTEXITCODE -ne 0) { throw "pip install failed" }
    & $Npm --prefix frontend ci --no-audit --no-fund
    & $Npm --prefix frontend run build
    if (-not (Test-Path ".env")) {
        Copy-Item "deploy\env\.env.staging.example" ".env"
        $bytes = New-Object byte[] 48; [Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($bytes)
        $key = [Convert]::ToBase64String($bytes) -replace '[+/=]', ''
        (Get-Content ".env") -replace '^APP_SECRET_KEY=.*$', "APP_SECRET_KEY=$key" | Set-Content ".env" -Encoding ascii
        (Get-Content ".env") -replace 'C:\\APIS_Attendance_Automation_staging', $Root | Set-Content ".env" -Encoding ascii
    }
    cmd.exe /c ".venv\Scripts\python.exe main.py demo --days 10"          # synthetic data only
    if ($LASTEXITCODE -ne 0) { throw "demo data build failed" }
    cmd.exe /c ".venv\Scripts\python.exe main.py init-db"
    Write-Host "Create a staging sign-in now:  .venv\Scripts\python.exe main.py create-user --username staging.tester --display-name 'Staging tester'"
} finally {
    Pop-Location
}

$Scripts = Join-Path $App "deploy\scripts"
$cred = Get-Credential -UserName $User -Message "Password for the account that runs the staging tasks"
$pw = $cred.GetNetworkCredential().Password
$web = New-ScheduledTaskAction -Execute "powershell.exe" -Argument "-NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File `"$Scripts\start_web.ps1`" -AppDir `"$App`""
$webSettings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable -MultipleInstances IgnoreNew `
    -ExecutionTimeLimit ([TimeSpan]::Zero) -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1)
Register-ScheduledTask -TaskName "APIS Staging Web" -Action $web -Trigger (New-ScheduledTaskTrigger -AtStartup) -Settings $webSettings `
    -User $User -Password $pw -RunLevel Limited -Force | Out-Null
Start-ScheduledTask -TaskName "APIS Staging Web"

& (Join-Path $Scripts "register_github_sync.ps1") -User $User -TaskName "APIS Staging Auto-Sync" `
    -SyncArgs "-AppDir `"$App`" -Branch $Branch -WebTask 'APIS Staging Web' -NoBackup -IgnoreWindow"
Write-Host "Staging: http://127.0.0.1:8100  (synthetic data, email test mode). Production was not changed."
