"""Local web server: the generated site, plus a live train search backed by RailRadar.

The API key stays on this machine: the browser talks only to this server, which adds the
key when it calls RailRadar. The server binds to 127.0.0.1 by default so nobody else on
the network can spend the quota. Answers are cached briefly so repeat searches are free.
"""

from __future__ import annotations

import json
import re
import threading
import time
from datetime import date
from http import HTTPStatus
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from .railradar_api import RailRadarClient, RailRadarError, error_of
from .site import CSS, page

TRAIN_RE = re.compile(r"^[0-9A-Za-z]{1,10}$")
CACHE_SECONDS = 300


class LiveCache:
    def __init__(self, ttl: int = CACHE_SECONDS):
        self.ttl, self.items, self.lock = ttl, {}, threading.Lock()

    def get(self, key):
        with self.lock:
            hit = self.items.get(key)
            if hit and time.time() - hit[0] < self.ttl:
                return hit[1]
            return None

    def put(self, key, value):
        with self.lock:
            self.items[key] = (time.time(), value)


SEARCH_BODY = """
<p class="small"><a href="/index.html">← Tracked trains</a></p>
<h1>Live train search</h1>
<p class="muted">Look up any train's running status through RailRadar. Each new search uses one API
request (free plan: 500 a month); repeats within 5 minutes come from cache. Runs from the last 30 days only.</p>
<form id="f" class="card" style="display:flex;gap:10px;flex-wrap:wrap;align-items:end">
  <label>Train number<br><input id="train" required pattern="[0-9A-Za-z]{1,10}" placeholder="e.g. 12919"
     style="padding:8px;font-size:16px;width:160px"></label>
  <label>Journey start date <span class="muted small">(blank = current run)</span><br>
     <input id="date" type="date" style="padding:7px;font-size:15px"></label>
  <button style="padding:9px 18px;font-size:15px;cursor:pointer">Search</button>
  <label class="small"><input id="all" type="checkbox"> show non-stopping points</label>
</form>
<div id="out"></div>
<script>
const $ = s => document.querySelector(s);
const esc = v => String(v ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const hm = iso => { if (!iso) return ''; const m = String(iso).match(/T(\\d\\d:\\d\\d)/); return m ? m[1] : esc(iso); };
const dt = iso => iso ? String(iso).slice(5, 10) : '';
const late = m => m == null || m === '' ? '' : (m <= 0 ? (m == 0 ? 'on time' : (-m) + 'm early')
  : (m >= 60 ? Math.floor(m/60) + 'h ' + (m%60) + 'm' : m + 'm'));
const colour = m => m == null ? '' : m <= 15 ? 'color:#2f8a57' : m <= 60 ? 'color:#c28a12' : 'color:#c2410c';
let last = null;

function render(res) {
  last = res;
  const out = $('#out');
  const q = res.quota && Object.keys(res.quota).length
    ? '<p class="small muted">' + Object.entries(res.quota).map(([k, v]) => esc(k.replace(/^x-ratelimit-/i, '')) + ': ' + esc(v)).join(' · ')
      + (res.cached ? ' · served from cache' : '') + '</p>' : (res.cached ? '<p class="small muted">served from cache</p>' : '');
  if (!res.ok) {
    out.innerHTML = '<div class="banner" style="margin-top:16px"><b>' + esc(res.error_code || 'Error') + '</b> ' + esc(res.error) + '</div>' + q;
    return;
  }
  const d = (res.body && res.body.data) || {};
  const route = (d.route || []).filter(s => $('#all').checked || s.isHalt);
  const rows = route.map(s => {
    const arrDelay = s.delayArrival, depDelay = s.delayDeparture;
    return '<tr><td><b>' + esc(s.stationName) + '</b> <span class="muted small">' + esc(s.stationCode) + '</span></td>'
      + '<td class="num">' + hm(s.scheduledArrival) + ' <span class="muted small">' + dt(s.scheduledArrival) + '</span></td>'
      + '<td class="num">' + hm(s.actualArrival) + '</td>'
      + '<td class="num" style="' + colour(arrDelay) + '">' + late(arrDelay) + '</td>'
      + '<td class="num">' + hm(s.scheduledDeparture) + '</td>'
      + '<td class="num">' + hm(s.actualDeparture) + '</td>'
      + '<td class="num" style="' + colour(depDelay) + '">' + late(depDelay) + '</td>'
      + '<td class="small">' + esc(s.status) + (s.platform ? ' · PF ' + esc(s.platform) : '') + '</td></tr>';
  }).join('');
  const cur = d.currentLocation || {};
  const exc = (d.exceptions || []).length
    ? '<div class="banner"><b>Exceptions for this run:</b><pre style="white-space:pre-wrap;margin:6px 0 0">' + esc(JSON.stringify(d.exceptions, null, 2)) + '</pre></div>' : '';
  out.innerHTML = '<h2>' + esc(d.trainNumber) + ' ' + esc(d.trainName) + '</h2>'
    + '<p>Journey starting <b>' + esc(d.startDate) + '</b> · status <b>' + esc(d.status) + '</b>'
    + (d.delayMinutes != null ? ' · currently <b style="' + colour(d.delayMinutes) + '">' + late(d.delayMinutes) + '</b> late' : '')
    + (cur.stationName ? ' · near <b>' + esc(cur.stationName) + '</b> (' + esc(cur.status) + ')' : '') + '</p>'
    + '<p class="small muted">Last updated ' + esc(d.lastUpdatedAt) + ' · tracking ' + esc(d.trackingMode) + '</p>'
    + exc
    + '<table><thead><tr><th>Station</th><th class="num">Sched. arr</th><th class="num">Actual arr</th><th class="num">Arr. delay</th>'
    + '<th class="num">Sched. dep</th><th class="num">Actual dep</th><th class="num">Dep. delay</th><th>Status</th></tr></thead><tbody>'
    + (rows || '<tr><td colspan="8" class="muted">No stations in the response.</td></tr>') + '</tbody></table>'
    + q + '<details style="margin-top:12px"><summary class="small">Raw response</summary><pre style="white-space:pre-wrap;font-size:12px">'
    + esc(JSON.stringify(res.body, null, 2)) + '</pre></details>';
}

$('#f').addEventListener('submit', async e => {
  e.preventDefault();
  const params = new URLSearchParams({ train: $('#train').value.trim() });
  if ($('#date').value) params.set('date', $('#date').value);
  history.replaceState(null, '', '?' + params);
  $('#out').innerHTML = '<p class="muted">Loading…</p>';
  try { render(await (await fetch('/api/live?' + params)).json()); }
  catch (err) { $('#out').innerHTML = '<div class="banner">Could not reach the local server: ' + esc(err) + '</div>'; }
});
$('#all').addEventListener('change', () => last && render(last));
const init = new URLSearchParams(location.search);
if (init.get('train')) { $('#train').value = init.get('train'); $('#date').value = init.get('date') || ''; $('#f').requestSubmit(); }
</script>
"""


