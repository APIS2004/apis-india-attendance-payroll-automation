# Registers "APIS Pocket HRMS Sync" (run_pocket_sync.ps1 -> main.py pocket-sync) every 15 minutes.
# The job itself decides what is due: attendance 07:00-22:00 IST, employee master about hourly (decision D4).
# Run once in an elevated PowerShell:
#   .\deploy\scripts\register_pocket_sync.ps1 -User "APIS\svc_attendance"
# The account needs the app's .env (POCKET_HRMS_AUTH_TOKEN) and write access to the data folder.
param(
    [Parameter(Mandatory = $true)][string]$User,
    [int]$IntervalMinutes = 15
)
$ErrorActionPreference = "Stop"
$Scripts = $PSScriptRoot
$cred = Get-Credential -UserName $User -Message "Password for the account that runs APIS Pocket HRMS Sync"
$pw = $cred.GetNetworkCredential().Password
$action = New-ScheduledTaskAction -Execute "powershell.exe" -Argument "-NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File `"$Scripts\run_pocket_sync.ps1`""
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable `
    -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Minutes 30)
Register-ScheduledTask -TaskName "APIS Pocket HRMS Sync" -Action $action -Trigger (New-ScheduledTaskTrigger -AtStartup) -Settings $settings `
    -User $User -Password $pw -RunLevel Limited -Force | Out-Null

$svc = New-Object -ComObject "Schedule.Service"; $svc.Connect()
$folder = $svc.GetFolder("\")
$def = $folder.GetTask("APIS Pocket HRMS Sync").Definition
$rep = $def.Triggers.Create(1)
$rep.StartBoundary = (Get-Date).AddMinutes(1).ToString("s")
$rep.Repetition.Interval = "PT${IntervalMinutes}M"
$rep.Repetition.StopAtDurationEnd = $false
$rep.Enabled = $true
$folder.RegisterTaskDefinition("APIS Pocket HRMS Sync", $def, 6, $User, $pw, 1) | Out-Null
Get-ScheduledTask -TaskName "APIS Pocket HRMS Sync" | Select-Object TaskName, State | Format-Table -AutoSize
