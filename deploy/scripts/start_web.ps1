# Task Scheduler: "APIS Attendance Web" (always-on FastAPI + built React UI; host/port come from .env).
# Uses pythonw.exe (windowless) so console close / Ctrl+C signals cannot kill the server.
param([string]$AppDir)                 # another checkout (staging); default: APIS_APP_ROOT or C:\APIS_Attendance_Automation\app
if ($AppDir) { $env:APIS_APP_ROOT = $AppDir }
. "$PSScriptRoot\common.ps1"
if ($AppDir -and (Test-Path (Join-Path $AppRoot ".env"))) {   # staging: its logs go where its own .env says, never into production's
    $line = Get-Content (Join-Path $AppRoot ".env") | Where-Object { $_ -match '^\s*APP_LOG_DIR\s*=\s*\S' } | Select-Object -First 1
    if ($line) { $LogDir = ($line -split "=", 2)[1].Trim().Trim('"') }
}

$PythonW = Join-Path $AppRoot ".venv\Scripts\pythonw.exe"
if (-not (Test-Path $PythonW)) { $PythonW = $Python }

New-Item -ItemType Directory -Force -Path $LogDir | Out-Null
$stamp = Get-Date -Format "yyyy-MM"
$outLog = Join-Path $LogDir "web_stdout_$stamp.log"
$errLog = Join-Path $LogDir "web_stderr_$stamp.log"

"==== {0:yyyy-MM-dd HH:mm:ss} web serve (pythonw)" -f (Get-Date) | Out-File -Append -Encoding utf8 $outLog
$proc = Start-Process -FilePath $PythonW -ArgumentList @("main.py", "serve") -WorkingDirectory $AppRoot `
    -RedirectStandardOutput $outLog -RedirectStandardError $errLog -PassThru -Wait
"==== {0:yyyy-MM-dd HH:mm:ss} exit code {1}" -f (Get-Date), $proc.ExitCode | Out-File -Append -Encoding utf8 $outLog
exit $proc.ExitCode
