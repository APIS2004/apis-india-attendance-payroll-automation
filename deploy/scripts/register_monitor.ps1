# Registers "APIS Monitor" (run_monitor.ps1) every 15 minutes. Run in an elevated PowerShell:
#   .\deploy\scripts\register_monitor.ps1 -User "APIS\svc_attendance"
param(
    [Parameter(Mandatory = $true)][string]$User,
    [int]$IntervalMinutes = 15
)
$ErrorActionPreference = "Stop"
$Scripts = $PSScriptRoot
$cred = Get-Credential -UserName $User -Message "Password for the account that runs APIS Monitor"
$pw = $cred.GetNetworkCredential().Password
$action = New-ScheduledTaskAction -Execute "powershell.exe" -Argument "-NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File `"$Scripts\run_monitor.ps1`""
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable `
    -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Minutes 10)
Register-ScheduledTask -TaskName "APIS Monitor" -Action $action -Trigger (New-ScheduledTaskTrigger -AtStartup) -Settings $settings `
    -User $User -Password $pw -RunLevel Limited -Force | Out-Null

$svc = New-Object -ComObject "Schedule.Service"; $svc.Connect()
$folder = $svc.GetFolder("\")
$def = $folder.GetTask("APIS Monitor").Definition
$rep = $def.Triggers.Create(1)
$rep.StartBoundary = (Get-Date).AddMinutes(2).ToString("s")
$rep.Repetition.Interval = "PT${IntervalMinutes}M"
$rep.Repetition.StopAtDurationEnd = $false
$rep.Enabled = $true
$folder.RegisterTaskDefinition("APIS Monitor", $def, 6, $User, $pw, 1) | Out-Null
Get-ScheduledTask -TaskName "APIS Monitor" | Select-Object TaskName, State | Format-Table -AutoSize
