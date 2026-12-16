"""Stats from plan.md section 3, computed per train and per key station.

Rules:
- Never only an average: every station gets a distribution (buckets) and percentiles.
- Days with no data are counted and shown as "no data", never treated as on time.
- Median / 90th percentile are hidden until a station has `min_runs_for_percentiles` runs.
- "% on time" counts cancellations at that station as not on time.
"""

from __future__ import annotations

import math
import sqlite3
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, timedelta

from .config import Config, Train, now_ist

BUCKETS = [
    ("on_time", "On time (≤15m)"),
    ("m15_60", "15m – 1h"),
    ("h1_3", "1h – 3h"),
    ("h3_plus", "3h+"),
    ("cancelled", "Cancelled"),
]


@dataclass
class Obs:
    run_date: date
    station_code: str
    delay: int | None
    status: str


def percentile(values: list[int], p: float) -> int | None:
    """Nearest-rank percentile: the value that p% of runs are at or under."""
    if not values:
        return None
    s = sorted(values)
    k = max(1, math.ceil(p / 100 * len(s)))
    return s[k - 1]


def bucket_of(delay: int, on_time_minutes: int) -> str:
    if delay <= on_time_minutes:
        return "on_time"
    if delay <= 60:
        return "m15_60"
    if delay <= 180:
        return "h1_3"
    return "h3_plus"


def fmt_minutes(m: int | None) -> str:
    if m is None:
        return "–"
    if m <= 0:
        return "on time" if m == 0 else f"{-m}m early"
    h, mm = divmod(m, 60)
    if h and mm:
        return f"{h}h {mm}m"
    return f"{h}h" if h else f"{mm}m"


def summarize(obs: list[Obs], config: Config) -> dict:
    """Distribution summary for one station over a set of runs."""
    delays = [o.delay for o in obs if o.delay is not None]
    cancelled = sum(1 for o in obs if o.delay is None and o.status in ("cancelled", "partial"))
    n = len(delays) + cancelled
    buckets = {key: 0 for key, _ in BUCKETS}
    for d in delays:
        buckets[bucket_of(d, config.on_time_minutes)] += 1
    buckets["cancelled"] = cancelled
    enough = len(delays) >= config.min_runs_for_percentiles
    return {
        "runs": n,
        "runs_with_times": len(delays),
        "cancelled": cancelled,
        "on_time_pct": round(100 * buckets["on_time"] / n, 1) if n else None,
        "enough_data": enough,
        "median": percentile(delays, 50) if enough else None,
        "p90": percentile(delays, 90) if enough else None,
        "worst": max(delays) if delays else None,
        "buckets": buckets,
    }


def load_obs(conn: sqlite3.Connection, train_no: str) -> list[Obs]:
    rows = conn.execute(
        "SELECT run_date, station_code, delay_minutes, status FROM observations WHERE train_no = ?",
        (train_no,),
    ).fetchall()
    return [Obs(date.fromisoformat(r["run_date"]), r["station_code"], r["delay_minutes"], r["status"])
            for r in rows]


def day_status(day_obs: list[Obs]) -> str:
    statuses = {o.status for o in day_obs}
    if statuses == {"cancelled"}:
        return "cancelled"
    if statuses & {"cancelled", "partial"}:
        return "partial"
    if "diverted" in statuses:
        return "diverted"
    if statuses == {"unknown"}:
        return "unknown"
    return "ran"


def coverage(conn: sqlite3.Connection, train: Train, obs_by_day: dict[date, list[Obs]],
             today: date) -> dict:
    """Which expected run days have data, and which are gaps (and why)."""
    first = conn.execute(
        "SELECT MIN(run_date) FROM collector_runs WHERE train_no = ? AND run_date IS NOT NULL",
        (train.train_no,),
    ).fetchone()[0]
    first_obs = min(obs_by_day) if obs_by_day else None
    candidates = [d for d in (first and date.fromisoformat(first), first_obs) if d]
    if not candidates:
        return {"since": None, "until": None, "expected_days": 0, "days_with_data": 0,
                "no_data_failed": 0, "no_data_missing": 0, "days": {}}
    start = min(candidates)
    end = max([today] + list(obs_by_day))
    failed_days = {
        date.fromisoformat(r[0]) for r in conn.execute(
            """SELECT run_date FROM collector_runs WHERE train_no = ? AND run_date IS NOT NULL
               GROUP BY run_date HAVING MAX(success) = 0""",
            (train.train_no,),
        )
    }
    days: dict[str, str] = {}
    d = start
    while d <= end:
        if d in obs_by_day:
            days[d.isoformat()] = day_status(obs_by_day[d])
        elif train.runs_on_date(d) and d < today:
            days[d.isoformat()] = "no_data_failed" if d in failed_days else "no_data_missing"
        d += timedelta(days=1)
    counts = defaultdict(int)
    for v in days.values():
        counts[v] += 1
    return {
        "since": start.isoformat(),
        "until": max(obs_by_day).isoformat() if obs_by_day else None,
        "expected_days": len(days),
        "days_with_data": len(obs_by_day),
        "no_data_failed": counts["no_data_failed"],
        "no_data_missing": counts["no_data_missing"],
        "day_status_counts": dict(counts),
        "days": days,
    }


