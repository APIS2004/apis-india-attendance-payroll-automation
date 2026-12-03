# Task Scheduler: "APIS Nginx" (deploy/scripts/install_nginx.ps1). Starts nginx if it is not running; every 5 minutes
# the same task checks again, so a crashed nginx is back within minutes. Configuration: <NginxDir>\conf\nginx.conf.
param([string]$NginxDir = "C:\APIS_Attendance_Automation\nginx")
$ErrorActionPreference = "Stop"
$exe = Join-Path $NginxDir "nginx.exe"
if (-not (Test-Path $exe)) { exit 1 }
if (Get-Process -Name nginx -ErrorAction SilentlyContinue) { exit 0 }
$prefix = ($NginxDir -replace '\', '/') + "/"
$log = Join-Path (Split-Path $NginxDir -Parent) ("data\logs\nginx_start_{0:yyyy-MM}.log" -f (Get-Date))
"{0:yyyy-MM-dd HH:mm:ss} starting nginx" -f (Get-Date) | Out-File -Append -Encoding utf8 $log
Start-Process -FilePath $exe -ArgumentList @("-p", $prefix) -WorkingDirectory $NginxDir -WindowStyle Hidden
Start-Sleep -Seconds 2
if (-not (Get-Process -Name nginx -ErrorAction SilentlyContinue)) {
    "{0:yyyy-MM-dd HH:mm:ss} nginx did not stay up - see nginx_error.log" -f (Get-Date) | Out-File -Append -Encoding utf8 $log
    exit 1
}
