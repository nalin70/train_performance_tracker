import sqlite3
import tempfile
import urllib.error
import unittest
from datetime import date, datetime, time, timedelta
from pathlib import Path

from tracker import collector, db, site, stats
from tracker.config import Config, Station, Train
from tracker.sources import FetchResult, Source, SourceError, StationReading
from tracker.sources.manual import ManualCSVSource

OVERNIGHT = Train("1", "Overnight", (
    Station("AAA", "Alpha", time(22, 0)),
    Station("BBB", "Bravo", time(1, 0), day=1),
    Station("CCC", "Charlie", time(6, 0), day=1),
))
CONFIG = Config("Test", (OVERNIGHT,), on_time_minutes=15, min_runs_for_percentiles=5)


class FixedSource(Source):
    """Source returning a fixed destination delay per date; raises for dates in `fail`."""
    name = "fixed"

    def __init__(self, delays: dict, fail=(), cancel=()):
        self.delays, self.fail, self.cancel = delays, set(fail), set(cancel)

    def fetch(self, train, run_date):
        if run_date in self.fail:
            raise SourceError("boom")
        out = []
        for s in train.stations:
            sched = s.scheduled_on(run_date)
            if run_date in self.cancel:
                out.append(StationReading(s.code, sched, None, "cancelled"))
            else:
                out.append(StationReading(s.code, sched, sched + timedelta(minutes=self.delays[run_date]), "ran"))
        return FetchResult(out)


def fresh_db():
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    db.init_db(conn)
    db.sync_trains(conn, [OVERNIGHT])
    return conn


class PercentileTests(unittest.TestCase):
    def test_nearest_rank(self):
        vals = list(range(1, 11))  # 1..10
        self.assertEqual(stats.percentile(vals, 90), 9)
        self.assertEqual(stats.percentile(vals, 50), 5)
        self.assertEqual(stats.percentile([7], 90), 7)
        self.assertIsNone(stats.percentile([], 90))

    def test_buckets(self):
        self.assertEqual(stats.bucket_of(-3, 15), "on_time")
        self.assertEqual(stats.bucket_of(15, 15), "on_time")
        self.assertEqual(stats.bucket_of(16, 15), "m15_60")
        self.assertEqual(stats.bucket_of(180, 15), "h1_3")
        self.assertEqual(stats.bucket_of(181, 15), "h3_plus")

    def test_fmt(self):
        self.assertEqual(stats.fmt_minutes(130), "2h 10m")
        self.assertEqual(stats.fmt_minutes(60), "1h")
        self.assertEqual(stats.fmt_minutes(-4), "4m early")


class CollectorTests(unittest.TestCase):
    def test_midnight_crossing_delay(self):
        conn = fresh_db()
        d = date(2026, 1, 10)
        collector.collect(conn, CONFIG, FixedSource({d: 30}), run_dates=[d], now=datetime(2026, 1, 12))
        rows = {r["station_code"]: r for r in conn.execute("SELECT * FROM observations")}
        self.assertEqual(rows["CCC"]["delay_minutes"], 30)
        self.assertEqual(rows["CCC"]["scheduled_arr"], "2026-01-11 06:00")
        self.assertEqual(rows["CCC"]["run_date"], "2026-01-10")

    def test_failures_logged_and_skips_complete(self):
        conn = fresh_db()
        d1, d2 = date(2026, 1, 10), date(2026, 1, 11)
        src = FixedSource({d1: 5}, fail=[d2])
        s = collector.collect(conn, CONFIG, src, run_dates=[d1, d2], now=datetime(2026, 1, 13))
        self.assertEqual((s.succeeded, s.failed), (1, 1))
        runs = conn.execute("SELECT success, error FROM collector_runs ORDER BY id").fetchall()
        self.assertEqual([bool(r["success"]) for r in runs], [True, False])
        self.assertIn("boom", runs[1]["error"])
        s2 = collector.collect(conn, CONFIG, src, run_dates=[d1], now=datetime(2026, 1, 13))
        self.assertEqual(s2.skipped, 1)

    def test_due_dates_wait_for_overnight_arrival(self):
        now = datetime(2026, 1, 12, 12, 0)
        due = collector.due_run_dates(OVERNIGHT, now, lookback_days=3)
        # Run starting Jan 11 arrives Jan 12 06:00 and needs 12h to settle, so it's not due yet.
        self.assertEqual(due, [date(2026, 1, 9), date(2026, 1, 10)])


class DemoSafetyTests(unittest.TestCase):
    def test_demo_and_real_data_never_mix(self):
        from tracker.sources import DemoSource
        d = date(2026, 1, 10)
        now = datetime(2026, 1, 13)

        conn = fresh_db()
        collector.collect(conn, CONFIG, DemoSource(failure_rate=0), run_dates=[d], now=now)
        with self.assertRaises(collector.MixedDataError):
            collector.collect(conn, CONFIG, FixedSource({d: 5}), run_dates=[d], now=now, force=True)

        conn = fresh_db()
        collector.collect(conn, CONFIG, FixedSource({d: 5}), run_dates=[d], now=now)
        with self.assertRaises(collector.MixedDataError):
            collector.collect(conn, CONFIG, DemoSource(failure_rate=0), run_dates=[d], now=now, force=True)
        self.assertEqual({r[0] for r in conn.execute("SELECT source FROM observations")}, {"fixed"})

    def test_collect_without_source_writes_nothing(self):
        import contextlib, io
        from tracker.cli import main
        # The CLI keeps its connection open until exit; on Windows that locks the file.
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            dbp = str(Path(tmp) / "t.db")
            with contextlib.redirect_stderr(io.StringIO()):
                code = main(["--db", dbp, "collect", "--raw-dir", str(Path(tmp) / "raw")])
            self.assertEqual(code, 2)
            conn = db.connect(dbp)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM observations").fetchone()[0], 0)
            conn.close()


