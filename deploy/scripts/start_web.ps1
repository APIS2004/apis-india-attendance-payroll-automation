# Task Scheduler: "APIS Attendance Web" (always-on FastAPI + built React UI; host/port come from .env).
# Uses pythonw.exe (windowless) so console close / Ctrl+C signals cannot kill the server.
. "$PSScriptRoot\common.ps1"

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
