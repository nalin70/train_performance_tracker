"""Crowdsourced / hand-logged trips from a CSV file (plan.md section 6, option 3).

CSV columns (header required):
    train_no,run_date,station_code,actual_arr,status
- run_date: YYYY-MM-DD, the day the train started its journey
- actual_arr: "YYYY-MM-DD HH:MM" or "HH:MM" (HH:MM uses the station's scheduled day)
- status: optional, defaults to "ran" (or "cancelled" when actual_arr is empty)
Scheduled times come from the config, so riders only record what they saw.
"""

from __future__ import annotations

import csv
from collections import defaultdict
from datetime import date, datetime, time, timedelta
from pathlib import Path

from ..config import Train
from ..db import VALID_STATUSES
from .base import FetchResult, Source, SourceError, StationReading


class ManualCSVSource(Source):
    name = "manual"

    def __init__(self, csv_path: str | Path):
        self.rows: dict[tuple[str, str], list[dict]] = defaultdict(list)
        with open(csv_path, newline="", encoding="utf-8") as f:
            for row in csv.DictReader(f):
                self.rows[(row["train_no"].strip(), row["run_date"].strip())].append(row)

    def run_keys(self) -> list[tuple[str, date]]:
        return sorted((t, date.fromisoformat(d)) for t, d in self.rows)

    def fetch(self, train: Train, run_date: date) -> FetchResult:
        rows = self.rows.get((train.train_no, run_date.isoformat()))
        if not rows:
            raise SourceError(f"manual: no logged trip for {train.train_no} on {run_date}")
        stations = {s.code: s for s in train.stations}
        readings = []
        for row in rows:
            code = row["station_code"].strip().upper()
            if code not in stations:
                raise SourceError(f"manual: {code} is not a key station of {train.train_no}")
            st = stations[code]
            sched = st.scheduled_on(run_date)
            raw_actual = (row.get("actual_arr") or "").strip()
            status = (row.get("status") or "").strip().lower() or ("ran" if raw_actual else "cancelled")
            if status not in VALID_STATUSES:
                raise SourceError(f"manual: bad status {status!r}")
            actual = _parse_actual(raw_actual, sched) if raw_actual else None
            readings.append(StationReading(code, sched, actual, status))
        return FetchResult(readings)


def _parse_actual(value: str, sched: datetime) -> datetime:
    if len(value) <= 5:
        t = time.fromisoformat(value)
        actual = datetime.combine(sched.date(), t)
        # A time-only entry that looks >12h early most likely crossed midnight.
        if actual - sched < timedelta(hours=-12):
            actual += timedelta(days=1)
        return actual
    return datetime.fromisoformat(value)
