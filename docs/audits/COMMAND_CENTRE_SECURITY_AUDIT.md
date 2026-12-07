# Command Centre security audit

| Check | Result |
|---|---|
| Token storage | `POCKET_HRMS_AUTH_TOKEN` only in the server `.env`; not in the repository; the probe prints its length only |
| Token in logs | Client error messages are sanitised (`_safe_message`); probe tests assert no values or token are printed |
| Sensitive endpoints | GetESSPassword, GetEmployeeLending and all five POST endpoints are refused in code (`BLOCKED_ENDPOINTS`) and in the probe |
| Discovery calls | GET only; no salary, lending, expense or password endpoint called; reports hold counts, not people |
| Authorisation | All 12 Command Centre routes require VIEW_INSIGHTS; settings save requires MANAGE_SETTINGS and CSRF header |
| Input validation | Dates parsed and range-limited (92 days history, 422 otherwise); group/category patterns constrained; code list validated against the master |
| PII on the page | Name, code, department, location only; no phone, email, bank or salary in Command Centre payloads |
| Public repository | Exception codes kept in the database, not in code or docs |
| Exports | The Command Centre has no file export; other xlsx exports already disable formula and URL conversion |

No new issue found. Residual: the app listens on 0.0.0.0:8000 over plain HTTP on the office network (existing; see
`docs/devops/NGINX_HTTPS.md`).