class StatsTests(unittest.TestCase):
    def test_gaps_are_not_on_time(self):
        conn = fresh_db()
        start = date(2026, 1, 1)
        dates = [start + timedelta(days=i) for i in range(10)]
        delays = {d: 5 for d in dates}
        src = FixedSource(delays, fail=dates[:2], cancel=dates[2:3])
        collector.collect(conn, CONFIG, src, run_dates=dates, now=datetime(2026, 1, 20))
        t = stats.train_stats(conn, CONFIG, OVERNIGHT, today=date(2026, 1, 11))
        dest = t["destination_summary"]
        self.assertEqual(dest["runs"], 8)        # 7 ran + 1 cancelled; 2 failed days excluded
        self.assertEqual(dest["cancelled"], 1)
        self.assertEqual(dest["on_time_pct"], 87.5)
        self.assertEqual(t["coverage"]["no_data_failed"], 2)
        self.assertTrue(dest["enough_data"])
        self.assertEqual(t["headline"], "9 out of 10 days this train reaches Charlie within 5m of schedule.")

    def test_percentiles_hidden_below_min(self):
        conn = fresh_db()
        d = date(2026, 1, 1)
        collector.collect(conn, CONFIG, FixedSource({d: 40}), run_dates=[d], now=datetime(2026, 1, 5))
        t = stats.train_stats(conn, CONFIG, OVERNIGHT, today=date(2026, 1, 5))
        self.assertIsNone(t["destination_summary"]["p90"])
        self.assertIsNone(t["headline"])
        self.assertEqual(t["destination_summary"]["worst"], 40)


class ManualAndSiteTests(unittest.TestCase):
    def test_manual_csv_time_only_crosses_midnight(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "log.csv"
            p.write_text("train_no,run_date,station_code,actual_arr,status\n"
                         "1,2026-01-10,BBB,00:50,\n"     # 10 min early, next day
                         "1,2026-01-10,CCC,07:20,\n", encoding="utf-8")
            res = ManualCSVSource(p).fetch(OVERNIGHT, date(2026, 1, 10))
            by = {r.station_code: r for r in res.readings}
            self.assertEqual(collector.delay_minutes(by["BBB"]), -10)
            self.assertEqual(collector.delay_minutes(by["CCC"]), 80)

    def test_site_builds(self):
        conn = fresh_db()
        dates = [date(2026, 1, 1) + timedelta(days=i) for i in range(6)]
        collector.collect(conn, CONFIG, FixedSource({d: 20 * i for i, d in enumerate(dates)}),
                          run_dates=dates, now=datetime(2026, 1, 10))
        data = stats.compute_all(conn, CONFIG, today=date(2026, 1, 8))
        with tempfile.TemporaryDirectory() as tmp:
            out = site.build_site(data, tmp)
            html = (out / "train" / "1.html").read_text(encoding="utf-8")
            self.assertIn("9 out of 10 days", html)
            self.assertIn("Data from 6 runs since 2026-01-01", html)
            self.assertTrue((out / "index.html").exists())



class LiveSearchServerTests(unittest.TestCase):
    def test_live_endpoint_proxies_and_caches(self):
        import json, threading, urllib.request
        from http.server import ThreadingHTTPServer
        from tracker.railradar_api import Response
        from tracker.server import LiveCache, make_handler

        calls = []

        class FakeClient:
            def live(self, train, run_date):
                calls.append((train, run_date))
                if train == "404":
                    return Response(404, {}, '{"success":false,"error":{"code":"TRAIN_NOT_FOUND","message":"nope"}}')
                return Response(200, {"X-RateLimit-Remaining-Month": "42"},
                                '{"success":true,"data":{"trainNumber":"%s","route":[]}}' % train)

        with tempfile.TemporaryDirectory() as tmp:
            httpd = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(Path(tmp), FakeClient, LiveCache()))
            httpd.RequestHandlerClass.log_message = lambda *a: None
            threading.Thread(target=httpd.serve_forever, daemon=True).start()
            base = f"http://127.0.0.1:{httpd.server_address[1]}"
            get = lambda path: json.load(urllib.request.urlopen(base + path))
            try:
                first = get("/api/live?train=12919&date=2026-12-13")
                second = get("/api/live?train=12919&date=2026-12-13")
                self.assertTrue(first["ok"]) ; self.assertFalse(first["cached"])
                self.assertTrue(second["cached"])
                self.assertEqual(first["body"]["data"]["trainNumber"], "12919")
                self.assertEqual(first["quota"], {"X-RateLimit-Remaining-Month": "42"})
                self.assertEqual(len(calls), 1)                      # repeat came from cache
                miss = get("/api/live?train=404")
                self.assertEqual((miss["ok"], miss["error_code"]), (False, "TRAIN_NOT_FOUND"))
                with self.assertRaises(urllib.error.HTTPError):     # bad input never reaches the API
                    urllib.request.urlopen(base + "/api/live?train=12;rm")
                self.assertEqual(len(calls), 2)
                html = urllib.request.urlopen(base + "/search").read().decode()
                self.assertIn("Live train search", html)
            finally:
                httpd.shutdown()
                httpd.server_close()


if __name__ == "__main__":
    unittest.main()
