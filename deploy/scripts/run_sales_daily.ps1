# Task Scheduler: "APIS Field Sales Daily".
# First downloads yesterday's three Bizom reports (20447, 4218, 6472) into storage\sales_inbox with Selenium
# (--fetch-bizom; needs Google Chrome and BIZOM_USERNAME / BIZOM_PASSWORD in .env - without them it alerts HR and the run
# uses whatever is already in the inbox). Then takes yesterday's Bizom Attendance (+ EOD, Call Variance) files from storage\sales_inbox, counts the day and prepares
# the emails (sent automatically only when Field Sales Settings > "Send automatically" is on).
# Exit codes: 0 ok, 1 some emails failed, 3 failed (alert emailed), 4 already running.
. "$PSScriptRoot\common.ps1"
exit (Invoke-App -Name "sales_daily" -Arguments @("sales-run-daily", "--fetch-bizom"))
