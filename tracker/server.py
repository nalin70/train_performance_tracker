"""Local web server: the generated site, plus a live train search backed by RailRadar.

The API key stays on this machine: the browser talks only to this server, which adds the
key when it calls RailRadar. The server binds to 127.0.0.1 by default so nobody else on
the network can spend the quota. RailRadar answers are stored in the database (routes.py)
and only fetched again when the user presses a Refresh button.
"""

from __future__ import annotations

import json
import re
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from .railradar_api import RailRadarClient, RailRadarError
from .profile import render_profile
from .routes import MAX_DELAY_LOOKUPS, ResponseStore, RouteError, RouteService
from .site import STATIC_DIR, css, overview_section, page

TRAIN_RE = re.compile(r"^[0-9A-Za-z]{1,10}$")
# /train/12853 and /train/12853.html (the static page's address) both show the full profile locally.
PROFILE_RE = re.compile(r"^/train/([0-9A-Za-z]{1,10})(?:\.html)?$")
LOCAL_HOSTS = ("127.0.0.1", "localhost", "[::1]")



SEARCH_BODY = """
<h1>Live train status</h1>
<p class="lead">Running status for any train, through RailRadar. The first lookup of a run costs one request;
after that the stored copy is shown free until you refresh. Runs from the last 30 days only.</p>
<form id="f" class="card search-card">
  <div class="form-row">
    <div class="field"><label for="train">Train number</label>
      <input class="input" id="train" required pattern="[0-9A-Za-z]{1,10}" placeholder="12853" inputmode="numeric" style="width:150px"></div>
    <div class="field"><label for="date">Journey date <span class="faint" style="text-transform:none">(blank = current)</span></label>
      <input class="input" id="date" type="date"></div>
    <button class="btn btn-primary" id="go">Show status</button>
  </div>
  <label class="check" style="margin-top:12px"><input id="all" type="checkbox"> Show stations where it doesn't stop</label>
</form>
<div id="out"></div>
<script src="/static/common.js"></script>
<script src="/static/live.js"></script>
"""

ROUTE_BODY = """
<h1>Find trains on your route</h1>
<p class="lead">Type two stations (name or code) to see every direct train, with RailRadar's average delays.
Track the ones you ride and we'll start recording their real history.</p>
<form id="f" class="card search-card">
  <div class="form-row">
    <div class="field field-station"><label for="from">From</label>
      <input class="input station" id="from" required placeholder="e.g. Durg or DURG"></div>
    <button type="button" class="btn btn-ghost swap" id="swap" title="Swap stations" aria-label="Swap stations">⇄</button>
    <div class="field field-station"><label for="to">To</label>
      <input class="input station" id="to" required placeholder="e.g. Jabalpur or JBP"></div>
    <button class="btn btn-primary" id="go">Search trains</button>
  </div>
  <p class="section-note" style="margin:12px 0 0">A new route costs 1 request plus 1 per train (max %MAX%).
  After that it's stored and free until you refresh.</p>
</form>
<div id="out"></div>
<script src="/static/common.js"></script>
<script src="/static/stations.js"></script>
<script src="/static/route.js"></script>
""".replace("%MAX%", str(MAX_DELAY_LOOKUPS))

