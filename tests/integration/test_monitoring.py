"""Operational monitoring (main.py monitor): each check, the alert de-duplication and the CLI exit codes.
No network: the web check is given a fake HTTP answer."""

from __future__ import annotations

import json
from datetime import timedelta

import httpx
import pytest

from monitoring import ops
from monitoring.health import Status


def by_name(results):
    return {r.name: r for r in results}


def test_fresh_database_flags_the_missing_backup(settings, engine):
    r = by_name(ops.run(settings, engine, web=False))
    assert r["Database"].status is Status.OK
    assert r["Backup"].status is Status.FAIL and "no successful" in r["Backup"].detail
    assert r["Jobs"].status is Status.OK and r["Deployment"].status is Status.OK
    assert r["Sign-in"].status is Status.OK and r["Disk"].status in (Status.OK, Status.WARN, Status.FAIL)


def test_backup_and_failed_job_are_seen(settings, engine):
    from daily import jobs
    from database.connection import session_scope

    jobs.backup(settings, engine, trigger="MANUAL", actor="tester")
    assert by_name(ops.run(settings, engine, web=False))["Backup"].status is Status.OK
    with session_scope(engine) as s:
        run = jobs.start_job(s, "DAILY", "2026-11-27", "SCHEDULED", "scheduler")
        jobs.finish_job(s, run, jobs.FAILED, None, "boom")
    r = by_name(ops.run(settings, engine, web=False))["Jobs"]
    assert r.status is Status.FAIL and r.detail == "DAILY failed"


def test_web_check_reads_the_health_body(settings, monkeypatch):
    answers = iter([httpx.Response(200, json={"status": "ok", "version": "abc123"}),
                    httpx.Response(503, json={"status": "not_ready"}),
                    httpx.Response(200, json={"status": "not_ready"})])

    def fake_get(url, timeout):
        resp = next(answers)
        resp.elapsed = timedelta(milliseconds=40)
        return resp

    monkeypatch.setattr(httpx, "get", fake_get)
    ok = ops.check_web(settings)
    assert ok.status is Status.OK and "abc123" in ok.detail
    assert ops.check_web(settings).status is Status.FAIL
    assert ops.check_web(settings).status is Status.FAIL          # 200 alone is not enough: the body must say ok


def test_web_check_fails_when_nothing_answers(settings, monkeypatch):
    def refuse(url, timeout):
        raise httpx.ConnectError("refused")

    monkeypatch.setattr(httpx, "get", refuse)
    assert ops.check_web(settings).status is Status.FAIL


def test_deployment_record_and_log_errors(settings, engine):
    log_dir = settings.logging.dir
    log_dir.mkdir(parents=True, exist_ok=True)
    (log_dir / "deployments.jsonl").write_text(
        json.dumps({"sha": "a" * 40, "result": "success", "finished": "2026-11-28T10:00:00Z"}) + "\n"
        + json.dumps({"sha": "b" * 40, "result": "failed", "step": "init-db", "started": "2026-11-28T11:00:00Z"}) + "\n",
        encoding="utf-8")
    d = ops.check_deployment(settings)
    assert d.status is Status.FAIL and "init-db" in d.detail and "bbbbbbbbbbbb" in d.detail
    now = ops.now_utc().isoformat()
    lines = [json.dumps({"ts": now, "level": "ERROR", "msg": "x"})] * ops.LOG_ERRORS_WARN + ["not json"]
    (log_dir / settings.logging.file_name).write_text("\n".join(lines), encoding="utf-8")
    assert ops.check_log_errors(settings).status is Status.WARN


def test_failed_sign_ins_warn(settings, engine):
    from database.connection import session_scope
    from security.audit import record_activity

    with session_scope(engine) as s:
        for _ in range(ops.FAILED_LOGINS_WARN):
            record_activity(s, "LOGIN", "FAILED", username="x", detail={"reason": "bad_password"})
    assert ops.check_security(engine).status is Status.WARN


def test_alerts_are_deduplicated_and_recovery_is_reported(settings, engine, monkeypatch):
    from daily import jobs

    sent = []
    monkeypatch.setattr(jobs, "alert", lambda s, st, subject, body: sent.append((subject, body)) or "SAVED")
    bad = [ops.Result("Backup", Status.FAIL, "no successful database backup recorded"), ops.Result("Disk", Status.OK, "fine")]
    assert ops.maybe_alert(settings, engine, bad) == "SAVED"
    assert ops.maybe_alert(settings, engine, bad) is None                          # same problem, within 6 h: quiet
    worse = bad + [ops.Result("Jobs", Status.FAIL, "DAILY failed")]
    assert ops.maybe_alert(settings, engine, worse) == "SAVED"                     # new problem: alert again
    good = [ops.Result("Backup", Status.OK, "ok")]
    assert ops.maybe_alert(settings, engine, good) == "SAVED" and "OK again" in sent[-1][0]
    assert ops.maybe_alert(settings, engine, good) is None
    assert len(sent) == 3 and "<script" not in sent[0][1]


def test_cli_exit_codes(isolated_env, capsys):
    import main

    main.main(["init-db"])
    assert main.main(["monitor", "--no-web"]) == 2                                 # no backup yet
    assert "[FAIL] Backup" in capsys.readouterr().out
    assert main.main(["backup", "--manual"]) == 0
    capsys.readouterr()
    code = main.main(["monitor", "--no-web", "--json"])
    results = {r["name"]: r for r in json.loads(capsys.readouterr().out)}
    assert results["Backup"]["status"] == "OK"
    assert code in (0, 1) or results["Disk"]["status"] == "FAIL"                  # depends only on this machine's free disk


@pytest.mark.parametrize("header,expected", [("a.example:8000", "a.example"), ("[::1]:8000", "::1"), ("::1", "::1"), ("LOCALHOST", "localhost")])
def test_host_name_parsing(header, expected):
    from api.main import host_name

    assert host_name(header) == expected
