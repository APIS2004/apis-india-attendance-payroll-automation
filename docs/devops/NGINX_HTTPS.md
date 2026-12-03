# nginx and HTTPS in front of the HR Command Centre

Closes SEC-02 (the app served directly over HTTP on the LAN at `:8000`).

```
before   HR browser --HTTP--> 192.168.1.147:8000 (the app, on all addresses)
after    HR browser --HTTPS 443--> nginx --HTTP--> 127.0.0.1:8000 (the app, this machine only)
         http://192.168.1.147/ redirects to https://192.168.1.147/
```

HR opens **https://192.168.1.147/** from then on. Bookmarks to `http://192.168.1.147:8000` stop working once the app
listens on 127.0.0.1 only; tell HR the new address the day it changes.

## What nginx does here

| | |
|---|---|
| HTTPS | the company certificate; TLS 1.2 and 1.3 only; HSTS |
| Redirect | port 80 sends everything to HTTPS |
| HR Assistant | `/api/v1/ai/chat` streams answers: buffering off, 10-minute reads |
| Uploads | up to 64 MB (Bizom files are up to 60 MB) |
| Long requests | 5 minutes (month-end generation, big uploads) |
| Speed | gzip for text, JSON, JS, CSS; the built UI (`/assets/`, hashed names) cached for a year |
| Logs | `data\logs\nginx_access.log` and `nginx_error.log`; each request's id is passed to the app as `X-Request-ID`, so nginx and app log lines match |
| Hidden | no nginx version in headers or error pages |

The app keeps setting its own security headers (CSP, `X-Content-Type-Options`, `Referrer-Policy`, `Cache-Control`).
It trusts `X-Forwarded-For` / `X-Forwarded-Proto` only from 127.0.0.1 (`main.py`), so nobody on the LAN can fake their
address (sign-in rate limits are per client).

nginx's Windows build is officially less tuned than its Linux build (at most ~1,024 connections). For 2-3 HR users
that is ample.

## What APIS IT provides

1. **nginx**: the stable Windows zip from https://nginx.org/en/download.html, downloaded by IT.
2. **Certificate** for the address HR uses. For `https://192.168.1.147/` it must contain a Subject Alternative Name
   **`IP:192.168.1.147`** (a certificate for a name only will show a warning). PEM format, with the intermediate
   chain appended to the certificate file.
3. **Private key** in PEM, **without a passphrase** (nginx on Windows cannot ask for one). The installer makes it
   readable by Administrators and SYSTEM only.
4. The company root certificate trusted on HR's PCs (normally already there through group policy).

## Install (on the server, PowerShell as Administrator, outside 09:00-11:00 IST)

```powershell
cd C:\APIS_Attendance_Automation\app\deploy\scripts
.\install_nginx.ps1 -NginxZip C:\Installers\nginx-<version>.zip -CertFile C:\Certs\portal.pem -KeyFile C:\Certs\portal.key -UpdateEnv
```

It:
1. copies nginx to `C:\APIS_Attendance_Automation\nginx` and the certificate to its `certs` folder;
2. writes `nginx\conf\nginx.conf` from `deploy\nginx\nginx.conf.template` and checks it (`nginx -t`); nothing starts if
   the check fails;
3. registers the task **APIS Nginx** (at start-up, plus a check every 5 minutes that restarts nginx if it stopped);
4. opens ports 443 and 80 in Windows Firewall and disables the old "APIS Attendance Web (TCP 8000)" rule;
5. with `-UpdateEnv`: backs up `.env`, sets `API_HOST=127.0.0.1`, `API_COOKIE_SECURE=true` and
   `APP_PUBLIC_URL=https://192.168.1.147` (links in emails), and restarts the app;
6. checks `https://127.0.0.1/api/health` through nginx.

Automatic deploys keep working unchanged: the deploy script checks the app on 127.0.0.1 and does not touch nginx.

## Undo

```powershell
.\install_nginx.ps1 -Uninstall
```

Stops and removes the task, closes 443 / 80, re-enables port 8000, restores the `.env` backup and restarts the app:
HR is back on `http://192.168.1.147:8000`.

## Later changes

- New certificate: replace `nginx\certs\portal.crt` / `portal.key`, then `nginx\nginx.exe -p C:/APIS_Attendance_Automation/nginx/ -s reload`.
- Config change: edit `deploy\nginx\nginx.conf.template` in Git (CI checks it with `nginx -t` and real requests),
  then run the installer again.
- A DNS name later (e.g. `hr.apis.local`): a certificate for that name, then `-ServerName hr.apis.local` with the installer.
