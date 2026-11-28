"""The forecast rule is plain arithmetic: same-weekday mean of the last 8 weeks, 80% range, backtest error."""

import statistics
from datetime import date, timedelta

from analytics.service import MIN_POINTS, Z80, forecast

MON = date(2026, 10, 5)


def _weeks(values_by_weekday: dict[int, list[float]], weeks: int) -> list[tuple[date, float]]:
    out = []
    for w in range(weeks):
        for wd, vals in values_by_weekday.items():
            out.append((MON + timedelta(weeks=w, days=wd), vals[w % len(vals)]))
    return out


def test_same_weekday_mean_and_80_percent_range():
    series = _weeks({0: [80, 90], 1: [95]}, 6)                       # Mondays alternate 80/90, Tuesdays always 95
    f = forecast(series, horizon=2)
    assert f["available"] and [p["date"] for p in f["points"]] == ["2026-11-16", "2026-11-17"]   # next Mon, Tue only
    mon = [80, 90] * 3
    sd = statistics.stdev(mon)
    assert f["points"][0]["value"] == 85.0
    assert f["points"][0]["low"] == round(85 - Z80 * sd, 1) and f["points"][0]["high"] == round(85 + Z80 * sd, 1)
    assert f["points"][1] == {"date": "2026-11-17", "value": 95.0, "low": 95.0, "high": 95.0, "n": 6}
    assert f["backtest"]["days"] > 0 and f["backtest"]["mae"] is not None
    assert "not a target" in f["method"]


def test_range_never_leaves_0_to_100():
    f = forecast(_weeks({0: [100, 40]}, 6), horizon=1)
    assert 0 <= f["points"][0]["low"] and f["points"][0]["high"] <= 100


def test_not_enough_history_says_so():
    f = forecast([(MON + timedelta(weeks=w), 90.0) for w in range(MIN_POINTS - 1)])
    assert f["available"] is False and "at least" in f["reason"] and f["points"] == []
    assert forecast([])["available"] is False


def test_days_without_uploads_are_not_forecast():
    f = forecast(_weeks({0: [90], 2: [92], 4: [94]}, 6), horizon=5)          # Mon / Wed / Fri only
    assert {date.fromisoformat(p["date"]).weekday() for p in f["points"]} <= {0, 2, 4}
