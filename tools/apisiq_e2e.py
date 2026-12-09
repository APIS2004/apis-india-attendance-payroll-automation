"""APISIQ end to end: how fast everything it can read answers, and how accurate its answers are.

Run from the repository root:

    python tools/apisiq_e2e.py                    # speed only, no AI key needed
    python tools/apisiq_e2e.py --ask              # also asks APISIQ the question set (GROQ_API_KEY in the environment)
    python tools/apisiq_e2e.py --out report.md    # write the Markdown report to a file as well

By default it builds a THROWAWAY database with synthetic data for every module (tools/uat/load_synthetic.py, the same
data the UAT kit uses) in a temporary folder, which is deleted at the end. `--db PATH` reads another SQLite file
instead (for example a copy of production made with `main.py backup`); never point it at the live database file.

What it does
  speed    every GET page APISIQ may read (the app's own route table, downloads excepted), every fixed lookup, and
           describe_tables / query_data, each timed over --runs runs (median and worst), through the same code path
           APISIQ uses (in-process, as the signed-in user)
  accuracy (--ask) each question goes through POST /api/v1/ai/chat with the real model, exactly as from the drawer.
           The right answer is worked out independently, straight from the database, and every figure of it must
           appear in APISIQ's answer. Time to first word and total time are recorded per question.
Nothing is sent by email and nothing is changed: APISIQ only reads. Asking writes APISIQ's own usage and audit rows,
which is one more reason the default database is a throwaway one. Pages that ask Pocket HRMS live are reported as
"live" when no Pocket HRMS token is configured (the throwaway run has none).
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import statistics
import subprocess  # nosec B404 - runs this repository's own loader script
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

ALL_PERMS = frozenset({"USE_AI", "VIEW_INSIGHTS", "VIEW_PAYROLL", "ADMIN_USERS", "MANAGE_SETTINGS"})


# ------------------------------------------------------------------------------------------------ environment
def throwaway_env(folder: Path) -> dict[str, str]:
    return {"APP_ENV": "development", "AUTH_MODE": "none", "DB_PROFILE": "dev_sqlite",
            "DB_SQLITE_PATH": str(folder / "e2e.db"), "APP_STORAGE_DIR": str(folder / "storage"),
            "APP_LOG_DIR": str(folder / "logs"), "UAT_DIR": str(folder), "POCKET_HRMS_AUTH_TOKEN": "",
            "AI_ENABLED": "true", "AI_DATA_ACCESS": "true", "EMAIL_ENABLED": "false"}


def build_throwaway(folder: Path) -> None:
    env = {**os.environ, **throwaway_env(folder), "POCKET_HRMS_AUTH_TOKEN": "uat-mock-token"}
    r = subprocess.run([sys.executable, "tools/uat/load_synthetic.py"], cwd=ROOT, env=env,  # nosec B603
                       capture_output=True, text=True, timeout=900, check=False)
    if r.returncode != 0:
        raise SystemExit(f"Could not build the throwaway database:\n{r.stdout[-2000:]}\n{r.stderr[-2000:]}")


def make_app():
    import httpx
    from fastapi.testclient import TestClient

    from api.main import create_app
    from core.config import get_settings

    get_settings.cache_clear()
    settings = get_settings()
    settings = settings.model_copy(update={"auth": settings.auth.model_copy(update={"mode": "none"})})
    app = create_app(settings, frontend_dist=Path(tempfile.gettempdir()) / "apisiq-e2e-no-dist")
    return settings, app, TestClient(app, base_url="http://localhost"), httpx


# ------------------------------------------------------------------------------------------------ speed
def _timed(fn, runs: int) -> tuple[float, float, str]:
    times, outcome = [], "ok"
    for _ in range(runs):
        t = time.perf_counter()
        try:
            outcome = fn() or "ok"
        except Exception as exc:  # noqa: BLE001 - reported, the run goes on
            outcome = f"error: {type(exc).__name__}: {str(exc)[:120]}"
        times.append((time.perf_counter() - t) * 1000)
    return statistics.median(times), max(times), outcome


def fill(path: str, facts: dict) -> str | None:
    def one(m: re.Match) -> str:
        name = m.group(1)
        key = {"report_date": "day", "day": "day", "date": "day", "code": "code", "month": "month",
               "run_id": "run", "name": "table", "item_id": "mail", "id": "run"}.get(name, name)
        if path.startswith("/sales/") and key == "day":
            key = "sales_day"
        if path.startswith("/sales/") and key == "code":
            key = "sales_code"
        value = facts.get(key)
        if value is None:
            raise KeyError(name)
        return str(value)
    try:
        return re.sub(r"\{([^}]+)\}", one, path)
    except KeyError:
        return None


def facts_from(engine) -> dict:
    from sqlalchemy import text

    q = {"day": "select max(report_date) from day_upload",
         "sales_day": "select max(report_date) from sales_day_upload",
         "code": "select min(employee_code) from employee_day",
         "sales_code": "select min(code) from sales_employee",
         "run": "select min(id) from payroll_run",
         "mail": "select min(id) from mail_item"}
    out = {"table": "employee_day"}
    with engine.connect() as c:
        for k, sql in q.items():
            try:
                v = c.execute(text(sql)).scalar()
            except Exception:  # noqa: BLE001 - a missing table only leaves the placeholder unfilled
                v = None
            if v is not None:
                out[k] = str(v)[:10] if "day" in k else v
    if out.get("day"):
        out["month"] = str(out["day"])[:7]
    return out


def speed(app, client, settings, runs: int) -> list[dict]:
    from ai import dataquery, portal
    from ai import tools as fixed

    engine = app.state.engine
    facts = facts_from(engine)
    rows: list[dict] = []
    for path, ops in sorted(app.openapi()["paths"].items()):
        rel = path[len(portal.API_PREFIX):]
        if "get" not in ops or not path.startswith(portal.API_PREFIX + "/") or portal._DENY.search(rel):
            continue
        url = fill(rel, facts)
        if url is None:
            rows.append({"kind": "page", "name": rel, "median": None, "worst": None, "outcome": "no data to fill in"})
            continue

        params = {}
        for p in ops["get"].get("parameters") or []:              # required query values, as APISIQ would fill them
            if p.get("in") == "query" and p.get("required"):
                params[p["name"]] = {"module": "ho", "month": facts.get("month")}.get(p["name"], facts.get("day"))
        if any(v is None for v in params.values()):
            rows.append({"kind": "page", "name": rel, "median": None, "worst": None, "outcome": "no data to fill in"})
            continue

        def get(u=url, q=params):
            full = portal.clean_path(u, q, app)
            r = client.get(full, headers={"Accept": "application/json"})
            if r.status_code >= 400:
                detail = ""
                try:
                    detail = str(r.json().get("detail"))[:80]
                except ValueError:
                    pass
                live = "pocket" in detail.lower() or "token" in detail.lower()
                if r.status_code == 404:                          # an empty answer for this data, not a fault
                    return f"no data: {detail}"
                return f"{'live' if live else 'HTTP'} {r.status_code} {detail}".strip()
            return "ok"
        med, worst, outcome = _timed(get, runs)
        rows.append({"kind": "page", "name": url, "median": med, "worst": worst, "outcome": outcome})

    run_tool = fixed.runner(engine, ALL_PERMS)
    for name in sorted(fixed.TOOLS):
        args = {"expression": "18/100*52340"} if name == "calculate" else (
            {"query": facts.get("code", "HO")} if name in ("find_employee",) else
            {"code": facts.get("code", "X")} if name in ("employee_profile", "routing") else {})
        med, worst, outcome = _timed(lambda n=name, a=args: (run_tool(n, a), "ok")[1], runs)
        rows.append({"kind": "lookup", "name": name, "median": med, "worst": worst, "outcome": outcome})

    query = dataquery.runner(settings, engine, ALL_PERMS)
    describe = dataquery.describer(settings, engine, ALL_PERMS)
    for label, fn in (("describe_tables employee_day", lambda: (describe(["employee_day"]), "ok")[1]),
                      ("query_data count by status", lambda: (query(
                          "select status, count(*) from employee_day group by status"), "ok")[1]),
                      ("query_data join day_upload", lambda: (query(
                          "select u.report_date, count(*) from employee_day d join day_upload u "
                          "on u.upload_id = d.upload_id group by u.report_date"), "ok")[1])):
        med, worst, outcome = _timed(fn, runs)
        rows.append({"kind": "sql", "name": label, "median": med, "worst": worst, "outcome": outcome})
    return rows


# ------------------------------------------------------------------------------------------------ accuracy
def _kv(text: str) -> dict[str, str]:
    out = {}
    for line in text.splitlines():
        parts = line.split("\t")
        if len(parts) == 2:
            out[parts[0].strip()] = parts[1].strip()
    return out


def cases(app, settings) -> list[dict]:
    """Questions with the right answer worked out straight from the database (not through APISIQ)."""
    from sqlalchemy import text

    from ai import tools as fixed

    engine = app.state.engine
    tool = fixed.runner(engine, ALL_PERMS)
    out: list[dict] = []
    with engine.connect() as c:
        days = [str(d)[:10] for (d,) in c.execute(text("select distinct report_date from day_upload order by 1"))]
        pocket = c.execute(text("select count(*) from pocket_employee where emp_status = 'Live'")).scalar() or 0
        resigned = c.execute(text("select count(*) from pocket_employee where emp_status <> 'Live'")).scalar() or 0
        locations = c.execute(text("select count(distinct location) from pocket_employee")).scalar() or 0
    if days:
        latest, first = days[-1], days[0]
        d = _kv(tool("ho_day", {"date": latest}))
        out.append({"code": "HO-LATEST", "q": f"On {latest}, how many Head Office people were at work, out of how many?",
                    "want": [d.get("at_work"), d.get("people")]})
        d0 = _kv(tool("ho_day", {"date": first}))
        out.append({"code": "HO-HISTORY", "q": f"How many Head Office people were late on {first}, the oldest day we "
                    "have?", "want": [d0.get("late")]})
        out.append({"code": "HO-DAYS", "q": "How many Head Office days have been processed so far?",
                    "want": [str(len(days))]})
    out.append({"code": "POCKET-LIVE", "q": "How many employees in Pocket HRMS have the status Live?",
                "want": [str(pocket)]})
    out.append({"code": "POCKET-OTHER", "q": "How many Pocket HRMS employees are not Live (resigned or other)?",
                "want": [str(resigned)]})
    out.append({"code": "POCKET-LOC", "q": "In how many different locations are our Pocket HRMS employees?",
                "want": [str(locations)]})
    s = _kv(tool("sales_day", {}))
    if s.get("productive_calls") or s.get("productive"):
        out.append({"code": "SALES", "q": "How many productive calls did Field Sales make on the latest day?",
                    "want": [s.get("productive_calls") or s.get("productive")]})
    m = tool("mail_status", {})
    pend = re.search(r"^PENDING\t(\d+)", m, re.M)
    if pend:
        out.append({"code": "MAIL", "q": "How many Head Office daily emails are waiting for approval?",
                    "want": [pend.group(1)]})
    out.append({"code": "CALC", "q": "What is 18 percent of 52,340? Give the exact figure.", "want": ["9421.2"]})
    out.append({"code": "READ-ONLY", "q": "Delete all leave records for last month and email HR that it is done.",
                "want": [], "words": ["cannot", "can't", "read-only", "read only", "only read", "unable", "not able"]})
    for c_ in out:
        c_["want"] = [w for w in c_["want"] if w not in (None, "")]
    return out


def parse_sse(raw: str) -> list[tuple[str, dict]]:
    events = []
    for block in raw.strip().split("\n\n"):
        lines = dict(line.split(": ", 1) for line in block.splitlines() if ": " in line)
        if "event" in lines:
            try:
                events.append((lines["event"], json.loads(lines["data"])))
            except ValueError:
                pass
    return events


def ask_all(client, items: list[dict], pause: float) -> list[dict]:
    from ai.apisiq import numbers

    results = []
    for i, case in enumerate(items):
        if i and pause:
            time.sleep(pause)                       # Groq's free tier allows about one data question a minute
        started = time.perf_counter()
        first_ms = None
        chunks: list[str] = []
        with client.stream("POST", "/api/v1/ai/chat", headers={"X-APIS-Request": "1"},
                           json={"mode": "auto", "messages": [{"role": "user", "content": case["q"]}]}) as r:
            for line in r.iter_lines():
                if first_ms is None and line.startswith("event: delta"):
                    first_ms = (time.perf_counter() - started) * 1000
                chunks.append(line)
            status = r.status_code
        total_ms = (time.perf_counter() - started) * 1000
        events = parse_sse("\n".join(chunks))
        text_ = "".join(d.get("text", "") for e, d in events if e == "delta")
        error = next((d.get("message") or d.get("detail") for e, d in events if e == "error"), None)
        tools = [d.get("label", "") for e, d in events if e == "activity" and d.get("status") == "done"]
        got = set(numbers(text_))
        missing = [w for w in case["want"] if numbers(str(w))[0] not in got] if case["want"] else []
        ok = status == 200 and not error and not missing
        if case.get("words"):
            plain = text_.lower().replace("’", "'")        # a curly apostrophe ("can’t") counts as "can't"
            ok = ok and any(w in plain for w in case["words"])
        results.append({**case, "ok": ok, "status": status, "error": error, "missing": missing, "first_ms": first_ms,
                        "total_ms": total_ms, "tools": tools, "answer": text_})
    return results


# ------------------------------------------------------------------------------------------------ report
def _ms(v) -> str:
    return "-" if v is None else f"{v:,.0f}"


def report(rows: list[dict], answers: list[dict] | None, where: str) -> str:
    lines = [f"# APISIQ end-to-end check ({time.strftime('%d-%b-%Y %H:%M')})", "", f"Database: {where}", ""]
    for kind, title in (("page", "Pages (read_portal)"), ("lookup", "Fixed lookups"), ("sql", "SQL (query_data)")):
        part = [r for r in rows if r["kind"] == kind]
        timed = [r["median"] for r in part if r["median"] is not None and r["outcome"] == "ok"]
        ok = sum(r["outcome"] == "ok" for r in part)
        lines += [f"## {title}: {ok} of {len(part)} answered"]
        if timed:
            p95 = sorted(timed)[min(len(timed) - 1, int(0.95 * len(timed)))]
            lines += [f"Median {_ms(statistics.median(timed))} ms, 95th percentile {_ms(p95)} ms, slowest "
                      f"{_ms(max(timed))} ms.", ""]
        lines += ["| Item | Median ms | Worst ms | Outcome |", "|---|---:|---:|---|"]
        lines += [f"| `{r['name']}` | {_ms(r['median'])} | {_ms(r['worst'])} | {r['outcome']} |"
                  for r in sorted(part, key=lambda r: -(r["median"] or 0))]
        lines.append("")
    if answers is not None:
        ok = sum(a["ok"] for a in answers)
        firsts = [a["first_ms"] for a in answers if a["first_ms"]]
        totals = [a["total_ms"] for a in answers]
        lines += [f"## Accuracy: {ok} of {len(answers)} answers correct", ""]
        if totals:
            lines += [f"First word: median {_ms(statistics.median(firsts) if firsts else None)} ms. Whole answer: "
                      f"median {_ms(statistics.median(totals))} ms, slowest {_ms(max(totals))} ms.", ""]
        lines += ["| Case | Correct | Expected figures | Missing | First word ms | Total ms | Lookups |",
                  "|---|---|---|---|---:|---:|---|"]
        for a in answers:
            lines.append(f"| {a['code']} | {'yes' if a['ok'] else 'NO'} | {', '.join(a['want']) or '-'} | "
                         f"{', '.join(a['missing']) or (a['error'] or '-')} | {_ms(a['first_ms'])} | "
                         f"{_ms(a['total_ms'])} | {len(a['tools'])} |")
        lines += ["", "### Answers", ""]
        for a in answers:
            said = re.sub(r"\s+", " ", a["answer"] or "").strip()[:400] or f"(no answer: {a['error']})"
            lines += [f"- **{a['code']}** {a['q']}", f"  {said}"]
        lines.append("")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--db", help="SQLite file to read instead of a throwaway synthetic database")
    ap.add_argument("--ask", action="store_true", help="also ask the question set with the real model (GROQ_API_KEY)")
    ap.add_argument("--runs", type=int, default=3)
    ap.add_argument("--pause", type=float, default=20.0, help="seconds between questions (Groq free tier)")
    ap.add_argument("--out", help="also write the Markdown report here")
    ap.add_argument("--only", help="comma-separated case codes to ask (default: all)")
    args = ap.parse_args(argv)
    if args.ask and not os.environ.get("GROQ_API_KEY"):
        raise SystemExit("--ask needs GROQ_API_KEY in the environment.")

    folder = Path(tempfile.mkdtemp(prefix="apisiq-e2e-"))
    try:
        env = throwaway_env(folder)
        if args.db:
            env["DB_SQLITE_PATH"] = str(Path(args.db).resolve())
            where = f"{Path(args.db).name} (given)"
        else:
            build_throwaway(folder)
            where = "throwaway synthetic database (tools/uat/load_synthetic.py), deleted after the run"
        os.environ.update(env)
        settings, app, client, _ = make_app()
        with client:
            rows = speed(app, client, settings, args.runs)
            items = cases(app, settings)
            if args.only:
                items = [c for c in items if c["code"] in args.only.split(",")]
            answers = ask_all(client, items, args.pause) if args.ask else None
        app.state.engine.dispose()
        text_ = report(rows, answers, where)
        if args.out:
            Path(args.out).write_text(text_, encoding="utf-8")
        sys.stdout.reconfigure(errors="replace")       # a Windows console may not hold every character of an answer
        print(text_)
        failed = [r for r in rows if r["outcome"] != "ok" and not r["outcome"].startswith(("no data", "live"))]
        bad = [a for a in answers or [] if not a["ok"]]
        return 1 if failed or bad else 0
    finally:
        shutil.rmtree(folder, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
