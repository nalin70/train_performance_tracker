"""Synthetic data so the pipeline and site can be built before a real source is chosen.

Repeatable: the same (train, date) always gives the same numbers. Never publish demo data
as real; the site shows a banner when any observation came from this source.
"""

from __future__ import annotations

import random
from datetime import date, timedelta

from ..config import Train
from .base import FetchResult, Source, SourceError, StationReading


class DemoSource(Source):
    name = "demo"

    def __init__(self, failure_rate: float = 0.03):
        self.failure_rate = failure_rate

    def fetch(self, train: Train, run_date: date) -> FetchResult:
        rng = random.Random(f"{train.train_no}:{run_date.isoformat()}")
        if rng.random() < self.failure_rate:
            raise SourceError("demo: simulated fetch failure")

        # Each train gets its own lateness, and winter fog months make it worse.
        base = random.Random(train.train_no).uniform(5, 45)
        if run_date.month in (12, 1):
            base *= 2.5
        elif run_date.month in (7, 8):
            base *= 1.4

        roll = rng.random()
        if roll < 0.02:
            return FetchResult([StationReading(s.code, s.scheduled_on(run_date), None, "cancelled")
                                for s in train.stations])
        terminated_after = len(train.stations)
        if roll < 0.04:
            terminated_after = rng.randint(1, len(train.stations) - 1)

        readings = []
        delay = max(0.0, rng.gauss(base * 0.2, base * 0.2))  # late start at origin
        for i, s in enumerate(train.stations):
            sched = s.scheduled_on(run_date)
            if i >= terminated_after:
                readings.append(StationReading(s.code, sched, None, "partial"))
                continue
            if i > 0:
                delay = max(-5.0, delay + rng.expovariate(1 / (base / len(train.stations))) - 3)
            readings.append(StationReading(s.code, sched, sched + timedelta(minutes=round(delay)), "ran"))
        return FetchResult(readings)
