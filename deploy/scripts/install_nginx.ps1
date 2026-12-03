# Put nginx (HTTPS) in front of the APIS HR Command Centre on this Windows server. Run as Administrator.
# docs/devops/NGINX_HTTPS.md explains every step. Nothing is downloaded: bring the nginx zip and the certificate.
#
#   .\install_nginx.ps1 -NginxZip C:\Installers\nginx-<version>.zip -CertFile C:\Certs\portal.pem -KeyFile C:\Certs\portal.key -UpdateEnv
#   .\install_nginx.ps1 -Uninstall            # back to http://<server>:8000 exactly as before
#
#   -NginxZip   the official Windows build from https://nginx.org/en/download.html (stable version), as downloaded
#   -CertFile   company certificate in PEM, with the intermediate chain appended; must cover -ServerName
#               (for an IP address: a Subject Alternative Name "IP:192.168.1.147")
#   -KeyFile    its private key, PEM, without a passphrase (nginx on Windows cannot ask for one)
#   -UpdateEnv  also switch the app to "behind nginx": API_HOST=127.0.0.1, API_COOKIE_SECURE=true,
#               APP_PUBLIC_URL=https://<ServerName> (the .env is backed up first), then restart the app
param(
    [string]$NginxZip,
    [string]$CertFile,
    [string]$KeyFile,
    [string]$ServerName = "192.168.1.147",
    [string]$Root = "C:\APIS_Attendance_Automation",
    [int]$AppPort = 0,
    [switch]$UpdateEnv,
    [switch]$Uninstall
)
$ErrorActionPreference = "Stop"

$principal = New-Object Security.Principal.WindowsPrincipal([Security.Principal.WindowsIdentity]::GetCurrent())
if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) { throw "Run this in PowerShell as Administrator." }

$AppRoot  = Join-Path $Root "app"
$NginxDir = Join-Path $Root "nginx"
$LogDir   = Join-Path $Root "data\logs"
$EnvFile  = Join-Path $AppRoot ".env"
$TaskName = "APIS Nginx"
$WebTask  = "APIS Attendance Web"
$Rules    = @("APIS HR Portal (HTTPS 443)", "APIS HR Portal (HTTP 80 redirect)")
$OldRule  = "APIS Attendance Web (TCP 8000)"

function Get-EnvLine([string]$name) {
    if (-not (Test-Path $EnvFile)) { return $null }
    $line = Get-Content $EnvFile | Where-Object { $_ -match "^\s*$name\s*=" } | Select-Object -Last 1
    if ($line) { return ($line -replace "^\s*$name\s*=\s*", "").Trim() } else { return $null }
}

function Set-EnvLine([string]$name, [string]$value) {
    $lines = @(if (Test-Path $EnvFile) { Get-Content $EnvFile } else { @() })
    $found = $false
    $lines = $lines | ForEach-Object { if ($_ -match "^\s*$name\s*=") { $found = $true; "$name=$value" } else { $_ } }
    if (-not $found) { $lines += "$name=$value" }
    Set-Content -Path $EnvFile -Value $lines -Encoding ascii
}

function Restart-Web {
    Write-Host "Restarting $WebTask ..."
    Stop-ScheduledTask -TaskName $WebTask -ErrorAction SilentlyContinue
    Start-Sleep -Seconds 3
    Start-ScheduledTask -TaskName $WebTask
}

function Stop-Nginx {
    $exe = Join-Path $NginxDir "nginx.exe"
    if (Test-Path $exe) { & $exe -p "$($NginxDir -replace '\\','/')/" -s quit 2>$null; Start-Sleep -Seconds 2 }
    Get-Process -Name nginx -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue
}

# ------------------------------------------------------------------------------------------------ uninstall
if ($Uninstall) {
    Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false -ErrorAction SilentlyContinue
    Stop-Nginx
    foreach ($r in $Rules) { Remove-NetFirewallRule -DisplayName $r -ErrorAction SilentlyContinue }
    if (Get-NetFirewallRule -DisplayName $OldRule -ErrorAction SilentlyContinue) { Enable-NetFirewallRule -DisplayName $OldRule }
    else { New-NetFirewallRule -DisplayName $OldRule -Direction Inbound -Protocol TCP -LocalPort 8000 -Action Allow -Profile Private,Domain | Out-Null }
    $backup = Get-ChildItem $AppRoot -Filter ".env.before-nginx-*" -ErrorAction SilentlyContinue | Sort-Object LastWriteTime | Select-Object -Last 1
    if ($backup) { Copy-Item $backup.FullName $EnvFile -Force; Write-Host "Restored $($backup.Name) to .env"; Restart-Web }
    Write-Host "nginx removed from service. The portal is back on http://${ServerName}:8000 (nginx files are left in $NginxDir)."
    exit 0
}

# ------------------------------------------------------------------------------------------------ install
foreach ($p in @($NginxZip, $CertFile, $KeyFile)) { if (-not $p -or -not (Test-Path $p)) { throw "Missing file: $p" } }
if ($AppPort -eq 0) { $v = Get-EnvLine "API_PORT"; if (-not $v) { $v = "8000" }; $AppPort = [int]$v }
$template = Join-Path $AppRoot "deploy\nginx\nginx.conf.template"
if (-not (Test-Path $template)) { throw "Template not found: $template (deploy the app first)" }

