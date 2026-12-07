"""Request timing (blueprint 13): every API response carries `Server-Timing: app;dur=<ms>`, and per route and IST day
the web process keeps count, p50 / p95 / p99 / max and the number over budget, written to ops.latency_daily at most
once a minute (in a thread, never in the request).

Percentiles come from up to SAMPLE_CAP timings per route and day kept by this process; the row is replaced on each
write (one web process in production, so the row is the day's figure).
"""

from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass, field
from datetime import date

from sqlalchemy import Engine, update

from core.timeutils import today_ist

log = logging.getLogger("latency")

SAMPLE_CAP = 5000
FLUSH_SECONDS = 60
# budget per route prefix (ms); the first match wins
BUDGETS: tuple[tuple[str, float], ...] = (("/api/v2/", 25.0), ("/api/v1/ai/", 30000.0), ("/api/", 1000.0))


def budget_for(route: str) -> float:
    """route: "GET /api/v2/employees" (the method is ignored)."""
    path = route.split(" ", 1)[-1]
    for prefix, ms in BUDGETS:
        if path.startswith(prefix):
            return ms
    return 1000.0


@dataclass
class _Stat:
    count: int = 0
    over: int = 0
    max_ms: float = 0.0
    samples: list[float] = field(default_factory=list)


_stats: dict[tuple[date, str], _Stat] = {}
_lock = threading.Lock()
_last_flush = time.monotonic()
_flushing = False


def record(route: str, ms: float) -> None:
    key = (today_ist(), route[:160])
    with _lock:
        s = _stats.setdefault(key, _Stat())
        s.count += 1
        s.max_ms = max(s.max_ms, ms)
        if ms > budget_for(route):
            s.over += 1
        if len(s.samples) < SAMPLE_CAP:
            s.samples.append(ms)
        else:                                   # keep a spread over the day: overwrite in rotation
            s.samples[s.count % SAMPLE_CAP] = ms


def _pct(sorted_ms: list[float], p: float) -> float:
    if not sorted_ms:
        return 0.0
    i = min(len(sorted_ms) - 1, max(0, round(p / 100 * len(sorted_ms) + 0.5) - 1))
    return round(sorted_ms[i], 2)


def snapshot() -> list[dict]:
    with _lock:
        items = [(k, s.count, s.over, s.max_ms, sorted(s.samples)) for k, s in _stats.items()]
    return [{"day": d, "route": r, "count": c, "over_budget": o, "max_ms": round(m, 2), "p50_ms": _pct(xs, 50),
             "p95_ms": _pct(xs, 95), "p99_ms": _pct(xs, 99)} for (d, r), c, o, m, xs in items]


def flush(engine: Engine) -> int:
    """Write every route's figures; drops days before today from memory afterwards."""
    from database.models.platform import LatencyDaily

    rows = snapshot()
    t = LatencyDaily.__table__
    with engine.begin() as conn:
        for r in rows:
            values = {k: r[k] for k in ("count", "over_budget", "max_ms", "p50_ms", "p95_ms", "p99_ms")}
            done = conn.execute(update(t).where(t.c.day == r["day"], t.c.route == r["route"]).values(**values))
            if done.rowcount == 0:
                conn.execute(t.insert().values(day=r["day"], route=r["route"], **values))
    today = today_ist()
    with _lock:
        for k in [k for k in _stats if k[0] < today]:
            del _stats[k]
    return len(rows)


def maybe_flush(engine: Engine) -> None:
    """Called after each response: starts a flush thread when the last one is a minute old."""
    global _last_flush, _flushing
    now = time.monotonic()
    with _lock:
        if _flushing or now - _last_flush < FLUSH_SECONDS:
            return
        _flushing, _last_flush = True, now

    def run() -> None:
        global _flushing
        try:
            flush(engine)
        except Exception:                       # noqa: BLE001 - timing never breaks the app
            log.warning("could not write request timings", exc_info=True)
        finally:
            _flushing = False

    threading.Thread(target=run, name="latency", daemon=True).start()


def reset() -> None:
    with _lock:
        _stats.clear()