STYLEGUIDE_BODY = """
<h1>Style guide</h1>
<p class="lead">Every UI piece in one place. Styles live in <code>tracker/static/style.css</code>; use these classes, not inline styles.</p>
<h2>Buttons</h2>
<div class="form-row" style="align-items:center">
  <button class="btn btn-primary">Primary</button>
  <button class="btn btn-secondary">Secondary <span class="cost">2 req</span></button>
  <button class="btn btn-ghost">Ghost</button>
  <button class="btn btn-primary btn-sm">Small primary</button>
  <button class="btn btn-secondary btn-sm" aria-busy="true" disabled>Loading</button>
  <button class="btn btn-secondary" disabled>Disabled</button>
</div>
<h2>Form</h2>
<div class="card"><div class="form-row">
  <div class="field"><label>From</label><input class="input code" value="DURG"></div>
  <div class="field"><label>Date</label><input class="input" type="date"></div>
  <button class="btn btn-primary">Search trains</button></div></div>
<h2>Badges and delays</h2>
<p><span class="badge">Neutral</span> <span class="badge badge-ok">✓ Tracked</span> <span class="badge badge-accent">key station</span>
<span class="badge badge-warn">Warning</span> · <span class="ok">4m</span> · <span class="warn">48m</span> · <span class="bad">1h 19m</span></p>
<h2>Alerts</h2>
<div class="alert">Info: neutral message.</div><div class="alert alert-ok">Success: now tracking 12853.</div>
<div class="alert alert-warn">Warning: refresh failed, showing the stored copy.</div><div class="alert alert-error">Error: TRAIN_NOT_FOUND.</div>
<h2>Stats</h2>
<div class="stats"><div class="stat"><div class="v">6.9%</div><div class="k">Punctuality</div></div>
<div class="stat"><div class="v"><span class="bad">1h 17m</span></div><div class="k">Average arrival delay</div></div>
<div class="stat"><div class="v na">needs 20 runs</div><div class="k">9 in 10 days within</div></div></div>
<h2>Distribution bar</h2>
<div class="card"><div class="bar"><span class="c-on_time" style="width:40%"></span><span class="c-m15_60" style="width:30%"></span>
<span class="c-h1_3" style="width:20%"></span><span class="c-h3_plus" style="width:6%"></span><span class="c-cancelled" style="width:4%"></span></div></div>
<h2>Empty state</h2>
<div class="card empty"><h3>No measured runs yet</h3><p class="small">Explain what will appear here and how to get it.</p></div>
"""

STATIC_FILES = {"common.js", "stations.js", "route.js", "live.js", "profile.js", "style.css"}
STATIC_TYPES = {".js": "text/javascript; charset=utf-8", ".css": "text/css; charset=utf-8"}


