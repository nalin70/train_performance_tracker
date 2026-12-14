"""Data-source interface.

The real data source is still undecided (plan.md section 6), so the collector talks to
this interface only. To add a source (licensed feed, or a polite scraper for personal
use), subclass `Source` and register it in `tracker/sources/__init__.py`.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import date, datetime

from ..config import Train


@dataclass
class StationReading:
    station_code: str
    scheduled_arr: datetime | None
    actual_arr: datetime | None
    status: str  # ran / cancelled / partial / diverted / unknown


@dataclass
class FetchResult:
    readings: list[StationReading]
    raw: str | None = None  # raw response, kept on disk so we can re-parse later


class SourceError(Exception):
    """Raised when a source cannot give data for a run. The collector logs it as a failure."""


class Source(ABC):
    name: str = "base"
    # Seconds to wait between requests. Keep this generous for anything that hits a website.
    request_delay: float = 0.0

    @abstractmethod
    def fetch(self, train: Train, run_date: date) -> FetchResult:
        """Return readings for the train's key stations for the journey starting on run_date."""
