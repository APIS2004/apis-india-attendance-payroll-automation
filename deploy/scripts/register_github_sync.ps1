# Registers "APIS GitHub Auto-Sync" to check GitHub (origin/main) every 5 minutes
# and auto-deploy updates into C:\APIS_Attendance_Automation\app.
param(
    [int]$IntervalMinutes = 5
)
$ErrorActionPreference = "Stop"
$Scripts = $PSScriptRoot
$TargetUser = "$env:USERDOMAIN\$env:USERNAME"
$principal = New-ScheduledTaskPrincipal -UserId $TargetUser -LogonType Interactive -RunLevel Limited
$action = New-ScheduledTaskAction -Execute "powershell.exe" -Argument "-NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File `"$Scripts\sync_from_github.ps1`""
$trigger = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable `
    -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Minutes 15)

Register-ScheduledTask -TaskName "APIS GitHub Auto-Sync" -Action $action -Trigger $trigger -Settings $settings -Principal $principal -Force | Out-Null

$svc = New-Object -ComObject "Schedule.Service"; $svc.Connect()
$folder = $svc.GetFolder("\")
$def = $folder.GetTask("APIS GitHub Auto-Sync").Definition
$def.Settings.IdleSettings.StopOnIdleEnd = $false
$def.Settings.IdleSettings.RestartOnIdle = $false
$rep = $def.Triggers.Create(1)  # TASK_TRIGGER_TIME
$rep.StartBoundary = (Get-Date).AddMinutes(1).ToString("s")
$rep.Repetition.Interval = "PT${IntervalMinutes}M"
$rep.Repetition.StopAtDurationEnd = $false
$rep.Enabled = $true
$folder.RegisterTaskDefinition("APIS GitHub Auto-Sync", $def, 6, $TargetUser, $null, 3) | Out-Null

Get-ScheduledTask -TaskName "APIS *" | Select-Object TaskName, State | Format-Table -AutoSize
