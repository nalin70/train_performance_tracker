"""SQLite storage. Schema follows plan.md section 5, plus a table for each train's key stations."""

from __future__ import annotations

import sqlite3
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS trains (
  train_no     TEXT PRIMARY KEY,
  name         TEXT,
  origin       TEXT,
  destination  TEXT
);

-- Ordered key stations per train (origin, 1-2 midway stops, destination).
CREATE TABLE IF NOT EXISTS train_stations (
  train_no      TEXT NOT NULL REFERENCES trains(train_no),
  seq           INTEGER NOT NULL,
  station_code  TEXT NOT NULL,
  station_name  TEXT,
  PRIMARY KEY (train_no, station_code)
);

CREATE TABLE IF NOT EXISTS observations (
  id              INTEGER PRIMARY KEY,
  train_no        TEXT NOT NULL,
  run_date        DATE NOT NULL,     -- the date the train started its journey
  station_code    TEXT NOT NULL,
  scheduled_arr   DATETIME,
  actual_arr      DATETIME,
  delay_minutes   INTEGER,
  status          TEXT NOT NULL,     -- ran / cancelled / partial / diverted / unknown
  fetched_at      DATETIME NOT NULL,
  source          TEXT,
  UNIQUE (train_no, run_date, station_code)
);

CREATE TABLE IF NOT EXISTS collector_runs (
  id          INTEGER PRIMARY KEY,
  ran_at      DATETIME NOT NULL,
  train_no    TEXT NOT NULL,
  run_date    DATE,                  -- which journey this attempt was for
  success     BOOLEAN NOT NULL,
  error       TEXT
);

-- Every successful RailRadar answer, stored so pages never spend a request twice.
-- Rows never expire; they are replaced only when the user asks for a refresh.
CREATE TABLE IF NOT EXISTS api_responses (
  kind        TEXT NOT NULL,      -- schedule | delay | between | live
  key         TEXT NOT NULL,      -- train no; "DURG>JBP"; "12853|2026-12-14" or "12853|current"
  fetched_at  DATETIME NOT NULL,  -- IST
  body        TEXT NOT NULL,      -- raw JSON as received
  PRIMARY KEY (kind, key)
);

CREATE INDEX IF NOT EXISTS idx_obs_train_date ON observations (train_no, run_date);
CREATE INDEX IF NOT EXISTS idx_runs_train ON collector_runs (train_no, ran_at);
"""

VALID_STATUSES = {"ran", "cancelled", "partial", "diverted", "unknown"}


def connect(path: str | Path) -> sqlite3.Connection:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init_db(conn: sqlite3.Connection) -> None:
    conn.executescript(SCHEMA)
    conn.commit()


def sync_trains(conn: sqlite3.Connection, trains: list) -> None:
    """Upsert trains and their key stations from config."""
    for t in trains:
        conn.execute(
            """INSERT INTO trains (train_no, name, origin, destination) VALUES (?, ?, ?, ?)
               ON CONFLICT(train_no) DO UPDATE SET
                 name = excluded.name, origin = excluded.origin, destination = excluded.destination""",
            (t.train_no, t.name, t.stations[0].code, t.stations[-1].code),
        )
        conn.execute("DELETE FROM train_stations WHERE train_no = ?", (t.train_no,))
        conn.executemany(
            "INSERT INTO train_stations (train_no, seq, station_code, station_name) VALUES (?, ?, ?, ?)",
            [(t.train_no, i, s.code, s.name) for i, s in enumerate(t.stations)],
        )
    conn.commit()
