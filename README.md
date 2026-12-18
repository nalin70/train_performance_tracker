# Train Punctuality Tracker

A small, read-only site that shows how reliably a handful of trains run on time, based on
recorded running data. See [plan.md](plan.md) for the full plan.

Python 3.10+. The core is standard library only; the web server (`serve`) uses FastAPI + uvicorn
(`pip install -r requirements.txt`). Charts use Chart.js from a CDN.

```
[collect] -> MySQL -> [stats] -> static site (site/)
     |
 collector_runs (every attempt, success or failure)
```

## Quick start (demo data)

```sh
python -m tracker --db tracker_demo demo --days 120   # synthetic history, in its own database
python -m tracker build             # compute stats and write site/
# open site/index.html
```

Demo data is clearly marked with a banner on every page. Demo and real data never share a
database: the tracker refuses to add one to a database holding the other. Use a separate
database for demo data (`--db tracker_demo`, created first with `CREATE DATABASE`).

## Commands

| Command | What it does |
|---|---|
| `python -m tracker init` | Create the DB and load trains/stations from `trains.json` |
| `python -m tracker collect [--date YYYY-MM-DD] [--train NO] [--force]` | Collect finished runs from the live source (default: runs from the last 3 days that should have arrived, skipping ones already complete). Exits with an error until a live source exists. `--source demo` collects made-up data instead |
| `python -m tracker import-csv trips.csv` | Import hand-logged trips (see `tracker/sources/manual.py` for the format) |
| `python -m tracker check` | Daily "did it run?" check: exits 1 if a train has no successful collection in 26h or had failures |
| `python -m tracker build [--out site]` | Compute stats and write the static site, plus `stats.json` |

Global options: `--config trains.json`, `--db NAME` (MySQL database, default `MYSQL_DATABASE`), `-v`.

## Database (MySQL)

Set `MYSQL_HOST`, `MYSQL_PORT`, `MYSQL_USER`, `MYSQL_PASSWORD` and `MYSQL_DATABASE` in `.env`. Create the
database first (`CREATE DATABASE tracker CHARACTER SET utf8mb4;`); the tables are created on first run.

Tests that touch the database use `MYSQL_TEST_DATABASE` and **delete all its data**, so it must be a
separate database (e.g. `tracker_test`); they refuse to run if it equals `MYSQL_DATABASE`, and are
skipped when it is empty.

## Configuring the corridor

Edit `trains.json`. The trains in it are placeholders. For each train, list 3 to 5 key stations
with the scheduled time. Use `"day": 1` for stops after midnight, and `"runs_on"` for trains
that don't run every day.

## Data source (still to decide)

`collect` (which uses the live source by default) is intentionally not wired up yet: plan.md section 6 says to settle the
source first. To add one, subclass `tracker.sources.Source`, implement
`fetch(train, run_date) -> FetchResult`, set a generous `request_delay` if it calls a website,
and return the raw response in `FetchResult.raw` so it is cached under `data/raw/`.

## How the numbers are computed

- **On time** = within `on_time_minutes` (default 15). Cancellations at a station count as not on time.
- **Median / 90th percentile** use the nearest-rank method and stay hidden until a station
  has `min_runs_for_percentiles` (default 20) runs.
- **Gaps:** an expected run day with no observations shows as "no data (collector failed)"
  or "no data (not collected)". It is never counted in the percentages.
- Each train page shows how much data it's based on: N runs since a date, and how many days have no data.

## Hosting the server

`python -m tracker serve` listens on 127.0.0.1 only. To host it, use a machine with a persistent disk
(or MySQL, see above), put HTTPS in front (e.g. Caddy), and set:

| Variable | What it does |
|---|---|
| `RAILRADAR_API_KEY` | The API key. Set it on the host, never upload `.env` |
| `TRACKER_ALLOWED_HOSTS` | Your domain(s), comma-separated. Other `Host` headers get 400 |
| `TRACKER_ADMIN_TOKEN` | Required to listen beyond 127.0.0.1. Only requests with this token can track trains: run `localStorage.adminToken = '...'` once in your browser console |
| `TRACKER_IP_HOURLY_LIMIT` | Paid RailRadar calls per visitor IP per hour (default 30). Stored data stays free |
| `TRACKER_DAILY_LIMIT` | Paid RailRadar calls for the whole site per day (default 300) |
| `TRACKER_FORWARDED_IPS` | Proxy IPs whose `X-Forwarded-For` is trusted (default 127.0.0.1) |

```sh
TRACKER_ALLOWED_HOSTS=trains.example.com TRACKER_ADMIN_TOKEN=... python -m tracker serve --host 127.0.0.1
```

Run one uvicorn process: the limits are counted in memory. Back up the database daily.

## Scheduling

Once a live source exists, run once a day, a few hours after the latest train arrives.
For example, with cron:

```
30 9 * * *  cd /path/to/repo && python -m tracker collect && python -m tracker check && python -m tracker build
```

## Tests

```sh
python -m unittest discover -s tests -t .
```
