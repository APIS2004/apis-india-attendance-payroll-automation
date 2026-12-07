# Blue-green deployment: assessment of the production PC

## What runs today (inspected read-only, 07-Dec-2026)

- One Windows PC. The app runs as the scheduled task "APIS Attendance Web": one uvicorn process on `0.0.0.0:8000`,
  code in `C:\APIS_Attendance_Automation\app`, SQLite database in `...\data\database`.
- Nothing listens on 80 or 443; nginx is not installed (templates exist in `deploy/nginx`).
- Delivery (`docs/devops/CD_PIPELINE.md`): PR merged to develop -> CI -> release workflow moves main -> the
  "APIS GitHub Auto-Sync" task (every 2 min) deploys main only when every CI check is green, outside the job windows,
  backs up the database, restarts the web task, checks `/api/health` reports the new commit, and rolls the checkout back
  automatically if it is not healthy and no migration ran. Every deploy is logged in `deployments.jsonl`.

So CI-gated automatic deployment, health checks, logs, backup and automatic rollback exist. What is missing for true
blue-green is a second environment and a traffic switch: today the restart costs a few seconds of downtime.

## Why it is not switched on in this change

1. A traffic switch needs something in front of the two app instances. Nothing is installed for that, and installing
   software on the server needs approval (standing rule).
2. Both colours would share one SQLite file. A release with a migration changes the schema under the old colour, so
   such releases must stop the old colour first (as now) or keep migrations backward compatible.
3. Calling the current restart "blue-green" would be untrue, so it is not renamed.

## Smallest working design (for approval)

| Piece | Choice |
|---|---|
| Two environments | `app_blue` and `app_green` folders (same venv layout), ports 8001 and 8002 |
| Switch | nginx on port 8000 (the address users already use), upstream file pointing at the live colour; `nginx -s reload` switches without dropping connections |
| Deploy | sync script checks out main into the idle colour, installs, builds, starts it on its port, runs `/api/health` (commit match) and smoke tests (sign-in page, `/api/v1/command-centre` with a service token) |
| Switch traffic | rewrite the upstream to the idle colour, reload nginx, keep the old colour running 10 minutes, then stop it |
| Rollback | point the upstream back (seconds); the previous colour's folder is kept until the next deploy |
| Migrations | a release with a migration: back up, stop the old colour's scheduled jobs, migrate, then switch; the old colour is not used again for that release |
| Monitoring | `deployments.jsonl` gains the colour and switch time; the monitor task (`register_monitor.ps1`) is not registered on the server today and would be |

Needed from IT: approval to install nginx for Windows (portable zip, no service needed; `deploy/scripts/install_nginx.ps1`
exists) and to change the web task to start the live colour. With that, the scripts can be written and tested on the
staging setup (`setup_staging.ps1`) before production.
