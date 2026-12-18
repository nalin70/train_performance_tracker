"""Command line: python -m tracker <command>."""

from __future__ import annotations

import argparse
import logging
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

from . import collector, db, site, stats
from .config import load_config, now_ist
from .sources import DemoSource, ManualCSVSource


def _open(args):
    config = load_config(args.config)
    conn = db.connect(args.db)
    db.init_db(conn)
    db.sync_trains(conn, list(config.trains))
    return config, conn


def cmd_init(args):
    config, _ = _open(args)
    print(f"Database ready ({args.db or 'MYSQL_DATABASE'}) with {len(config.trains)} train(s).")


def cmd_collect(args):
    config, conn = _open(args)
    if args.source == "demo":
        source = DemoSource()
        print("WARNING: collecting DEMO (made-up) data, not real train performance.", file=sys.stderr)
    else:
        print("No live data source is configured yet, so nothing was collected. "
              "See tracker/sources/base.py to add one. For hand-logged trips use the "
              "import-csv command; for fake test data pass --source demo.", file=sys.stderr)
        return 2
    run_dates = [date.fromisoformat(d) for d in args.date] if args.date else None
    s = collector.collect(conn, config, source, run_dates=run_dates, train_nos=args.train or None,
                          force=args.force, lookback_days=args.lookback, raw_dir=Path(args.raw_dir))
    print(f"attempted={s.attempted} ok={s.succeeded} failed={s.failed} skipped(already complete)={s.skipped}")
    return 1 if s.failed and not s.succeeded else 0


def cmd_import_csv(args):
    config, conn = _open(args)
    source = ManualCSVSource(args.csv)
    known = {t.train_no for t in config.trains}
    total = collector.CollectSummary()
    for train_no, run_date in source.run_keys():
        if train_no not in known:
            print(f"skipping {train_no}: not in config", file=sys.stderr)
            continue
        s = collector.collect(conn, config, source, run_dates=[run_date], train_nos=[train_no], force=True)
        total.succeeded += s.succeeded
        total.failed += s.failed
    print(f"imported runs ok={total.succeeded} failed={total.failed}")
    return 1 if total.failed else 0


def cmd_demo(args):
    """Fill the database with N days of synthetic history to try the site out."""
    config, conn = _open(args)
    source = DemoSource()
    today = now_ist().date()
    for back in range(args.days, 0, -1):
        d = today - timedelta(days=back)
        # Pretend the collector ran the morning after each journey.
        now = datetime.combine(d + timedelta(days=2), datetime.min.time())
        dates = [d]
        for t in config.trains:
            if t.runs_on_date(d):
                collector.collect(conn, config, source, run_dates=dates, train_nos=[t.train_no], now=now)
    print(f"Generated {args.days} days of DEMO data in {args.db or 'MYSQL_DATABASE'}. Do not publish it as real.")


def cmd_check(args):
    config, conn = _open(args)
    problems = collector.health_check(conn, config, max_age_hours=args.max_age_hours)
    if problems:
        print("Collector health check FAILED:")
        for p in problems:
            print(f"  - {p}")
        return 1
    print("Collector health check OK.")
    return 0


def cmd_probe(args):
    from .probe import run_probe
    from .railradar_api import RailRadarError
    try:
        return run_probe(args.train_no, date.fromisoformat(args.date) if args.date else None,
                         Path(args.out), args.schedule)
    except RailRadarError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2


def cmd_serve(args):
    from .server import serve
    def rebuild():
        config, conn = _open(args)  # re-reads trains.json, so newly tracked trains appear
        site.build_site(stats.compute_all(conn, config), args.out)
        conn.close()

    def profile_data(train_no):
        """Measured stats for a tracked train: ((train stats, all stats), key station codes)."""
        config, conn = _open(args)
        try:
            train = next((t for t in config.trains if t.train_no == train_no), None)
            if train is None:
                return None, set()
            data = stats.compute_all(conn, config)
            t = next(x for x in data["trains"] if x["train_no"] == train_no)
            return (t, data), {s.code for s in train.stations}
        finally:
            conn.close()

    def home_data():
        config, conn = _open(args)
        try:
            return stats.compute_all(conn, config)
        finally:
            conn.close()

    rebuild()
    serve(args.out, args.host, args.port, config_path=args.config, database=args.db,
          on_tracked=rebuild, profile_data=profile_data, home_data=home_data)


def cmd_build(args):
    config, conn = _open(args)
    data = stats.compute_all(conn, config)
    out = site.build_site(data, args.out)
    print(f"Site written to {out.resolve()} ({len(data['trains'])} train page(s)).")


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="tracker", description="Train punctuality tracker")
    p.add_argument("--config", default="trains.json")
    p.add_argument("--db", default=None, help="MySQL database name (default: MYSQL_DATABASE from .env)")
    p.add_argument("-v", "--verbose", action="store_true")
    sub = p.add_subparsers(dest="cmd", required=True)

    sub.add_parser("init", help="create the database and load trains from config").set_defaults(func=cmd_init)

    c = sub.add_parser("collect", help="collect finished runs from a source")
    c.add_argument("--source", default="live", choices=["live", "demo"],
                   help="where to get data (default: live). 'demo' writes made-up data")
    c.add_argument("--date", action="append", help="run date YYYY-MM-DD (repeatable); default: due runs")
    c.add_argument("--train", action="append", help="train number (repeatable); default: all")
    c.add_argument("--lookback", type=int, default=3, help="days back to look for missing runs")
    c.add_argument("--force", action="store_true", help="re-fetch runs that are already complete")
    c.add_argument("--raw-dir", default="data/raw")
    c.set_defaults(func=cmd_collect)

    i = sub.add_parser("import-csv", help="import hand-logged trips from a CSV")
    i.add_argument("csv")
    i.set_defaults(func=cmd_import_csv)

    d = sub.add_parser("demo", help="generate synthetic history for trying out the site")
    d.add_argument("--days", type=int, default=120)
    d.set_defaults(func=cmd_demo)

    k = sub.add_parser("check", help='daily "did it run?" check; exits 1 on problems')
    k.add_argument("--max-age-hours", type=int, default=26)
    k.set_defaults(func=cmd_check)

    pr = sub.add_parser("probe", help="fetch one RailRadar response, save it raw and describe it (no DB)")
    pr.add_argument("train_no")
    pr.add_argument("--date", help="journey start date YYYY-MM-DD (default: yesterday, IST)")
    pr.add_argument("--schedule", action="store_true", help="also fetch the timetable (one more request)")
    pr.add_argument("--out", default="data/probe")
    pr.set_defaults(func=cmd_probe)

    sv = sub.add_parser("serve", help="build the site and serve it, with live train search")
    sv.add_argument("--host", default="127.0.0.1",
                    help="127.0.0.1 = this machine only; 0.0.0.0 to host it (needs TRACKER_ADMIN_TOKEN)")
    sv.add_argument("--port", type=int, default=8000)
    sv.add_argument("--out", default="site")
    sv.set_defaults(func=cmd_serve)

    b = sub.add_parser("build", help="compute stats and write the static site")
    b.add_argument("--out", default="site")
    b.set_defaults(func=cmd_build)

    args = p.parse_args(argv)
    logging.basicConfig(level=logging.INFO if args.verbose else logging.WARNING, format="%(levelname)s %(message)s")
    try:
        return args.func(args) or 0
    except collector.MixedDataError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
