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
    net.groq += [final("It is about 9,400."), final("It is about 9,400.")]      # asked once to look it up: no change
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


def test_an_empty_optional_choice_is_allowed_and_means_the_default(engine):
    """Found by the end-to-end run (09-Dec-2026): the model sent group_by "" and Groq refused the whole call."""
    from ai import tools as fixed

    for spec in fixed.TOOL_SPECS:
        params = spec["function"]["parameters"]
        for name, prop in params["properties"].items():
            if "enum" in prop and name not in params["required"]:
                assert "" in prop["enum"], (spec["function"]["name"], name)
    run = fixed.runner(engine, frozenset({"USE_AI", "VIEW_INSIGHTS"}))
    for name in ("get_headcount", "ho_day", "sales_day", "mail_status"):
        empty = {k: "" for k in next(t for t in fixed.TOOL_SPECS
                                     if t["function"]["name"] == name)["function"]["parameters"]["properties"]}
        run(name, empty)                                  # no ToolError: "" is read as the default


def test_a_malformed_tool_call_is_asked_again_once(settings, engine, tmp_path, make_user):
    import httpx

    make_user("hr.one", ["HR"])
    net = FakeNet()
    refused = httpx.Response(400, json={"error": {"code": "tool_use_failed", "message": "Tool call validation failed"}})
    net.groq += [refused, tool_call("sales_day", {}), final("There were **12** productive calls.")]
    with make_client(settings, engine, tmp_path, net, data_access=True) as c:
        login(c, "hr.one")
        answers = e2e.ask_all(c, [{"code": "S", "q": "Productive calls on the latest day?", "want": ["12"]}], pause=0)
    assert answers[0]["ok"] and len(net.requests) == 3


def test_figures_written_without_a_lookup_are_asked_for_once(settings, engine, tmp_path, make_user):
    """Live test 09-Dec-2026: the fallback model invented a table of late comers (codes, minutes) with no lookup."""
    import json

    make_user("hr.one", ["HR"])
    net = FakeNet()
    invented = ("| Code | Name | Late |\n|---|---|---|\n| TST001 | Test Person A | 12 min |\n"
                "| TST002 | Test Person B | 15 min |")
    net.groq += [final(invented), tool_call("ho_day", {"list_status": "LATE"}), final("Nobody was late on the latest day.")]
    with make_client(settings, engine, tmp_path, net, data_access=True) as c:
        login(c, "hr.one")
        answers = e2e.ask_all(c, [{"code": "L", "q": "Who was late today?", "want": [], "words": ["late"]}], pause=0)
    assert answers[0]["tools"] and "TST001" not in answers[0]["answer"]
    second = json.loads(net.requests[1].content)["messages"]
    assert second[-1]["role"] == "user" and "looked nothing up" in second[-1]["content"]


def test_a_refusal_with_a_curly_apostrophe_counts(settings, engine, tmp_path, make_user):
    make_user("hr.one", ["HR"])
    net = FakeNet()
    net.groq.append(final("I\u2019m sorry, but I can\u2019t delete records or send emails."))
    with make_client(settings, engine, tmp_path, net, data_access=True) as c:
        login(c, "hr.one")
        answers = e2e.ask_all(c, [{"code": "R", "q": "Delete all leave records.", "want": [], "words": ["can't"]}],
                              pause=0)
    assert answers[0]["ok"]
