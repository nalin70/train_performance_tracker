import tempfile
import urllib.error
import unittest
from datetime import date, datetime, time, timedelta
from pathlib import Path

from tracker import collector, db, site, stats
from tracker.config import Config, Station, Train
from tracker.sources import FetchResult, Source, SourceError, StationReading
from tracker.sources.manual import ManualCSVSource
from tracker.railradar_api import env_value

# Tests that touch the database use MYSQL_TEST_DATABASE and wipe its tables, so it must never be
# the real MYSQL_DATABASE. Without it, those tests are skipped.
TEST_DB = env_value("MYSQL_TEST_DATABASE")
needs_db = unittest.skipUnless(TEST_DB, "set MYSQL_TEST_DATABASE in .env to run database tests")
_test_conns = []


def setUpModule():
    if not TEST_DB:
        return
    if TEST_DB == env_value("MYSQL_DATABASE"):
        raise RuntimeError("MYSQL_TEST_DATABASE must differ from MYSQL_DATABASE: tests delete its data.")
    conn = db.connect(TEST_DB)  # drop once per run so schema changes apply; nothing else is connected yet
    for table in ("train_stations", "observations", "collector_runs", "api_responses", "trains"):
        conn.execute(f"DROP TABLE IF EXISTS {table}")
    db.init_db(conn)
    conn.close()


def reset_test_db() -> str:
    """Empty every table of the test database. DELETE, not DROP: a stray open connection can't block it."""
    while _test_conns:
        _test_conns.pop().close()
    conn = db.connect(TEST_DB)
    for table in ("train_stations", "observations", "collector_runs", "api_responses", "trains"):
        conn.execute(f"DELETE FROM {table}")
    conn.commit()
    conn.close()
    return TEST_DB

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
    conn = db.connect(reset_test_db())
    _test_conns.append(conn)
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
    @needs_db
    def test_midnight_crossing_delay(self):
        conn = fresh_db()
        d = date(2026, 1, 10)
        collector.collect(conn, CONFIG, FixedSource({d: 30}), run_dates=[d], now=datetime(2026, 1, 12))
        rows = {r["station_code"]: r for r in conn.execute("SELECT * FROM observations")}
        self.assertEqual(rows["CCC"]["delay_minutes"], 30)
        self.assertEqual(rows["CCC"]["scheduled_arr"], "2026-01-11 06:00")
        self.assertEqual(rows["CCC"]["run_date"], "2026-01-10")

    @needs_db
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
    @needs_db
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

    @needs_db
    def test_collect_without_source_writes_nothing(self):
        import contextlib, io
        from tracker.cli import main
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            dbname = reset_test_db()
            with contextlib.redirect_stderr(io.StringIO()):
                code = main(["--db", dbname, "collect", "--raw-dir", str(Path(tmp) / "raw")])
            self.assertEqual(code, 2)
            conn = db.connect(dbname)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM observations").fetchone()[0], 0)
            conn.close()


class StatsTests(unittest.TestCase):
    @needs_db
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

    @needs_db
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

    @needs_db
    def test_site_builds(self):
        conn = fresh_db()
        dates = [date(2026, 1, 1) + timedelta(days=i) for i in range(6)]
        collector.collect(conn, CONFIG, FixedSource({d: 20 * i for i, d in enumerate(dates)}),
                          run_dates=dates, now=datetime(2026, 1, 10))
        data = stats.compute_all(conn, CONFIG, today=date(2026, 1, 8))
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "train").mkdir()
            (Path(tmp) / "train" / "90001.html").write_text("old placeholder")
            out = site.build_site(data, tmp)
            self.assertFalse((out / "train" / "90001.html").exists())   # untracked trains are unpublished
            index = (out / "index.html").read_text(encoding="utf-8")
            html = (out / "train" / "1.html").read_text(encoding="utf-8")
            # relative links, so the site works from disk and under user.github.io/repo/
            self.assertIn('href="style.css"', index)
            self.assertIn('href="train/1.html"', index)
            self.assertIn('href="../style.css"', html)
            self.assertIn('href="../index.html"', html)
            for page_html in (index, html):
                self.assertNotIn('href="/', page_html)
            self.assertIn("9 out of 10 days", html)
            self.assertIn("Data from 6 runs since 2026-01-01", html)
            self.assertTrue((out / "index.html").exists())