Write-Host "1/6 nginx files -> $NginxDir"
Stop-Nginx
$tmp = Join-Path $env:TEMP ("nginx-" + [guid]::NewGuid().ToString("N"))
Expand-Archive -Path $NginxZip -DestinationPath $tmp
$exe = Get-ChildItem $tmp -Recurse -Filter nginx.exe | Select-Object -First 1
if (-not $exe) { throw "nginx.exe not found in $NginxZip - is this the Windows build from nginx.org?" }
New-Item -ItemType Directory -Force -Path $NginxDir, (Join-Path $NginxDir "certs"), $LogDir | Out-Null
if (Test-Path (Join-Path $NginxDir "conf\nginx.conf")) {
    Copy-Item (Join-Path $NginxDir "conf\nginx.conf") (Join-Path $NginxDir ("conf\nginx.conf.bak-{0:yyyyMMdd-HHmmss}" -f (Get-Date)))
}
Copy-Item -Path (Join-Path $exe.Directory.FullName "*") -Destination $NginxDir -Recurse -Force
Remove-Item $tmp -Recurse -Force

Write-Host "2/6 certificate -> $NginxDir\certs (key readable by Administrators and SYSTEM only)"
$crt = Join-Path $NginxDir "certs\portal.crt"; $key = Join-Path $NginxDir "certs\portal.key"
Copy-Item $CertFile $crt -Force
Copy-Item $KeyFile $key -Force
& icacls $key /inheritance:r /grant:r "SYSTEM:R" "Administrators:R" | Out-Null

Write-Host "3/6 configuration"
$fwd = { param($p) $p -replace '\\', '/' }
$conf = Get-Content $template -Raw
$conf = $conf.Replace("{{SERVER_NAME}}", $ServerName).Replace("{{APP_PORT}}", "$AppPort")
$conf = $conf.Replace("{{CERT_FILE}}", (& $fwd $crt)).Replace("{{KEY_FILE}}", (& $fwd $key))
$conf = $conf.Replace("{{LOG_DIR}}", (& $fwd $LogDir)).Replace("{{PREFIX}}", (& $fwd $NginxDir))
if ($conf -match "\{\{[A-Z_]+\}\}") { throw "Unfilled placeholder in the nginx template: $($Matches[0])" }
Set-Content -Path (Join-Path $NginxDir "conf\nginx.conf") -Value $conf -Encoding ascii
$prefix = (& $fwd $NginxDir) + "/"
$test = & (Join-Path $NginxDir "nginx.exe") -p $prefix -t 2>&1
if ($LASTEXITCODE -ne 0) { $test | Write-Host; throw "nginx -t failed: nothing was started. Fix the error above and run again." }

Write-Host "4/6 scheduled task '$TaskName' (at start-up, and a check every 5 minutes that it runs)"
$action = New-ScheduledTaskAction -Execute "powershell.exe" `
    -Argument "-NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File `"$AppRoot\deploy\scripts\start_nginx.ps1`" -NginxDir `"$NginxDir`""
$boot = New-ScheduledTaskTrigger -AtStartup
$every = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(1) -RepetitionInterval (New-TimeSpan -Minutes 5)
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable -MultipleInstances IgnoreNew `
    -ExecutionTimeLimit (New-TimeSpan -Minutes 5)
Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger @($boot, $every) -Settings $settings -User "SYSTEM" -RunLevel Highest -Force | Out-Null
Start-ScheduledTask -TaskName $TaskName

Write-Host "5/6 firewall: allow 443 and 80 (redirect), close direct access to $AppPort"
if (-not (Get-NetFirewallRule -DisplayName $Rules[0] -ErrorAction SilentlyContinue)) {
    New-NetFirewallRule -DisplayName $Rules[0] -Direction Inbound -Protocol TCP -LocalPort 443 -Action Allow -Profile Private,Domain | Out-Null }
if (-not (Get-NetFirewallRule -DisplayName $Rules[1] -ErrorAction SilentlyContinue)) {
    New-NetFirewallRule -DisplayName $Rules[1] -Direction Inbound -Protocol TCP -LocalPort 80 -Action Allow -Profile Private,Domain | Out-Null }
if (Get-NetFirewallRule -DisplayName $OldRule -ErrorAction SilentlyContinue) { Disable-NetFirewallRule -DisplayName $OldRule }

if ($UpdateEnv) {
    Write-Host "6/6 app behind nginx: .env backed up, API_HOST=127.0.0.1, API_COOKIE_SECURE=true, APP_PUBLIC_URL=https://$ServerName"
    Copy-Item $EnvFile (Join-Path $AppRoot (".env.before-nginx-{0:yyyyMMdd-HHmmss}" -f (Get-Date)))
    Set-EnvLine "API_HOST" "127.0.0.1"
    Set-EnvLine "API_COOKIE_SECURE" "true"
    Set-EnvLine "APP_PUBLIC_URL" "https://$ServerName"
    Restart-Web
} else {
    Write-Host "6/6 skipped (-UpdateEnv not given): the app still listens on all addresses and sends non-secure cookies."
}

Start-Sleep -Seconds 8
$health = & curl.exe -sk --max-time 10 "https://127.0.0.1/api/health" -H "Host: $ServerName"
Write-Host "Health through nginx: $health"
if ($health -notmatch '"ok"') { Write-Warning "The portal did not answer through nginx yet. See $LogDir\nginx_error.log; to undo: .\install_nginx.ps1 -Uninstall" }
else { Write-Host "Done. HR opens https://$ServerName/ from now on." }
