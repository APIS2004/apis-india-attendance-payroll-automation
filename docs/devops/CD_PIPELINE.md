# Continuous delivery: from a merged PR to the live app with no manual step

```
PR merged into develop
  -> CI on develop (backend, frontend, security, smoke)            GitHub, ~6 min
  -> green? .github/workflows/release.yml promotes it to main        GitHub, < 1 min
       fast-forward when possible (the commit CI tested is deployed as is)
       else a merge commit + CI on it, and develop is fast-forwarded to it
  -> deploy/scripts/sync_from_github.ps1 on the production PC        every 2 min (Task Scheduler)
       deploys main only when ALL CI checks of the commit are green,
       outside the job windows (08:45-11:15 and 23:15-23:45 IST),
       with a database backup first and an automatic rollback when no migration ran
  -> open browser tabs pick up the new build (UpdateNotice)          within 1 min
       a tab in the background reloads at once; a tab in use shows a notice and loads it on the next page change
```

Typical time from merge to live: about 10 minutes (outside the job windows).

## What is still a person's decision

| Step | Who | Why |
|---|---|---|
| Merging a PR into develop | a reviewer | from now on this **is** the release: green develop goes live |
| A deploy that changed the database and then failed | HR-IT | never rolled back automatically (BACKUP_ROLLBACK_GUIDE.md) |
| Holding a change back | the author | put `[skip deploy]` in the commit message; it stays on develop until the next commit is promoted |

## Why the server pulls instead of GitHub pushing

The repository is **public**. A GitHub self-hosted runner on the production PC could run code from a fork's pull request
on that machine, and the PC is not reachable from GitHub's own runners. So GitHub only moves `main`, and the PC
fetches and checks it, as before.

## Settings on GitHub (recommended, a repository owner sets them)

- Branch protection on **develop**: require a pull request and the CI checks to pass before merging. Without it, a
  direct push to develop that passes CI goes live.
- Nothing else is needed: the release workflow pushes with the built-in token (`contents: write`) and starts CI on a
  merge commit with `actions: write`.

## On the production PC (one-time, HR-IT, as the account that runs the task)

```powershell
cd C:\APIS_Attendance_Automation\app\deploy\scripts
.\register_github_sync.ps1            # re-registers the task with the 2-minute interval (was 5)
```

## Troubleshooting

- `github_sync_YYYY-MM.log` in the data logs folder: every deploy, every reason it is waiting (CI not finished, job
  window), and "Cleared a stale deploy lock" when a killed run had left its lock behind (previously that blocked deploys
  for 30 minutes without a word).
- `deployments.jsonl`: one line per deploy with commit, backup, migrations and result.
- GitHub › Actions › "Release (develop -> main)": what was promoted and how.
