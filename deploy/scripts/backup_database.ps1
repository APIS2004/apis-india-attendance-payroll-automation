# Task Scheduler: "APIS Database Backup" (daily 23:30). Online backup, integrity-checked, old copies pruned.
# Then attendance retention (daily/retention.py): only after a good backup, and only when
# jobs.attendance_retention_auto is on (otherwise it prints that it is off and does nothing).
. "$PSScriptRoot\common.ps1"
$code = Invoke-App -Name "backup" -Arguments @("backup")
if ($code -ne 0) { exit $code }
exit (Invoke-App -Name "retention" -Arguments @("attendance-retention", "--auto"))