def train_stats(conn: sqlite3.Connection, config: Config, train: Train, today: date) -> dict:
    obs = load_obs(conn, train.train_no)
    by_station: dict[str, list[Obs]] = defaultdict(list)
    by_day: dict[date, list[Obs]] = defaultdict(list)
    for o in obs:
        by_station[o.station_code].append(o)
        by_day[o.run_date].append(o)

    dest = train.destination
    dest_obs = by_station.get(dest.code, [])

    stations = [
        {"code": s.code, "name": s.name, "sched": s.sched.strftime("%H:%M"), "day": s.day,
         **summarize(by_station.get(s.code, []), config)}
        for s in train.stations
    ]

    # Monthly / seasonal breakdown at the destination.
    by_month: dict[str, list[Obs]] = defaultdict(list)
    for o in dest_obs:
        by_month[o.run_date.strftime("%Y-%m")].append(o)
    monthly = [{"month": m, **summarize(v, config)} for m, v in sorted(by_month.items())]

    weekday = summarize([o for o in dest_obs if o.run_date.weekday() < 5], config)
    weekend = summarize([o for o in dest_obs if o.run_date.weekday() >= 5], config)

    def window(days: int, offset: int = 0) -> dict:
        hi = today - timedelta(days=offset)
        lo = hi - timedelta(days=days)
        return summarize([o for o in dest_obs if lo <= o.run_date < hi], config)

    trend = {
        "last_30": window(30), "prev_30": window(30, 30),
        "last_90": window(90), "prev_90": window(90, 90),
    }

    # Daily destination delay series for the trend chart (None = no data / cancelled).
    cov = coverage(conn, train, by_day, today)
    dest_by_day = {o.run_date.isoformat(): o.delay for o in dest_obs}
    series = [
        {"date": d, "delay": dest_by_day.get(d), "status": st}
        for d, st in sorted(cov["days"].items())
    ][-90:]

    dest_summary = next(s for s in stations if s["code"] == dest.code)
    headline = None
    if dest_summary["enough_data"]:
        headline = (f"9 out of 10 days this train reaches {dest.name} within "
                    f"{fmt_minutes(dest_summary['p90'])} of schedule.")
        if dest_summary["p90"] is not None and dest_summary["p90"] <= 0:
            headline = f"9 out of 10 days this train reaches {dest.name} on time or early."

    sources = sorted({r[0] for r in conn.execute(
        "SELECT DISTINCT source FROM observations WHERE train_no = ?", (train.train_no,))})

    return {
        "train_no": train.train_no,
        "name": train.name,
        "origin": train.stations[0].name,
        "destination": dest.name,
        "headline": headline,
        "destination_summary": dest_summary,
        "stations": stations,
        "monthly": monthly,
        "weekday": weekday,
        "weekend": weekend,
        "trend": trend,
        "series": series,
        "coverage": {k: v for k, v in cov.items() if k != "days"},
        "sources": sources,
    }


def compute_all(conn: sqlite3.Connection, config: Config, today: date | None = None) -> dict:
    today = today or now_ist().date()
    trains = [train_stats(conn, config, t, today) for t in config.trains]
    # Rank by on-time % at destination; trains without data go last.
    trains.sort(key=lambda t: (t["destination_summary"]["on_time_pct"] is None,
                               -(t["destination_summary"]["on_time_pct"] or 0)))
    return {
        "corridor": config.corridor,
        "generated_on": today.isoformat(),
        "on_time_minutes": config.on_time_minutes,
        "min_runs_for_percentiles": config.min_runs_for_percentiles,
        "trains": trains,
    }
