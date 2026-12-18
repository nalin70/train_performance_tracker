"""Web server (FastAPI + uvicorn): the generated site, plus a live train search backed by RailRadar.

The API key stays on the server: the browser talks only to this app, which adds the key when it
calls RailRadar. RailRadar answers are stored in the database (routes.py) and only fetched again
when someone presses a Refresh button. When hosted publicly, three things protect the quota:
the X-Tracker header (other websites can't call the API), a per-IP hourly limit and a global
daily limit on paid RailRadar calls (SpendGuard). Tracking a train needs TRACKER_ADMIN_TOKEN.

Settings (environment): TRACKER_ALLOWED_HOSTS (comma-separated domains), TRACKER_ADMIN_TOKEN,
TRACKER_IP_HOURLY_LIMIT (default 30), TRACKER_DAILY_LIMIT (default 300),
TRACKER_FORWARDED_IPS (proxy IPs whose X-Forwarded-For is trusted, default 127.0.0.1).
"""

from __future__ import annotations

import contextvars
import hmac
import json
import os
import re
import threading
import time
from collections import defaultdict, deque
from pathlib import Path

from fastapi import FastAPI, Query, Request
from fastapi.responses import JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from starlette.concurrency import run_in_threadpool
from starlette.middleware.trustedhost import TrustedHostMiddleware

from .railradar_api import RailRadarClient, RailRadarError
from .profile import render_profile
from .routes import MAX_DELAY_LOOKUPS, ResponseStore, RouteError, RouteService
from .site import STATIC_DIR, css, overview_section, page

TRAIN_RE = re.compile(r"^[0-9A-Za-z]{1,10}$")
LOCAL_HOSTS = ("127.0.0.1", "localhost")
client_ip: contextvars.ContextVar[str] = contextvars.ContextVar("client_ip", default="?")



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