class ConnectionTests(unittest.TestCase):
    def test_rows_read_by_name_and_position(self):
        class Raw:
            description = (("run_date",), ("n",))
            rows = [("2026-12-01", 3)]
            def execute(self, sql, params): self.sql = sql
            def fetchone(self): return self.rows[0]
            def fetchall(self): return list(self.rows)
        raw = Raw()
        conn = db.Connection(type("C", (), {"cursor": lambda self: raw})())
        row = conn.execute("SELECT run_date, COUNT(*) AS n FROM t WHERE x = %s", ("a",)).fetchone()
        self.assertEqual((row[0], row["n"]), ("2026-12-01", 3))
        self.assertEqual([r["run_date"] for r in conn.execute("SELECT 1")], ["2026-12-01"])

    def test_mysql_schema_splits_into_statements(self):
        stmts = [s for s in db.SCHEMA.split(";") if s.strip()]
        self.assertEqual(len(stmts), 5)
        self.assertTrue(all(s.strip().startswith("CREATE TABLE IF NOT EXISTS") for s in stmts))


class LiveSearchServerTests(unittest.TestCase):
    @needs_db
    def test_live_endpoint_proxies_and_caches(self):
        from fastapi.testclient import TestClient
        from tracker.railradar_api import Response
        from tracker.routes import ResponseStore, RouteService
        from tracker.server import make_app

        calls = []

        class FakeClient:
            def live(self, train, run_date):
                calls.append((train, run_date))
                if train == "404":
                    return Response(404, {}, '{"success":false,"error":{"code":"TRAIN_NOT_FOUND","message":"nope"}}')
                return Response(200, {"X-RateLimit-Remaining-Month": "42"},
                                '{"success":true,"data":{"trainNumber":"%s","startDate":"%s","route":[]}}'
                                % (train, run_date or "2026-12-14"))

        now = [datetime(2026, 12, 15, 12, 0)]
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            store = ResponseStore(reset_test_db(), clock=lambda: now[0])
            routes = RouteService(FakeClient, store)
            client = TestClient(make_app(Path(tmp), routes), base_url="http://127.0.0.1:8000")
            get = lambda path: client.get(path, headers={"X-Tracker": "1"}).json()
            first = get("/api/live?train=12919&date=2026-12-13")
            second = get("/api/live?train=12919&date=2026-12-13")
            self.assertTrue(first["ok"]) ; self.assertFalse(first["cached"])
            self.assertTrue(second["cached"])
            self.assertEqual(first["body"]["data"]["trainNumber"], "12919")
            self.assertEqual(first["quota"], {"X-RateLimit-Remaining-Month": "42"})
            self.assertEqual(len(calls), 1)                      # repeat came from the database
            self.assertEqual(second["fetchedAt"], "2026-12-15 12:00:00")
            too_soon = get("/api/live?train=12919&date=2026-12-13&refresh=1")
            self.assertEqual(too_soon["error_code"], "TOO_SOON")  # double-click protection
            now[0] += timedelta(minutes=5)
            fresh = get("/api/live?train=12919&date=2026-12-13&refresh=1")
            self.assertFalse(fresh["cached"])
            self.assertEqual(fresh["fetchedAt"], "2026-12-15 12:05:00")
            self.assertEqual(len(calls), 2)
            cur = get("/api/live?train=12853")                   # current run, also kept by journey date
            self.assertEqual(store.get("live", "12853|2026-12-14")["body"], cur["body"])
            miss = get("/api/live?train=404")
            self.assertEqual((miss["ok"], miss["error_code"]), (False, "TRAIN_NOT_FOUND"))
            self.assertIsNone(store.get("live", "404|current"))  # failures are never stored
            bad = get("/api/live?train=12;rm")                   # bad input never reaches the API
            self.assertFalse(bad["ok"])
            # no header: other sites can't spend quota
            self.assertEqual(client.get("/api/live?train=777").status_code, 403)
            # DNS rebinding: a foreign Host is refused
            self.assertEqual(client.get("/api/live?train=778", headers={"X-Tracker": "1", "Host": "evil.example:8000"}).status_code, 400)
            self.assertEqual(len(calls), 4)
            html = client.get("/search").text
            self.assertIn("Live train status", html)
            self.assertIn('class="item active" href="/search"', html)     # nav marks the current page
            home = client.get("/").text
            self.assertIn("Find trains on your route", home)              # route search is the home page
            self.assertIn('id="from"', home)
            self.assertIn('class="item active" href="/"', home)
            self.assertEqual(client.get("/route").text, home)
            for asset in ("/style.css", "/static/common.js", "/static/route.js", "/static/live.js", "/static/profile.js"):
                self.assertEqual(client.get(asset).status_code, 200)
            self.assertEqual(client.get("/static/server.py").status_code, 404)  # only whitelisted files
            self.assertEqual(client.get("/static/..%2Fserver.py").status_code, 404)
            self.assertIn("Style guide", client.get("/styleguide").text)

    def test_spend_guard_limits_per_ip_and_per_day(self):
        from tracker.routes import RouteError
        from tracker.server import SpendGuard, client_ip
        now = [0.0]
        g = SpendGuard(per_ip_hour=2, per_day=3, clock=lambda: now[0])
        client_ip.set("1.1.1.1")
        g(); g()
        with self.assertRaises(RouteError) as ctx:
            g()
        self.assertEqual(ctx.exception.code, "IP_LIMIT")
        client_ip.set("2.2.2.2")
        g()                                                   # another IP still gets through...
        with self.assertRaises(RouteError) as ctx:            # ...until the site's daily cap
            g()
        self.assertEqual(ctx.exception.code, "DAILY_LIMIT")
        now[0] += 86400                                       # next day: both reset
        g()

    @needs_db
    def test_track_needs_admin_token_when_set(self):
        from fastapi.testclient import TestClient
        from tracker.routes import ResponseStore, RouteService
        from tracker.server import make_app
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            routes = RouteService(lambda: None, ResponseStore(reset_test_db()), Path(tmp) / "trains.json")
            client = TestClient(make_app(Path(tmp), routes, admin_token="s3cret"), base_url="http://localhost")
            r = client.post("/api/track", json={"train": "12853"}, headers={"X-Tracker": "1"})
            self.assertEqual(r.status_code, 403)
            r = client.post("/api/track", content=b"[", headers={"X-Tracker": "1", "X-Admin-Token": "s3cret"})
            self.assertEqual(r.status_code, 400)                # token accepted, then bad JSON caught
            self.assertEqual(client.post("/api/track", json={}).status_code, 403)  # no X-Tracker





