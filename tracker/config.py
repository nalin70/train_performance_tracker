"""Loads the tracked corridor (trains + key stations) from a JSON file."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path

# Timetables are in Indian time. Use this clock everywhere, never the machine's: the collector may
# run on a UTC server (GitHub Actions), 5.5 hours behind India.
IST = timezone(timedelta(hours=5, minutes=30))


def now_ist() -> datetime:
    """Current time in India, without tzinfo (matches the naive timetable datetimes)."""
    return datetime.now(IST).replace(tzinfo=None)


@dataclass(frozen=True)
class Station:
    code: str
    name: str
    sched: time          # scheduled arrival (departure for the origin), local time
    day: int = 0         # days after run_date, for runs that cross midnight

    def scheduled_on(self, run_date: date) -> datetime:
        return datetime.combine(run_date + timedelta(days=self.day), self.sched)


@dataclass(frozen=True)
class Train:
    train_no: str
    name: str
    stations: tuple[Station, ...]
    # Weekdays the train starts its journey (0 = Monday). Empty = daily.
    runs_on: tuple[int, ...] = field(default_factory=tuple)

    def runs_on_date(self, d: date) -> bool:
        return not self.runs_on or d.weekday() in self.runs_on

    @property
    def destination(self) -> Station:
        return self.stations[-1]


@dataclass(frozen=True)
class Config:
    corridor: str
    trains: tuple[Train, ...]
    on_time_minutes: int = 15
    min_runs_for_percentiles: int = 20

    def train(self, train_no: str) -> Train:
        for t in self.trains:
            if t.train_no == train_no:
                return t
        raise KeyError(f"train {train_no} is not in the config")


DAYS = {"mon": 0, "tue": 1, "wed": 2, "thu": 3, "fri": 4, "sat": 5, "sun": 6}


def _parse_station(raw: dict) -> Station:
    return Station(
        code=raw["code"].upper(),
        name=raw.get("name", raw["code"]),
        sched=time.fromisoformat(raw["sched"]),
        day=int(raw.get("day", 0)),
    )


def load_config(path: str | Path) -> Config:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    trains = []
    for t in data["trains"]:
        stations = tuple(_parse_station(s) for s in t["stations"])
        if len(stations) < 2:
            raise ValueError(f"train {t['train_no']} needs at least origin and destination")
        runs_on = tuple(sorted(DAYS[d.lower()[:3]] for d in t.get("runs_on", [])))
        trains.append(Train(str(t["train_no"]), t["name"], stations, runs_on))
    return Config(
        corridor=data.get("corridor", ""),
        trains=tuple(trains),
        on_time_minutes=int(data.get("on_time_minutes", 15)),
        min_runs_for_percentiles=int(data.get("min_runs_for_percentiles", 20)),
    )