class SpendGuard:
    """Called before every paid RailRadar call; refuses once an IP or the whole site is over its limit.

    shortcut: counts live in memory for one process, so a restart resets them and several uvicorn
    workers would each get the full limit; move them to the database if you run more than one worker."""

    def __init__(self, per_ip_hour: int, per_day: int, clock=time.time):
        self.per_ip_hour, self.per_day, self.clock = per_ip_hour, per_day, clock
        self._ip: dict[str, deque] = defaultdict(deque)
        self._day, self._day_count = None, 0
        self._lock = threading.Lock()

    def __call__(self) -> None:
        now = self.clock()
        ip = client_ip.get()
        with self._lock:
            day = int(now // 86400)  # UTC day
            if day != self._day:
                self._day, self._day_count = day, 0
            if self._day_count >= self.per_day:
                raise RouteError("The site's daily RailRadar limit is used up; stored data still works. Try tomorrow.",
                                 "DAILY_LIMIT", 429)
            hits = self._ip[ip]
            while hits and now - hits[0] > 3600:
                hits.popleft()
            if len(hits) >= self.per_ip_hour:
                raise RouteError("You've made too many new lookups this hour; stored data still works.",
                                 "IP_LIMIT", 429)
            hits.append(now)
            self._day_count += 1


def make_app(site_dir: Path, routes: RouteService | None = None, on_tracked=None, profile_data=None,
             home_data=None, allowed_hosts=LOCAL_HOSTS, admin_token: str | None = None) -> FastAPI:
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)

    def html(body: str, status: int = 200) -> Response:
        return Response(body, status, media_type="text/html; charset=utf-8")

    def text(body: str, status: int) -> Response:
        return Response(body, status, media_type="text/plain; charset=utf-8")

    def run(call) -> dict:
        try:
            return call()
        except RouteError as exc:
            return {"ok": False, "error": str(exc), "error_code": exc.code, "quota": routes.last_quota if routes else {}}
        except RailRadarError as exc:
            return {"ok": False, "error": str(exc)}

    @app.middleware("http")
    async def guard(request: Request, call_next):
        # Browsers only send a custom header cross-site after a CORS preflight, which we never
        # approve, so other websites can't make this server spend API quota.
        if (request.url.path.startswith("/api/") or request.method == "POST") \
                and request.headers.get("X-Tracker") != "1":
            return JSONResponse({"ok": False, "error": "Missing X-Tracker header."}, 403)
        client_ip.set(request.client.host if request.client else "?")  # copied into the worker thread
        response = await call_next(request)
        response.headers.setdefault("Cache-Control", "no-store")
        return response

    # DNS rebinding: a hostile domain pointed at this server still carries its own name in Host.
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=list(allowed_hosts))

    @app.get("/styleguide")
    def styleguide():
        return html(page("Style guide", STYLEGUIDE_BODY, root="/"))

    @app.get("/search")
    @app.get("/search.html")
    def search_page():
        return html(page("Live train status", SEARCH_BODY, root="/", active="live"))

    @app.get("/")
    @app.get("/index.html")
    @app.get("/route")
    @app.get("/route.html")
    def home():
        tracked = ""
        if home_data:
            try:
                tracked = overview_section(home_data())
            except Exception as exc:  # the search must work even if stats fail
                tracked = f'<p class="muted">Tracked trains unavailable: {exc}</p>'
        body = ROUTE_BODY + '<div style="margin-top:40px"></div>' + tracked
        return html(page("Train Punctuality", body, root="/", active="home"))

    # /train/12853 and /train/12853.html (the static page's address) both show the full profile.
    @app.get("/train/{name}")
    def profile(name: str, request: Request):
        train = name.removesuffix(".html")
        if not routes or not TRAIN_RE.match(train):
            return text("Not found", 404)
        if request.headers.get("Sec-Fetch-Site") not in (None, "same-origin", "none"):
            return text("Open train profiles from this site.", 403)
        measured, key_stations = profile_data(train) if profile_data else (None, set())
        status, body = render_profile(train, routes, measured, key_stations)
        return html(body, status)

    @app.get("/api/live")
    def live(train: str = "", date: str = "", refresh: str = ""):
        return run(lambda: routes.live(train.strip(), date.strip() or None, refresh=refresh == "1"))

    @app.get("/api/route")
    def route(frm: str = Query("", alias="from"), to: str = "", refresh: str = ""):
        return run(lambda: routes.search(frm, to, refresh=refresh == "1"))

    @app.get("/api/stations")
    def stations(q: str = ""):
        return run(lambda: routes.suggest_stations(q))

    @app.get("/api/average")
    def average(train: str = "", frm: str = Query("", alias="from"), to: str = ""):
        return run(lambda: routes.average_at(train, frm.upper(), to.upper()))

    async def json_body(request: Request) -> dict:
        raw = await request.body()
        if len(raw) > 10_000:
            raise ValueError
        body = json.loads(raw or b"{}")
        if not isinstance(body, dict):
            raise ValueError
        return body

    @app.post("/api/refresh")
    async def refresh(request: Request):
        try:
            body = await json_body(request)
        except ValueError:
            return JSONResponse({"ok": False, "error": "Bad JSON."}, 400)
        return await run_in_threadpool(run, lambda: routes.refresh_train(str(body.get("train", ""))))

    @app.post("/api/track")
    async def track(request: Request):
        if admin_token and not hmac.compare_digest(request.headers.get("X-Admin-Token", ""), admin_token):
            return JSONResponse({"ok": False, "error": "Only the site owner can track trains."}, 403)
        try:
            body = await json_body(request)
        except ValueError:
            return JSONResponse({"ok": False, "error": "Bad JSON."}, 400)

        def do_track():
            result = run(lambda: routes.track(str(body.get("train", "")), str(body.get("from", "")),
                                              str(body.get("to", ""))))
            if result.get("ok") and on_tracked:
                try:
                    on_tracked()
                except Exception as exc:  # the train is tracked even if the rebuild fails
                    result["rebuildError"] = str(exc)
            return result
        return await run_in_threadpool(do_track)

    @app.get("/style.css")  # always the current stylesheet, not the copy in site/
    def style():
        return Response(css(), media_type="text/css; charset=utf-8")

    @app.get("/static/{name}")
    def static(name: str):
        if name not in STATIC_FILES:  # only whitelisted files
            return text("Not found", 404)
        return Response((STATIC_DIR / name).read_bytes(), media_type=STATIC_TYPES[Path(name).suffix])

    app.mount("/", StaticFiles(directory=site_dir, html=True), name="site")  # the generated static site
    return app


def serve(site_dir: str | Path = "site", host: str = "127.0.0.1", port: int = 8000,
          config_path: str | Path = "trains.json", database: str | None = None,
          on_tracked=None, profile_data=None, home_data=None) -> None:
    import uvicorn

    site_dir = Path(site_dir)
    site_dir.mkdir(parents=True, exist_ok=True)
    env = os.environ.get
    admin_token = env("TRACKER_ADMIN_TOKEN", "").strip() or None
    extra_hosts = [h.strip().lower() for h in env("TRACKER_ALLOWED_HOSTS", "").split(",") if h.strip()]
    if host not in LOCAL_HOSTS and not admin_token:
        raise SystemExit(f"Refusing to listen on {host} without TRACKER_ADMIN_TOKEN: anyone could edit the tracked trains.")
    client = {}

    def client_factory():
        if "c" not in client:
            client["c"] = RailRadarClient()  # reads the key on first search, so a missing key is reported then
        return client["c"]

    guard = SpendGuard(int(env("TRACKER_IP_HOURLY_LIMIT", "30")), int(env("TRACKER_DAILY_LIMIT", "300")))
    routes = RouteService(client_factory, ResponseStore(database), config_path, spend_guard=guard)
    app = make_app(site_dir, routes, on_tracked, profile_data, home_data,
                   allowed_hosts=[*LOCAL_HOSTS, *extra_hosts], admin_token=admin_token)
    print(f"Serving on http://{host}:{port}/  (home = route search + tracked trains)")
    uvicorn.run(app, host=host, port=port, proxy_headers=True,
                forwarded_allow_ips=env("TRACKER_FORWARDED_IPS", "127.0.0.1"))
