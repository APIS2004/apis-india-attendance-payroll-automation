# UAT kit (synthetic data only)

Repeatable end-to-end acceptance run in a real browser. Uses **synthetic data only** and a throwaway database; it never
calls Pocket HRMS (mock transport) and never sends email (test mode).

```bash
# 1. a throwaway environment (never the production .env / database)
export APP_ENV=development AUTH_MODE=local API_HOST=127.0.0.1 API_PORT=8020 DB_PROFILE=dev_sqlite \
       DB_SQLITE_PATH=/tmp/uat/uat.db APP_STORAGE_DIR=/tmp/uat/storage APP_LOG_DIR=/tmp/uat/logs \
       APP_SECRET_KEY=<random 64 hex> APP_BOOTSTRAP_PASSWORD=root POCKET_HRMS_AUTH_TOKEN=uat-mock-token
# 2. data, server, walkthrough (from the repository root; UI built with `npx vite build`)
python tools/uat/load_synthetic.py
python main.py serve --port 8020 &
mkdir -p /tmp/uat/shots /tmp/uat/files    # Bizom sample files are written by the loader's helpers (see walkthrough step 8)
node tools/uat/walkthrough.js /tmp/uat
```

The walkthrough prints a JSON list of journeys with PASS / FAIL and evidence, browser console errors and any 5xx API
answers. Results of the 2026-11-28 run: `docs/TESTING_REPORT.md` §3.
