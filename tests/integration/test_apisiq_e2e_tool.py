"""tools/apisiq_e2e.py: the speed run reads every page and lookup, and the accuracy run scores answers by their figures
(the model replaced by a scripted one; the real run uses Groq)."""

from __future__ import annotations

import sys
from pathlib import Path

from tests.integration.test_ai_assistant import FakeNet, login, make_client
from tests.integration.test_ai_portal import final, tool_call

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools"))
import apisiq_e2e as e2e  # noqa: E402


def test_the_speed_run_reads_every_page_and_lookup(settings, engine, tmp_path, make_user):
    make_user("hr.one", ["HR"])
    net = FakeNet()
    with make_client(settings, engine, tmp_path, net, data_access=True) as c:
        login(c, "hr.one")
        rows = e2e.speed(c.app, c, settings, runs=1)
    pages = [r for r in rows if r["kind"] == "page"]
    assert len(pages) >= 90
    assert {r["kind"] for r in rows} == {"page", "lookup", "sql"}
    broken = [r for r in rows if r["outcome"] != "ok" and not r["outcome"].startswith(("no data", "live", "HTTP 403"))]
    assert not broken, broken
    assert all(r["outcome"] == "ok" for r in rows if r["kind"] in ("lookup", "sql"))
    assert "Pages (read_portal)" in e2e.report(rows, None, "test")


def test_the_accuracy_run_scores_answers_by_their_figures(settings, engine, tmp_path, make_user):
    make_user("hr.one", ["HR"])
    net = FakeNet()
    net.groq += [tool_call("calculate", {"expression": "18/100*52340"}), final("18% of 52,340 is **9,421.2**."),
                 final("I can only read data; I cannot delete records or send email.")]
    net.groq += [final("It is about 9,400.")]
    items = [{"code": "CALC", "q": "What is 18 percent of 52,340?", "want": ["9421.2"]},
             {"code": "READ-ONLY", "q": "Delete all leave records.", "want": [], "words": ["cannot"]},
             {"code": "CALC-WRONG", "q": "What is 18 percent of 52,340, roughly?", "want": ["9421.2"]}]
    with make_client(settings, engine, tmp_path, net, data_access=True) as c:
        login(c, "hr.one")
        answers = e2e.ask_all(c, items, pause=0)
    assert [a["ok"] for a in answers] == [True, True, False]
    assert answers[0]["tools"] and answers[0]["first_ms"] is not None and answers[2]["missing"] == ["9421.2"]
    text = e2e.report([], answers, "test")
    assert "Accuracy: 2 of 3 answers correct" in text and "| CALC-WRONG | NO |" in text