def make_handler(site_dir: Path, client_factory, cache: LiveCache):
    class Handler(SimpleHTTPRequestHandler):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, directory=str(site_dir), **kwargs)

        def do_GET(self):
            url = urlparse(self.path)
            if url.path in ("/search", "/search.html"):
                return self._send(200, "text/html; charset=utf-8",
                                  page("Live train search", SEARCH_BODY, root="/").encode("utf-8"))
            if url.path == "/api/live":
                return self._live(parse_qs(url.query))
            if url.path in ("/", "/index.html") and not (site_dir / "index.html").exists():
                return self._send(200, "text/html; charset=utf-8", page("Train punctuality", (
                    '<h1>Train punctuality</h1><p class="muted">No tracked-train data yet. '
                    'Run <code>python -m tracker collect</code> and <code>python -m tracker build</code> '
                    'once a live source is set up.</p><p><a href="/search">Live train search →</a></p>'
                ), root="/").encode("utf-8"))
            if url.path == "/style.css" and not (site_dir / "style.css").exists():
                return self._send(200, "text/css; charset=utf-8", CSS.encode("utf-8"))
            return super().do_GET()

        def _live(self, q):
            train = (q.get("train") or [""])[0].strip()
            run_date = (q.get("date") or [""])[0].strip() or None
            if not TRAIN_RE.match(train):
                return self._json(400, {"ok": False, "error": "Enter a train number (letters and digits only)."})
            if run_date:
                try:
                    date.fromisoformat(run_date)
                except ValueError:
                    return self._json(400, {"ok": False, "error": "Date must be YYYY-MM-DD."})
            key = (train.upper(), run_date)
            hit = cache.get(key)
            if hit:
                return self._json(200, {**hit, "cached": True})
            try:
                resp = client_factory().live(train, run_date)
            except RailRadarError as exc:
                return self._json(502, {"ok": False, "error": str(exc)})
            result = {"ok": resp.status == 200, "status": resp.status, "quota": resp.quota, "cached": False}
            if resp.status == 200:
                try:
                    result["body"] = resp.json()
                except ValueError:
                    result.update(ok=False, error="RailRadar sent a response that is not JSON.")
            else:
                result["error_code"], result["error"] = error_of(resp)
            if result["ok"]:
                cache.put(key, result)
            return self._json(200, result)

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


def serve(site_dir: str | Path = "site", host: str = "127.0.0.1", port: int = 8000) -> None:
    site_dir = Path(site_dir)
    site_dir.mkdir(parents=True, exist_ok=True)
    client = {}

    def client_factory():
        if "c" not in client:
            client["c"] = RailRadarClient()  # reads the key on first search, so a missing key is reported then
        return client["c"]

    httpd = ThreadingHTTPServer((host, port), make_handler(site_dir, client_factory, LiveCache()))
    print(f"Serving on http://{host}:{port}/  (live search: http://{host}:{port}/search)")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
