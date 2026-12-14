# Train Punctuality Tracker

A small, read-only site that shows how reliably a handful of trains run on time, based on
recorded running data. See [plan.md](plan.md) for the full plan.

Plain Python 3.10+ (standard library only). Charts use Chart.js from a CDN.

```
[collect] -> SQLite (data/tracker.db) -> [stats] -> static site (site/)
     |
 collector_runs (every attempt, success or failure)
```

## Quick start (demo data)

```sh
python -m tracker demo --days 120   # fill the DB with synthetic history
python -m tracker build             # compute stats and write site/
# open site/index.html
```

Demo data is clearly marked with a banner on every page. Demo and real data never share a
database: the tracker refuses to add one to a database holding the other. Delete `data/`
before you start collecting real data.

## Commands

| Command | What it does |
|---|---|
| `python -m tracker init` | Create the DB and load trains/stations from `trains.json` |
| `python -m tracker collect [--date YYYY-MM-DD] [--train NO] [--force]` | Collect finished runs from the live source (default: runs from the last 3 days that should have arrived, skipping ones already complete). Exits with an error until a live source exists. `--source demo` collects made-up data instead |
| `python -m tracker import-csv trips.csv` | Import hand-logged trips (see `tracker/sources/manual.py` for the format) |
| `python -m tracker check` | Daily "did it run?" check: exits 1 if a train has no successful collection in 26h or had failures |
| `python -m tracker build [--out site]` | Compute stats and write the static site, plus `stats.json` |

Global options: `--config trains.json`, `--db data/tracker.db`, `-v`.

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
