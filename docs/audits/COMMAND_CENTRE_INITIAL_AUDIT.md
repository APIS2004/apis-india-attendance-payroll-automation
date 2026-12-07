# Command Centre initial audit (07-Dec-2026)

Scope: `frontend/src/pages/CommandCentrePage.tsx`, `frontend/src/pages/commandCentre/*`, `command_centre/*`,
`api/routers/command_centre.py`, `integrations/pockethrms/*`, the Bizom summary it reads, and its deployment.

| Area | State found | Action |
|---|---|---|
| Frontend | React 19 + Vite + TypeScript; Three.js hive (lazy chunk, flat fallback for reduced motion / no WebGL); GSAP + Lenis scroll; one shared live request for band and panel | Hero changed to HO / Plant / Sales columns |
| Backend | FastAPI, 12 routes, all permission-gated (VIEW_INSIGHTS; settings save needs MANAGE_SETTINGS) | No change needed |
| Pocket integration | Master: one un-paged call, active decided from EmpStatus in code; SP paged from OffSet 0; 30-day attendance windows; blocked endpoint list | Verified against live API; comments now cite the evidence |
| Category / source | Pocket Category; exception list in settings; HO-Sales relabelled to HO | One defect: Bizom day figures still counted an exception person |
| Location | case/space/punctuation folding only | Verified alias added (SAHAANPUR) |
| History | Pocket from 26-Nov-2026; Bizom from Nov-2025; Module 1 per processed day | Back-fill proposed, not run |
| Data quality | Action inbox lists duplicates, placeholders, spellings, look-alikes | Unchanged |
| Tests | pytest integration suite for the Command Centre, vitest App tests | New tests for each change |
| Deployment | CI -> release -> server pulls main, restarts in place, health check, automatic rollback | Blue-green assessed: needs a proxy (see deployment doc) |
| Scheduled tasks | Daily Attendance, Monthly Summary and Pocket HRMS Auto-Sync tasks are **disabled** on the server | Explains why the last Module 1 day is 29-Nov; re-enabling needs a go-ahead |
