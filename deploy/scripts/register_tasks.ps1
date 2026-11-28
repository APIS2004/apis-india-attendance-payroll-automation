# Registers the Windows Task Scheduler tasks.
# 1) Server always-on at system boot (recommended, run in an Administrator PowerShell):
#      .\deploy\scripts\register_tasks.ps1 -System
# 2) Server with a specific domain/service account (run in an Administrator PowerShell):
#      .\deploy\scripts\register_tasks.ps1 -User "APIS\svc_attendance"
# 3) Current signed-in user session only (no Admin required, runs while signed in):
#      .\deploy\scripts\register_tasks.ps1 -CurrentUser
param(
    [string]$User,
    [switch]$CurrentUser,
    [switch]$System,
    [string]$DailyTime = "09:30",
    [string]$BackupTime = "23:30",
    [string]$MonthlyTime = "10:00"
)
$ErrorActionPreference = "Stop"
if (-not $CurrentUser -and -not $User -and -not $System) {
    throw "Specify -System, -User 'DOMAIN\account', or -CurrentUser."
}

$Scripts = $PSScriptRoot
function New-PsAction([string]$script) {
    New-ScheduledTaskAction -Execute "powershell.exe" -Argument "-NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File `"$Scripts\$script`""
}

$base = @{ AllowStartIfOnBatteries = $true; DontStopIfGoingOnBatteries = $true; StartWhenAvailable = $true; MultipleInstances = "IgnoreNew" }
$webSettings = New-ScheduledTaskSettingsSet @base -ExecutionTimeLimit ([TimeSpan]::Zero) -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1)
$jobSettings = New-ScheduledTaskSettingsSet @base -ExecutionTimeLimit (New-TimeSpan -Hours 2) -RestartCount 2 -RestartInterval (New-TimeSpan -Minutes 15)

if ($System) {
    $isAdmin = ([Security.Principal.WindowsPrincipal] [Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
    if (-not $isAdmin) {
        throw "Registering -System boot tasks requires an Administrator PowerShell (Run as Administrator)."
    }
    $TargetUser = "NT AUTHORITY\SYSTEM"
    $principal = New-ScheduledTaskPrincipal -UserId $TargetUser -LogonType ServiceAccount -RunLevel Highest
    $webTrigger = New-ScheduledTaskTrigger -AtStartup

    # Stop any existing user-session web instance before switching to SYSTEM boot service.
    Stop-ScheduledTask -TaskName "APIS Attendance Web" -ErrorAction SilentlyContinue
    Get-CimInstance Win32_Process -Filter "Name like 'python%'" -ErrorAction SilentlyContinue |
        Where-Object { $_.CommandLine -match 'main\.py\s+serve' } |
        ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }

    Register-ScheduledTask -TaskName "APIS Attendance Web" -Action (New-PsAction "start_web.ps1") -Trigger $webTrigger `
        -Settings $webSettings -Principal $principal -Force | Out-Null

    Register-ScheduledTask -TaskName "APIS Daily Attendance" -Action (New-PsAction "run_daily_report.ps1") `
        -Trigger (New-ScheduledTaskTrigger -Daily -At $DailyTime) -Settings $jobSettings -Principal $principal -Force | Out-Null

    Register-ScheduledTask -TaskName "APIS Database Backup" -Action (New-PsAction "backup_database.ps1") `
        -Trigger (New-ScheduledTaskTrigger -Daily -At $BackupTime) -Settings $jobSettings -Principal $principal -Force | Out-Null

    Register-ScheduledTask -TaskName "APIS Monthly Summary" -Action (New-PsAction "run_monthly_report.ps1") `
        -Trigger (New-ScheduledTaskTrigger -Daily -At $MonthlyTime) -Settings $jobSettings -Principal $principal -Force | Out-Null

    if (-not (Get-NetFirewallRule -DisplayName "APIS Attendance Web (TCP 8000)" -ErrorAction SilentlyContinue)) {
        New-NetFirewallRule -DisplayName "APIS Attendance Web (TCP 8000)" -Direction Inbound -Protocol TCP -LocalPort 8000 -Action Allow -Profile Private,Domain | Out-Null
    }
    $logonType = 5  # TASK_LOGON_SERVICE_ACCOUNT
    $pw = $null
} elseif ($CurrentUser) {
    $TargetUser = "$env:USERDOMAIN\$env:USERNAME"
    $principal = New-ScheduledTaskPrincipal -UserId $TargetUser -LogonType Interactive -RunLevel Limited
    $webTrigger = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME

    Register-ScheduledTask -TaskName "APIS Attendance Web" -Action (New-PsAction "start_web.ps1") -Trigger $webTrigger `
        -Settings $webSettings -Principal $principal -Force | Out-Null

    Register-ScheduledTask -TaskName "APIS Daily Attendance" -Action (New-PsAction "run_daily_report.ps1") `
        -Trigger (New-ScheduledTaskTrigger -Daily -At $DailyTime) -Settings $jobSettings -Principal $principal -Force | Out-Null

    Register-ScheduledTask -TaskName "APIS Database Backup" -Action (New-PsAction "backup_database.ps1") `
        -Trigger (New-ScheduledTaskTrigger -Daily -At $BackupTime) -Settings $jobSettings -Principal $principal -Force | Out-Null

    Register-ScheduledTask -TaskName "APIS Monthly Summary" -Action (New-PsAction "run_monthly_report.ps1") `
        -Trigger (New-ScheduledTaskTrigger -Daily -At $MonthlyTime) -Settings $jobSettings -Principal $principal -Force | Out-Null
    $logonType = 3  # TASK_LOGON_INTERACTIVE_TOKEN
    $pw = $null
} else {
    $TargetUser = $User
    $cred = Get-Credential -UserName $User -Message "Password for the account that runs the APIS Attendance tasks"
    $pw = $cred.GetNetworkCredential().Password
    $logonType = 1  # TASK_LOGON_PASSWORD

    Register-ScheduledTask -TaskName "APIS Attendance Web" -Action (New-PsAction "start_web.ps1") -Trigger (New-ScheduledTaskTrigger -AtStartup) `
        -Settings $webSettings -User $User -Password $pw -RunLevel Limited -Force | Out-Null

    Register-ScheduledTask -TaskName "APIS Daily Attendance" -Action (New-PsAction "run_daily_report.ps1") `
        -Trigger (New-ScheduledTaskTrigger -Daily -At $DailyTime) -Settings $jobSettings -User $User -Password $pw -RunLevel Limited -Force | Out-Null

    Register-ScheduledTask -TaskName "APIS Database Backup" -Action (New-PsAction "backup_database.ps1") `
        -Trigger (New-ScheduledTaskTrigger -Daily -At $BackupTime) -Settings $jobSettings -User $User -Password $pw -RunLevel Limited -Force | Out-Null

    Register-ScheduledTask -TaskName "APIS Monthly Summary" -Action (New-PsAction "run_monthly_report.ps1") `
        -Trigger (New-ScheduledTaskTrigger -Daily -At $MonthlyTime) -Settings $jobSettings -User $User -Password $pw -RunLevel Limited -Force | Out-Null
}

$svc = New-Object -ComObject "Schedule.Service"; $svc.Connect()
$folder = $svc.GetFolder("\")

# Harden APIS Attendance Web: never stop on idle, plus 1-minute watchdog trigger (IgnoreNew keeps single instance).
$webDef = $folder.GetTask("APIS Attendance Web").Definition
$webDef.Settings.IdleSettings.StopOnIdleEnd = $false
$webDef.Settings.IdleSettings.RestartOnIdle = $false
$watch = $webDef.Triggers.Create(1)           # 1 = TASK_TRIGGER_TIME
$watch.StartBoundary = (Get-Date).AddMinutes(1).ToString("s")
$watch.Repetition.Interval = "PT1M"
$watch.Repetition.StopAtDurationEnd = $false
$watch.Enabled = $true
$folder.RegisterTaskDefinition("APIS Attendance Web", $webDef, 6, $TargetUser, $pw, $logonType) | Out-Null

# Switch Monthly Summary trigger to "monthly, day 1" via COM.
$def = $folder.GetTask("APIS Monthly Summary").Definition
$def.Triggers.Clear()
$t = $def.Triggers.Create(4)                 # 4 = TASK_TRIGGER_MONTHLY
$t.StartBoundary = (Get-Date -Day 1 -Hour ([int]$MonthlyTime.Split(":")[0]) -Minute ([int]$MonthlyTime.Split(":")[1]) -Second 0).ToString("s")
$t.DaysOfMonth = 1
$t.MonthsOfYear = 4095                       # every month
$folder.RegisterTaskDefinition("APIS Monthly Summary", $def, 6, $TargetUser, $pw, $logonType) | Out-Null

if ($System) {
    Start-ScheduledTask -TaskName "APIS Attendance Web"
    Start-Sleep -Seconds 3
}

Get-ScheduledTask -TaskName "APIS *" | Select-Object TaskName, State | Format-Table
Write-Host "Registered. Check the server time zone is India Standard Time:  tzutil /g"
