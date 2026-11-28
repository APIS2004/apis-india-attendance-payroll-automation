# Task Scheduler: "APIS Monitor" - operational checks every 15 minutes; emails HR-IT when something is wrong
# (deduplicated: the same problem at most every 6 hours). docs/devops/MONITORING_GUIDE.md
param([string]$AppDir)
if ($AppDir) { $env:APIS_APP_ROOT = $AppDir }
. "$PSScriptRoot\common.ps1"
exit (Invoke-App -Name "monitor" -Arguments @("monitor", "--alert"))