@needs_db
class RouteSearchTests(unittest.TestCase):
    BETWEEN = {"success": True, "data": {"from": {"code": "DURG", "name": "Durg"}, "to": {"code": "JBP", "name": "Jabalpur"},
               "count": 2, "trains": [
        {"train": {"number": "12853", "name": "Amarkantak Express", "type": "SF", "runDays": ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]},
         "from": {"code": "DURG", "departure": "18:25", "day": 1}, "to": {"code": "JBP", "arrival": "04:15", "day": 2},
         "duration": 590, "distance": 549.2, "totalHaltsBetween": 14},
        {"train": {"number": "11701", "name": "Mook Mati Express", "type": "Mail", "runDays": ["mon", "wed"]},
         "from": {"code": "DURG", "departure": "15:27", "day": 1}, "to": {"code": "JBP", "arrival": "22:45", "day": 1},
         "duration": 438, "distance": 371.5, "totalHaltsBetween": 6}]}}
    DELAY = {"success": True, "data": {"summary": {"punctualityPercentage": 0, "averageArrivalDelayMinutes": 131},
             "route": [{"stationCode": "DURG", "departureDelayMinutes": 90, "arrivalDelayMinutes": 84},
                       {"stationCode": "JBP", "arrivalDelayMinutes": 182, "departureDelayMinutes": 0}]}}
    SCHEDULE = {"success": True, "data": {"train": {"number": "11701", "name": "Mook Mati Express", "runDays": ["mon", "wed"]},
                "route": [
        {"station": {"code": "R", "name": "Raipur Jn"}, "isHalt": True, "departure": "14:35", "departureDay": 1},
        {"station": {"code": "XX"}, "isHalt": False, "arrival": "14:50", "arrivalDay": 1},
        {"station": {"code": "DURG", "name": "Durg"}, "isHalt": True, "arrival": "15:22", "arrivalDay": 1, "departure": "15:27", "departureDay": 1},
        {"station": {"code": "G", "name": "Gondia Jn"}, "isHalt": True, "arrival": "17:45", "arrivalDay": 1},
        {"station": {"code": "JBP", "name": "Jabalpur"}, "isHalt": True, "arrival": "00:45", "arrivalDay": 2}]}}

    def setUp(self):
        import json
        from tracker.railradar_api import Response
        from tracker.routes import ResponseStore, RouteService
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        root = Path(self.tmp.name)
        self.config_path = root / "trains.json"
        self.config_path.write_text(json.dumps({"corridor": "Example corridor", "trains": [
            {"train_no": "90001", "name": "Example Morning Express",
             "stations": [{"code": "AAA", "sched": "06:00"}, {"code": "BBB", "sched": "08:00"}]}]}), encoding="utf-8")
        self.calls = []
        test = self

        class Fake:
            def between(self, f, t): test.calls.append("between"); return Response(200, {}, json.dumps(test.BETWEEN))
            def delay(self, n):
                test.calls.append("delay " + n)
                if test.delay_fails:
                    return Response(500, {}, '{"error":{"code":"INTERNAL","message":"down"}}')
                return Response(200, {}, json.dumps(test.DELAY))
            def schedule(self, n): test.calls.append("schedule " + n); return Response(200, {}, json.dumps(test.SCHEDULE))
            def stations(self):
                test.calls.append("stations")
                return Response(200, {}, json.dumps({"success": True, "data": {
                    "DURG": "Durg", "JBP": "Jabalpur", "R": "Raipur Jn", "DGG": "Dongargarh",
                    "BPHB": "Bhilai Power House", "BIA": "Bhilai", "MML": "Madan Mahal"}}))

        self.delay_fails = False
        self.now = datetime(2026, 12, 15, 12, 0)
        self.store = ResponseStore(reset_test_db(), clock=lambda: self.now)
        self.svc = RouteService(Fake, self.store, self.config_path)

    def tearDown(self):
        self.tmp.cleanup()

    def test_search_sorted_with_averages_and_cached(self):
        r = self.svc.search("durg", "JBP")
        self.assertEqual([t["number"] for t in r["trains"]], ["11701", "12853"])   # by departure time
        a = r["trains"][0]["average"]
        self.assertEqual((a["departureDelayAtFrom"], a["arrivalDelayAtTo"], a["punctualityPercentage"]), (90, 182, 0))
        self.assertEqual(r["requestsSpent"], 3)
        again = self.svc.search("DURG", "JBP")
        self.assertEqual(again["requestsSpent"], 0)                                  # all from disk cache
        self.assertEqual(len(self.calls), 3)

    def test_station_suggestions_ranked_and_fetched_once(self):
        names = lambda q: [x["code"] for x in self.svc.suggest_stations(q)["stations"]]
        self.assertEqual(names("jbp"), ["JBP"])                       # exact code first
        self.assertEqual(names("Jabal"), ["JBP"])                     # name prefix
        self.assertEqual(names("bhilai"), ["BPHB", "BIA"])            # list order kept within a rank
        self.assertEqual(names("power"), ["BPHB"])                    # start of a later word
        self.assertEqual(names("D")[:2], ["DURG", "DGG"])             # code prefixes before names
        self.assertEqual(names("mahal"), ["MML"])
        self.assertEqual(names("zzz"), [])
        self.assertEqual(names(""), [])
        self.assertEqual(self.calls.count("stations"), 1)             # typing never costs a request

    def test_same_city_suggests_free_alternatives(self):
        self.assertEqual(self.svc.same_city("BIA"), {"city": None, "stations": []})   # list not stored: no request
        self.assertEqual(self.calls, [])
        self.svc.station_list()
        self.assertEqual(self.svc.same_city("BIA"), {"city": "Bhilai", "stations": [{"code": "BPHB", "name": "Bhilai Power House"}]})
        self.assertEqual(self.svc.same_city("R")["stations"], [])                     # "Jn" is not a city
        self.assertIsNone(self.svc.search("DURG", "JBP")["alternatives"])             # only when nothing was found

    def test_bad_stations_rejected_before_any_request(self):
        from tracker.routes import RouteError
        for frm, to in (("DU RG", "JBP"), ("DURG", "DURG"), ("", "JBP")):
            with self.assertRaises(RouteError):
                self.svc.search(frm, to)
        self.assertEqual(self.calls, [])

    def test_track_writes_config_and_drops_placeholders(self):
        import json
        from tracker.config import load_config
        r = self.svc.track("11701", "DURG", "JBP")
        self.assertEqual(r["removedPlaceholders"], ["90001"])
        cfg = load_config(self.config_path)
        self.assertEqual(cfg.corridor, "Durg – Jabalpur")
        (t,) = cfg.trains
        self.assertEqual([s.code for s in t.stations], ["R", "DURG", "JBP"])          # origin, from, to=destination
        self.assertEqual(t.stations[0].sched.strftime("%H:%M"), "14:35")              # origin uses departure
        self.assertEqual((t.stations[2].sched.strftime("%H:%M"), t.stations[2].day), ("00:45", 1))
        self.assertEqual(t.runs_on, (0, 2))
        # tracking it again for another pair merges key stations in route order
        self.svc.track("11701", "DURG", "G")
        stations = json.loads(self.config_path.read_text(encoding="utf-8"))["trains"][0]["stations"]
        self.assertEqual([s["code"] for s in stations], ["R", "DURG", "G", "JBP"])
        self.assertEqual(self.calls.count("schedule 11701"), 1)                      # timetable cached

    def test_profile_untracked_shows_railradar_and_track_button(self):
        from tracker.profile import render_profile
        status, html = render_profile("11701", self.svc, None, set())
        self.assertEqual(status, 200)
        self.assertIn("11701 Mook Mati Express", html)
        self.assertIn("Track this train", html)
        self.assertIn("not our measurements", html)
        self.assertIn("Gondia Jn", html)            # every halt listed
        self.assertNotIn(">XX<", html)              # non-stopping points left out
        self.assertIn("3h 2m", html)                # RailRadar average at JBP (182 min)
        self.assertIn("used 2 API request(s)", html)
        self.now += timedelta(days=60)                  # stored data never expires
        _, again = render_profile("11701", self.svc, None, set())
        self.assertIn("0 requests", again)
        self.assertIn("Timetable fetched 2026-12-15 12:00", again)
        self.assertIn('Refresh train data <span class="cost">2 req</span>', again)
        self.assertEqual(len(self.calls), 2)

    def test_profile_tracked_includes_measured_stats(self):
        from tracker.profile import render_profile
        conn = fresh_db()
        dates = [date(2026, 1, 1) + timedelta(days=i) for i in range(6)]
        collector.collect(conn, CONFIG, FixedSource({d: 10 for d in dates}), run_dates=dates, now=datetime(2026, 1, 10))
        data = stats.compute_all(conn, CONFIG, today=date(2026, 1, 8))
        status, html = render_profile("11701", self.svc, (data["trains"][0], data), {"DURG", "JBP"})
        self.assertEqual(status, 200)
        self.assertIn("Tracked", html)
        self.assertNotIn('id="track"', html)              # no Track button
        self.assertIn("Data from 6 runs", html)     # measured section from our database
        self.assertIn("key station", html)

    def test_profile_unknown_train(self):
        from tracker.profile import render_profile
        from tracker.railradar_api import Response
        self.svc.client_factory = lambda: type("C", (), {
            "schedule": lambda s, n: Response(404, {}, '{"error":{"code":"TRAIN_NOT_FOUND","message":"nope"}}'),
            "delay": lambda s, n: Response(404, {}, '{"error":{"code":"TRAIN_NOT_FOUND","message":"nope"}}')})()
        status, html = render_profile("99999", self.svc, None, set())
        self.assertEqual(status, 404)
        self.assertIn("TRAIN_NOT_FOUND", html)

    def test_search_is_free_forever_after_first_fetch(self):
        self.svc.search("DURG", "JBP")
        self.now += timedelta(days=30)
        again = self.svc.search("DURG", "JBP")
        self.assertEqual(again["requestsSpent"], 0)
        self.assertEqual(again["fetchedAt"], "2026-12-15 12:00:00")
        self.now += timedelta(minutes=1)
        refreshed = self.svc.search("DURG", "JBP", refresh=True)  # refresh = list only (1 request)
        self.assertEqual(refreshed["requestsSpent"], 1)

    def test_refresh_train_spends_two_and_replaces_data(self):
        self.svc.schedule("11701"); self.svc.delay("11701")
        self.now += timedelta(minutes=2)
        self.DELAY = {"success": True, "data": {"summary": {"punctualityPercentage": 50}, "route": []}}
        r = self.svc.refresh_train("11701")
        self.assertEqual((r["requestsSpent"], r["errors"]), (2, {}))
        self.assertEqual(r["fetchedAt"]["delay"], "2026-12-15 12:02:00")
        self.assertEqual(self.svc.average_at("11701", "DURG", "JBP")["punctualityPercentage"], 50)

    def test_failed_refresh_keeps_old_copy(self):
        self.svc.delay("11701")
        self.now += timedelta(minutes=2)
        self.delay_fails = True
        r = self.svc.refresh_train("11701")              # timetable worked, averages failed
        self.assertIn("delay", r["errors"])
        self.assertEqual(self.svc.average_at("11701", "DURG", "JBP")["punctualityPercentage"], 0)
        self.assertEqual(self.svc.fetched_at("delay", "11701"), "2026-12-15 12:00:00")

    def test_refresh_twice_within_a_minute_is_refused(self):
        from tracker.routes import RouteError
        self.svc.schedule("11701"); self.svc.delay("11701")
        self.now += timedelta(seconds=20)
        with self.assertRaises(RouteError):
            self.svc.refresh_train("11701")
        self.assertEqual(len(self.calls), 2)              # no API call spent

    def test_network_error_becomes_a_clear_error(self):
        from tracker.railradar_api import RailRadarError
        from tracker.routes import RouteError
        from tracker.profile import render_profile
        from tracker.routes import RouteService

        class Offline:
            def __getattr__(self, name):
                def fail(*a):
                    raise RailRadarError("network error: offline")
                return fail

        svc = RouteService(Offline, self.store, self.config_path)
        with self.assertRaises(RouteError) as ctx:
            svc.schedule("11701")
        self.assertEqual((ctx.exception.code, ctx.exception.status), ("NETWORK", 502))
        status, html = render_profile("11701", svc, None)             # a page, not a dropped connection
        self.assertEqual(status, 502)
        self.assertIn("Could not reach RailRadar", html)

    def test_same_missing_answer_is_paid_once_under_concurrency(self):
        import json, threading, time
        from tracker.railradar_api import Response
        from tracker.routes import RouteService
        calls = []

        class Slow:
            def stations(self):
                calls.append(1)
                time.sleep(0.2)                                       # the 330 KB download takes a while
                return Response(200, {}, json.dumps({"data": {"JBP": "Jabalpur"}}))

        svc = RouteService(Slow, self.store, self.config_path)
        threads = [threading.Thread(target=svc.suggest_stations, args=(q,)) for q in ("j", "ja", "jab")]
        for t in threads: t.start()
        for t in threads: t.join()
        self.assertEqual(len(calls), 1)

    def test_track_rejects_station_not_on_route(self):
        from tracker.routes import RouteError
        with self.assertRaises(RouteError):
            self.svc.track("11701", "DURG", "NDLS")


if __name__ == "__main__":
    unittest.main()
