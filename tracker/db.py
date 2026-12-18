"""MySQL storage (PyMySQL). Schema follows plan.md section 5, plus a table for each train's key stations.

Connection settings come from MYSQL_HOST, MYSQL_PORT, MYSQL_USER, MYSQL_PASSWORD and MYSQL_DATABASE in
the environment or `.env`. SQL uses %s placeholders; a literal % must be written %%.
"""

from __future__ import annotations

from .railradar_api import env_value

# Dates stay ISO strings so the code compares and parses them as text; utf8mb4_bin keeps comparisons
# case-sensitive. KEY is a reserved word, hence `key`.
SCHEMA = """
CREATE TABLE IF NOT EXISTS trains (
  train_no     VARCHAR(20) PRIMARY KEY,
  name         VARCHAR(255),
  origin       VARCHAR(20),
  destination  VARCHAR(20)
) DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;

CREATE TABLE IF NOT EXISTS train_stations (
  train_no      VARCHAR(20) NOT NULL,
  seq           INT NOT NULL,
  station_code  VARCHAR(20) NOT NULL,
  station_name  VARCHAR(255),
  PRIMARY KEY (train_no, station_code),
  FOREIGN KEY (train_no) REFERENCES trains(train_no)
) DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;

CREATE TABLE IF NOT EXISTS observations (
  id              INT AUTO_INCREMENT PRIMARY KEY,
  train_no        VARCHAR(20) NOT NULL,
  run_date        CHAR(10) NOT NULL,
  station_code    VARCHAR(20) NOT NULL,
  scheduled_arr   VARCHAR(32),
  actual_arr      VARCHAR(32),
  delay_minutes   INT,
  status          VARCHAR(16) NOT NULL,
  fetched_at      VARCHAR(32) NOT NULL,
  source          VARCHAR(32),
  UNIQUE (train_no, run_date, station_code),
  INDEX idx_obs_train_date (train_no, run_date)
) DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;

CREATE TABLE IF NOT EXISTS collector_runs (
  id          INT AUTO_INCREMENT PRIMARY KEY,
  ran_at      VARCHAR(32) NOT NULL,
  train_no    VARCHAR(20) NOT NULL,
  run_date    CHAR(10),
  success     BOOLEAN NOT NULL,
  error       TEXT,
  INDEX idx_runs_train (train_no, ran_at)
) DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;

CREATE TABLE IF NOT EXISTS api_responses (
  kind        VARCHAR(20) NOT NULL,
  `key`       VARCHAR(191) NOT NULL,
  fetched_at  VARCHAR(32) NOT NULL,
  body        LONGTEXT NOT NULL,     -- the station list alone is ~330 KB
  PRIMARY KEY (kind, `key`)
) DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;
"""

VALID_STATUSES = {"ran", "cancelled", "partial", "diverted", "unknown"}


class _Row(tuple):
    """A row readable by position (row[0]) and by column name (row["name"])."""
    def __new__(cls, values, names):
        row = super().__new__(cls, values)
        row._names = names
        return row

    def __getitem__(self, k):
        return super().__getitem__(self._names[k] if isinstance(k, str) else k)

    def keys(self):
        return list(self._names)


class _Cursor:
    def __init__(self, cur):
        self._cur = cur
        self._names = {d[0]: i for i, d in enumerate(cur.description or ())}

    def _wrap(self, row):
        return None if row is None else _Row(row, self._names)

    def fetchone(self):
        return self._wrap(self._cur.fetchone())

    def fetchall(self):
        return [self._wrap(r) for r in self._cur.fetchall()]

    def __iter__(self):
        return iter(self.fetchall())


class Connection:
    """PyMySQL with the small API the rest of the code uses: execute() returns a cursor whose rows
    read by position or column name, and `with conn:` commits (or rolls back) and closes."""

    def __init__(self, raw):
        self._raw = raw

    def execute(self, sql: str, params=()):
        cur = self._raw.cursor()
        cur.execute(sql, tuple(params))
        return _Cursor(cur)

    def executemany(self, sql: str, rows):
        cur = self._raw.cursor()
        cur.executemany(sql, [tuple(r) for r in rows])
        return _Cursor(cur)

    def executescript(self, script: str):
        for stmt in script.split(";"):
            if stmt.strip():
                self._raw.cursor().execute(stmt)

    def commit(self):
        self._raw.commit()

    def rollback(self):
        self._raw.rollback()

    def close(self):
        self._raw.close()

    def __enter__(self):
        return self

    def __exit__(self, exc_type, *_):
        (self.rollback if exc_type else self.commit)()
        self.close()


def connect(database: str | None = None) -> Connection:
    """Open the MySQL database `database` (default MYSQL_DATABASE)."""
    import pymysql

    settings = {k: env_value(f"MYSQL_{k.upper()}") for k in ("host", "port", "user", "password", "database")}
    database = database or settings["database"]
    missing = [f"MYSQL_{k.upper()}" for k in ("host", "user") if not settings[k]] + ([] if database else ["MYSQL_DATABASE"])
    if missing:
        raise SystemExit(f"Set {', '.join(missing)} in .env or the environment.")
    return Connection(pymysql.connect(
        host=settings["host"], port=int(settings["port"] or 3306), user=settings["user"],
        password=settings["password"], database=database, charset="utf8mb4"))


def init_db(conn: Connection) -> None:
    conn.executescript(SCHEMA)
    conn.commit()


def sync_trains(conn: Connection, trains: list) -> None:
    """Upsert trains and their key stations from config."""
    for t in trains:
        conn.execute(
            """INSERT INTO trains (train_no, name, origin, destination) VALUES (%s, %s, %s, %s)
               ON DUPLICATE KEY UPDATE
                 name = VALUES(name), origin = VALUES(origin), destination = VALUES(destination)""",
            (t.train_no, t.name, t.stations[0].code, t.stations[-1].code),
        )
        conn.execute("DELETE FROM train_stations WHERE train_no = %s", (t.train_no,))
        conn.executemany(
            "INSERT INTO train_stations (train_no, seq, station_code, station_name) VALUES (%s, %s, %s, %s)",
            [(t.train_no, i, s.code, s.name) for i, s in enumerate(t.stations)],
        )
    conn.commit()
