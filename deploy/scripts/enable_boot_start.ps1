# Makes the APIS app start when the server boots and keep running with nobody signed in.
#
# Switches the existing APIS tasks to run as the CURRENT user with "Run whether user is logged on or not" (S4U: no
# password is stored, so it also works for an account without a password) and adds an "At startup" trigger to the
# web app and the GitHub auto-sync. The tasks' own schedules (1-minute web watchdog, Pocket HRMS sync, 09:30 daily,
# 23:30 backup, monthly, 5-minute GitHub sync) are kept, and they now fire without a sign-in too.
#
# GitHub auto-sync works unattended because the repository is public: git fetches without credentials and the CI gate
# reads the check runs anonymously when GitHub CLI is not signed in (sync_from_github.ps1).
#
# Why the current user and not -System (register_tasks.ps1 -System / enable_always_on_boot.bat): the checkout, .venv
# and data belong to this user, and a mix of user and SYSTEM tasks breaks deploys (a user task cannot stop a SYSTEM
# web process, so new code would sit on disk behind an old server).
#
# Run once in an elevated PowerShell (Run as Administrator), signed in as the account that owns the tasks:
#   powershell -ExecutionPolicy Bypass -File C:\APIS_Attendance_Automation\app\deploy\scripts\enable_boot_start.ps1
param(
    [string[]]$TaskNames = @("APIS Attendance Web", "APIS Daily Attendance", "APIS Database Backup",
                             "APIS Monthly Summary", "APIS Pocket HRMS Auto-Sync", "APIS GitHub Auto-Sync"),
    [string[]]$StartupTasks = @("APIS Attendance Web", "APIS GitHub Auto-Sync")
)
$ErrorActionPreference = "Stop"
$isAdmin = ([Security.Principal.WindowsPrincipal] [Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole(
    [Security.Principal.WindowsBuiltInRole]::Administrator)
if (-not $isAdmin) { throw "Run this in an Administrator PowerShell (Run as Administrator)." }

$user = "$env:USERDOMAIN\$env:USERNAME"
$principal = New-ScheduledTaskPrincipal -UserId $user -LogonType S4U -RunLevel Limited

foreach ($name in $TaskNames) {
    $task = Get-ScheduledTask -TaskName $name -ErrorAction SilentlyContinue
    if (-not $task) { Write-Warning "Task not found, skipped: $name"; continue }
    if ($StartupTasks -contains $name) {
        $triggers = @($task.Triggers)
        if (-not ($triggers | Where-Object { $_.CimClass.CimClassName -eq "MSFT_TaskBootTrigger" })) {
            $triggers += New-ScheduledTaskTrigger -AtStartup
        }
        Set-ScheduledTask -TaskName $name -Principal $principal -Trigger $triggers | Out-Null
    } else {
        Set-ScheduledTask -TaskName $name -Principal $principal | Out-Null
    }
}

Get-ScheduledTask -TaskName "APIS *" | ForEach-Object {
    $boot = [bool]($_.Triggers | Where-Object { $_.CimClass.CimClassName -eq "MSFT_TaskBootTrigger" })
    [pscustomobject]@{ Task = $_.TaskName; RunsAs = $_.Principal.UserId; Logon = $_.Principal.LogonType; AtStartup = $boot }
} | Format-Table -AutoSize
Write-Host "Done. Tasks with Logon = S4U run whether or not anyone is signed in."