def make_handler(site_dir: Path, routes: RouteService | None = None, on_tracked=None,
                 profile_data=None, home_data=None):
    class Handler(SimpleHTTPRequestHandler):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, directory=str(site_dir), **kwargs)

        def do_GET(self):
            if not self._local_host():
                return self._send(403, "text/plain; charset=utf-8", b"Open this server as http://127.0.0.1")
            url = urlparse(self.path)
            if url.path == "/styleguide":
                return self._send(200, "text/html; charset=utf-8",
                                  page("Style guide", STYLEGUIDE_BODY, root="/").encode("utf-8"))
            if url.path in ("/search", "/search.html"):
                return self._send(200, "text/html; charset=utf-8",
                                  page("Live train status", SEARCH_BODY, root="/", active="live").encode("utf-8"))
            if url.path in ("/", "/index.html", "/route", "/route.html"):
                # Home: route search on top, tracked trains below.
                tracked = ""
                if home_data:
                    try:
                        tracked = overview_section(home_data())
                    except Exception as exc:  # the search must work even if stats fail
                        tracked = f'<p class="muted">Tracked trains unavailable: {exc}</p>'
                body = ROUTE_BODY + '<div style="margin-top:40px"></div>' + tracked
                return self._send(200, "text/html; charset=utf-8",
                                  page("Train Punctuality", body, root="/", active="home").encode("utf-8"))
            m = PROFILE_RE.match(url.path)
            if m and routes:
                if self.headers.get("Sec-Fetch-Site") not in (None, "same-origin", "none"):
                    return self._send(403, "text/plain; charset=utf-8", b"Open train profiles from this site.")
                measured, key_stations = profile_data(m.group(1)) if profile_data else (None, set())
                status, html = render_profile(m.group(1), routes, measured, key_stations)
                return self._send(status, "text/html; charset=utf-8", html.encode("utf-8"))
            if url.path.startswith("/api/") and not self._from_our_page():
                return self._json(403, {"ok": False, "error": "Missing X-Tracker header."})
            q = parse_qs(url.query)
            arg = lambda k: (q.get(k) or [""])[0]
            if url.path == "/api/live" and routes:
                return self._routes(lambda: routes.live(arg("train").strip(), arg("date").strip() or None,
                                                        refresh=arg("refresh") == "1"))
            if url.path == "/api/route" and routes:
                return self._routes(lambda: routes.search(arg("from"), arg("to"), refresh=arg("refresh") == "1"))
            if url.path == "/api/stations" and routes:
                return self._routes(lambda: routes.suggest_stations(arg("q")))
            if url.path == "/api/average" and routes:
                return self._routes(lambda: routes.average_at(arg("train"), arg("from").upper(), arg("to").upper()))
            if url.path == "/style.css":   # always the current stylesheet, not the copy in site/
                return self._send(200, "text/css; charset=utf-8", css().encode("utf-8"))
            if url.path.startswith("/static/"):
                name = url.path[len("/static/"):]
                if name in STATIC_FILES:
                    return self._send(200, STATIC_TYPES[Path(name).suffix],
                                      (STATIC_DIR / name).read_bytes())
                return self._send(404, "text/plain; charset=utf-8", b"Not found")
            return super().do_GET()

        def do_POST(self):
            url = urlparse(self.path)
            if not self._local_host() or not self._from_our_page():
                return self._json(403, {"ok": False, "error": "Missing X-Tracker header."})
            try:
                length = min(int(self.headers.get("Content-Length") or 0), 10_000)
                body = json.loads(self.rfile.read(length) or b"{}")
            except ValueError:
                return self._json(400, {"ok": False, "error": "Bad JSON."})
            if url.path == "/api/refresh" and routes:
                return self._routes(lambda: routes.refresh_train(str(body.get("train", ""))))
            if url.path == "/api/track" and routes:
                result = self._routes(lambda: routes.track(str(body.get("train", "")), str(body.get("from", "")),
                                                           str(body.get("to", ""))), send=False)
                if result.get("ok") and on_tracked:
                    try:
                        on_tracked()
                    except Exception as exc:  # the train is tracked even if the rebuild fails
                        result["rebuildError"] = str(exc)
                return self._json(200, result)
            return self._json(404, {"ok": False, "error": "Not found."})

        def _local_host(self) -> bool:
            # DNS rebinding: a hostile site can make its own domain point at 127.0.0.1 and then call
            # us as "same origin" (with X-Tracker). Its requests still carry its own name in Host.
            host = (self.headers.get("Host") or "").lower()
            name = host.rsplit(":", 1)[0] if not host.endswith("]") else host
            return name in LOCAL_HOSTS

        def _from_our_page(self) -> bool:
            # Browsers only send a custom header cross-site after a CORS preflight, which we never
            # approve, so other websites can't make this server spend API quota.
            return self.headers.get("X-Tracker") == "1"

        def _routes(self, call, send=True):
            try:
                result = call()
            except RouteError as exc:
                result = {"ok": False, "error": str(exc), "error_code": exc.code, "quota": routes.last_quota if routes else {}}
            except RailRadarError as exc:
                result = {"ok": False, "error": str(exc)}
            return self._json(200, result) if send else result


        def _json(self, status, obj):
            self._send(status, "application/json; charset=utf-8", json.dumps(obj).encode("utf-8"))

        def _send(self, status, ctype, body: bytes):
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, fmt, *args):  # quieter log, and never includes the API key
            print(f"{self.address_string()} {fmt % args}")

    return Handler


def serve(site_dir: str | Path = "site", host: str = "127.0.0.1", port: int = 8000,
          config_path: str | Path = "trains.json", db_path: str | Path = "data/tracker.db",
          on_tracked=None, profile_data=None, home_data=None) -> None:
    site_dir = Path(site_dir)
    site_dir.mkdir(parents=True, exist_ok=True)
    client = {}

    def client_factory():
        if "c" not in client:
            client["c"] = RailRadarClient()  # reads the key on first search, so a missing key is reported then
        return client["c"]

    store = ResponseStore(db_path)
    routes = RouteService(client_factory, store, config_path)
    httpd = ThreadingHTTPServer((host, port), make_handler(site_dir, routes, on_tracked, profile_data, home_data))
    print(f"Serving on http://{host}:{port}/  (home = route search + tracked trains)")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
