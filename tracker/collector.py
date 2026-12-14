"""Collector: asks a source for scheduled vs. actual times and records every attempt.

Every attempt goes into collector_runs, success or not, so a day the collector failed
shows as "no data" and never as "on time".
"""

from __future__ import annotations

import logging
import sqlite3
import time as _time
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path

from .config import Config, Train
from .sources import Source, SourceError, StationReading

log = logging.getLogger(__name__)

# Wait this long after a train's scheduled arrival at its destination before collecting,
# so late runs have finished.
SETTLE_HOURS = 12


@dataclass
class CollectSummary:
    attempted: int = 0
    succeeded: int = 0
    skipped: int = 0
    failed: int = 0


class MixedDataError(Exception):
    """Raised when demo data and real data would end up in the same database."""


def check_no_mixing(conn: sqlite3.Connection, source: Source) -> None:
    """Demo and real observations must never share a database: stats would blend them."""
    sources = {r[0] for r in conn.execute("SELECT DISTINCT source FROM observations")}
    if source.name == "demo" and sources - {"demo"}:
        raise MixedDataError(
            "This database already has real data; refusing to add demo data to it. "
            "Use a separate --db for demo data.")
    if source.name != "demo" and "demo" in sources:
        raise MixedDataError(
            "This database contains demo data; refusing to add real data to it. "
            "Delete the database (or use a different --db) before collecting real data.")


def delay_minutes(reading: StationReading) -> int | None:
    if reading.scheduled_arr is None or reading.actual_arr is None:
        return None
    return round((reading.actual_arr - reading.scheduled_arr).total_seconds() / 60)


def is_complete(conn: sqlite3.Connection, train: Train, run_date: date) -> bool:
    """True if every key station already has a final reading for this run."""
    n = conn.execute(
        "SELECT COUNT(*) FROM observations WHERE train_no = ? AND run_date = ? AND status != 'unknown'",
        (train.train_no, run_date.isoformat()),
    ).fetchone()[0]
    return n >= len(train.stations)


def due_run_dates(train: Train, now: datetime, lookback_days: int) -> list[date]:
    """Journey start dates in the lookback window whose run should have finished by now."""
    out = []
    for back in range(lookback_days, -1, -1):
        d = now.date() - timedelta(days=back)
        if not train.runs_on_date(d):
            continue
        if train.destination.scheduled_on(d) + timedelta(hours=SETTLE_HOURS) <= now:
            out.append(d)
    return out


def store_readings(conn: sqlite3.Connection, train: Train, run_date: date,
                   readings: list[StationReading], source_name: str, fetched_at: datetime) -> None:
    known = {s.code for s in train.stations}
    for r in readings:
        if r.station_code not in known:
            continue  # only key stations are tracked
        conn.execute(
            """INSERT INTO observations
                 (train_no, run_date, station_code, scheduled_arr, actual_arr, delay_minutes,
                  status, fetched_at, source)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(train_no, run_date, station_code) DO UPDATE SET
                 scheduled_arr = excluded.scheduled_arr, actual_arr = excluded.actual_arr,
                 delay_minutes = excluded.delay_minutes, status = excluded.status,
                 fetched_at = excluded.fetched_at, source = excluded.source""",
            (
                train.train_no, run_date.isoformat(), r.station_code,
                _iso(r.scheduled_arr), _iso(r.actual_arr), delay_minutes(r),
                r.status, _iso(fetched_at), source_name,
            ),
        )


def log_run(conn: sqlite3.Connection, train_no: str, run_date: date | None,
            success: bool, error: str | None, ran_at: datetime) -> None:
    conn.execute(
        "INSERT INTO collector_runs (ran_at, train_no, run_date, success, error) VALUES (?, ?, ?, ?, ?)",
        (_iso(ran_at), train_no, run_date.isoformat() if run_date else None, success, error),
    )


def collect(conn: sqlite3.Connection, config: Config, source: Source, *,
            run_dates: list[date] | None = None, train_nos: list[str] | None = None,
            now: datetime | None = None, lookback_days: int = 3, force: bool = False,
            raw_dir: Path | None = None) -> CollectSummary:
    check_no_mixing(conn, source)
    now = now or datetime.now()
    summary = CollectSummary()
    trains =[config.train(n) for n in train_nos] if train_nos else list(config.trains)
    first_request = True

    for train in trains:
        dates = run_dates if run_dates is not None else due_run_dates(train, now, lookback_days)
        for run_date in dates:
            if not force and is_complete(conn, train, run_date):
                summary.skipped += 1
                continue
            if not first_request and source.request_delay:
                _time.sleep(source.request_delay)
            first_request = False
            summary.attempted += 1
            try:
                result = source.fetch(train, run_date)
                if not result.readings:
                    raise SourceError("source returned no readings")
                if raw_dir is not None and result.raw is not None:
                    _save_raw(raw_dir, source.name, train.train_no, run_date, result.raw)
                store_readings(conn, train, run_date, result.readings, source.name, now)
                log_run(conn, train.train_no, run_date, True, None, now)
                summary.succeeded += 1
            except Exception as exc:  # any failure is logged, never silently dropped
                log.warning("collect %s %s failed: %s", train.train_no, run_date, exc)
                log_run(conn, train.train_no, run_date, False, f"{type(exc).__name__}: {exc}", now)
                summary.failed += 1
            conn.commit()
    return summary


def health_check(conn: sqlite3.Connection, config: Config, now: datetime | None = None,
                 max_age_hours: int = 26) -> list[str]:
    """The daily "did it run?" check. Returns a list of problems (empty = healthy)."""
    now = now or datetime.now()
    cutoff = _iso(now - timedelta(hours=max_age_hours))
    problems = []
    for t in config.trains:
        row = conn.execute(
            "SELECT MAX(ran_at) AS last_ok FROM collector_runs WHERE train_no = ? AND success",
            (t.train_no,),
        ).fetchone()
        if row["last_ok"] is None:
            problems.append(f"{t.train_no}: collector has never succeeded")
        elif row["last_ok"] < cutoff:
            problems.append(f"{t.train_no}: last successful collection was {row['last_ok']}")
        recent_fail = conn.execute(
            "SELECT COUNT(*) FROM collector_runs WHERE train_no = ? AND NOT success AND ran_at >= ?",
            (t.train_no, cutoff),
        ).fetchone()[0]
        if recent_fail:
            problems.append(f"{t.train_no}: {recent_fail} failed attempt(s) in the last {max_age_hours}h")
    return problems


def _save_raw(raw_dir: Path, source: str, train_no: str, run_date: date, raw: str) -> None:
    path = raw_dir / source / train_no / f"{run_date.isoformat()}.txt"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(raw, encoding="utf-8")


def _iso(dt: datetime | None) -> str | None:
    return dt.isoformat(sep=" ", timespec="minutes") if dt else None
