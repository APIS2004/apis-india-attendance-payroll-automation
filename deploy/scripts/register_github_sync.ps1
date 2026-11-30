# Registers the pull-based deployment task (sync_from_github.ps1) - repeats every few minutes.
#
#   .\register_github_sync.ps1                                   # as today: current user, only while signed in
#   .\register_github_sync.ps1 -User "APIS\svc_attendance"       # recommended: service account, runs without sign-in
#   .\register_github_sync.ps1 -User "APIS\svc_attendance" -TaskName "APIS Staging Auto-Sync" `
#       -SyncArgs "-AppDir C:\APIS_Attendance_Automation_staging\app -Branch develop -WebTask 'APIS Staging Web' -NoBackup -IgnoreWindow"
#
# The service account needs: modify rights on the app folder, rights to stop/start the web task, and GitHub CLI signed in
# (gh auth login) with READ-ONLY access to this repository (fine-grained token: Contents read + Actions read) so the
# CI gate can work. See docs/devops/SECURITY_PIPELINE.md.
param(
    [int]$IntervalMinutes = 2,              # how often main is checked; a check with nothing new is only a git fetch
    [string]$User,
    [string]$TaskName = "APIS GitHub Auto-Sync",
    [string]$SyncArgs = ""
)
$ErrorActionPreference = "Stop"
$Scripts = $PSScriptRoot
$arg = "-NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File `"$Scripts\sync_from_github.ps1`" $SyncArgs".Trim()
$action = New-ScheduledTaskAction -Execute "powershell.exe" -Argument $arg
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable `
    -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Minutes 30)

if ($User) {
    $cred = Get-Credential -UserName $User -Message "Password for the account that runs $TaskName"
    $pw = $cred.GetNetworkCredential().Password
    $trigger = New-ScheduledTaskTrigger -AtStartup
    Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger -Settings $settings -User $User -Password $pw `
        -RunLevel Limited -Force | Out-Null
    $TargetUser = $User; $logonType = 1          # TASK_LOGON_PASSWORD: runs whether the user is signed in or not
} else {
    $TargetUser = "$env:USERDOMAIN\$env:USERNAME"
    $principal = New-ScheduledTaskPrincipal -UserId $TargetUser -LogonType Interactive -RunLevel Limited
    $trigger = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
    Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger -Settings $settings -Principal $principal -Force | Out-Null
    $pw = $null; $logonType = 3                  # TASK_LOGON_INTERACTIVE_TOKEN: only while signed in
}

# Add the repeating time trigger (COM API: repetition without an end date works on every Windows version).
$svc = New-Object -ComObject "Schedule.Service"; $svc.Connect()
$folder = $svc.GetFolder("\")
$def = $folder.GetTask($TaskName).Definition
$def.Settings.IdleSettings.StopOnIdleEnd = $false
$def.Settings.IdleSettings.RestartOnIdle = $false
$rep = $def.Triggers.Create(1)  # TASK_TRIGGER_TIME
$rep.StartBoundary = (Get-Date).AddMinutes(1).ToString("s")
$rep.Repetition.Interval = "PT${IntervalMinutes}M"
$rep.Repetition.StopAtDurationEnd = $false
$rep.Enabled = $true
$folder.RegisterTaskDefinition($TaskName, $def, 6, $TargetUser, $pw, $logonType) | Out-Null

Get-ScheduledTask -TaskName "APIS *" | Select-Object TaskName, State | Format-Table -AutoSize
